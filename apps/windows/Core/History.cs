using System.Buffers.Binary;
using System.Text;

namespace BuferTurn;

public enum ClipType : byte { Text = 1, Png = 2 }

public sealed class Clip
{
    public const int Limit = 5 * 1024 * 1024;
    public const int Overhead = 12 + 1 + 16;
    static readonly UTF8Encoding Utf8 = new(false, true);

    public ClipType Kind { get; }
    public byte[] Bytes { get; }
    public int Size => Bytes.Length + Overhead;
    public bool ContainsCredential => Kind == ClipType.Text &&
        (Bytes.AsSpan().IndexOf("ct1."u8) >= 0 || Bytes.AsSpan().IndexOf("ct2."u8) >= 0
            || Bytes.AsSpan().IndexOf("dt2."u8) >= 0) && Pairing.ContainsCode(ReadText());

    public Clip(ClipType kind, byte[] bytes)
    {
        if (bytes is not { Length: > 0 and <= Limit })
            throw new InvalidDataException("Пустая запись или больше 5 МиБ.");
        switch (kind)
        {
            case ClipType.Text:
                _ = Utf8.GetCharCount(bytes);
                if (bytes.Contains((byte)0))
                    throw new InvalidDataException("Текст с нулевым символом не поддерживается.");
                break;
            case ClipType.Png:
                CheckPng(bytes);
                break;
            default:
                throw new InvalidDataException("Неизвестный формат.");
        }
        Kind = kind;
        Bytes = bytes;
    }

    public static Clip FromText(string text)
    {
        if (text.Length > Limit || Utf8.GetByteCount(text) > Limit)
            throw new InvalidDataException("Текст больше 5 МиБ.");
        return new(ClipType.Text, Utf8.GetBytes(text));
    }

    public string ReadText() => Kind == ClipType.Text
        ? Utf8.GetString(Bytes)
        : throw new InvalidOperationException();

    public string Preview()
    {
        if (Kind == ClipType.Png)
            return $"PNG  ·  {Width} × {Height}";
        // Decode a bounded prefix. Do not put clipboard content in the window title, tray or logs.
        int end = Math.Min(240, Bytes.Length);
        while (end < Bytes.Length && (Bytes[end] & 0xC0) == 0x80) --end;
        var preview = Utf8.GetString(Bytes.AsSpan(0, end));
        if (Pairing.ContainsCode(preview)) return "Код подключения скрыт";
        return preview.Replace('\r', ' ').Replace('\n', ' ').Replace('\t', ' ').Trim();
    }

    // Case-insensitive search across complete UTF-8 snippets, not just the visible line.
    // Avoid allocating a large decoded copy of every record on each keystroke.
    public bool Matches(string query)
    {
        if (query.Length == 0) return true;
        if (Kind == ClipType.Png) return Preview().Contains(query, StringComparison.OrdinalIgnoreCase);
        if (query.Length > 256) throw new ArgumentOutOfRangeException(nameof(query));

        var decoder = Utf8.GetDecoder();
        Span<char> window = stackalloc char[4096];
        ReadOnlySpan<byte> rest = Bytes;
        int carry = 0;
        while (!rest.IsEmpty)
        {
            decoder.Convert(rest, window[carry..], true, out int used, out int chars, out _);
            rest = rest[used..];
            var decoded = window[..(carry + chars)];
            if (decoded.Contains(query, StringComparison.OrdinalIgnoreCase)) return true;
            carry = Math.Min(query.Length - 1, decoded.Length);
            decoded[^carry..].CopyTo(window);
        }
        return false;
    }

    public int Width => BinaryPrimitives.ReadInt32BigEndian(Bytes.AsSpan(16));
    public int Height => BinaryPrimitives.ReadInt32BigEndian(Bytes.AsSpan(20));

    public static void CheckDimensions(long width, long height)
    {
        if (width is < 1 or > 16384 || height is < 1 or > 16384 || width * height > 16_777_216)
            throw new InvalidDataException("Слишком большое изображение.");
    }

    static void CheckPng(ReadOnlySpan<byte> bytes)
    {
        ReadOnlySpan<byte> header = [137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82];
        ReadOnlySpan<byte> end = [0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130];
        if (bytes.Length < 57 || !bytes.StartsWith(header) || !bytes.EndsWith(end))
            throw new InvalidDataException("Не удалось прочитать PNG.");
        CheckDimensions(BinaryPrimitives.ReadUInt32BigEndian(bytes[16..]),
                        BinaryPrimitives.ReadUInt32BigEndian(bytes[20..]));
        // Check the chunk framing before handing untrusted data to Windows.
        // Decoding and pixel validation happen in NativeClipboard.Decode.
        var chunks = bytes[33..^12];
        int dataBytes = 0;
        while (!chunks.IsEmpty)
        {
            if (chunks.Length < 12) throw new InvalidDataException();
            int length = BinaryPrimitives.ReadInt32BigEndian(chunks);
            if (length < 0 || length > chunks.Length - 12) throw new InvalidDataException();
            var type = chunks.Slice(4, 4);
            if (type.SequenceEqual("IDAT"u8)) dataBytes += length;
            if (type.SequenceEqual("acTL"u8) || type.SequenceEqual("fcTL"u8) || type.SequenceEqual("fdAT"u8)
                || type.SequenceEqual("IHDR"u8) || type.SequenceEqual("IEND"u8))
                throw new InvalidDataException("Нужен одиночный PNG.");
            chunks = chunks[(length + 12)..];
        }
        if (dataBytes == 0) throw new InvalidDataException("В PNG нет изображения.");
    }

    public bool SameContent(Clip other) => Kind == other.Kind && Bytes.AsSpan().SequenceEqual(other.Bytes);
}

public sealed record Entry(Guid Id, DateTimeOffset Created, Clip Clip)
{
    public static Entry New(Clip clip) => new(Guid.NewGuid(), DateTimeOffset.UtcNow, clip);
}

public sealed class History
{
    public const int CountLimit = 50;
    public const int BytesLimit = 25 * 1024 * 1024;
    public static readonly TimeSpan AgeLimit = TimeSpan.FromDays(7);
    readonly List<Entry> items = [];
    public IReadOnlyList<Entry> Items => items;

    public History Clone()
    {
        var copy = new History();
        copy.items.AddRange(items);
        return copy;
    }

    public void Add(Entry entry, DateTimeOffset now)
    {
        if (entry.Clip.ContainsCredential) throw new InvalidDataException("Код не сохраняется в истории.");
        items.RemoveAll(item => item.Id == entry.Id || item.Clip.SameContent(entry.Clip));
        items.Insert(0, entry);
        Prune(now);
    }

    public bool Prune(DateTimeOffset now)
    {
        var before = items.Count;
        items.RemoveAll(item => item.Created <= now - AgeLimit);
        var bytes = items.Sum(item => item.Clip.Size);
        while (items.Count > CountLimit || bytes > BytesLimit)
        {
            bytes -= items[^1].Clip.Size;
            items.RemoveAt(items.Count - 1);
        }
        return before != items.Count;
    }

    public void Clear() => items.Clear();
    public void Remove(Guid id) => items.RemoveAll(item => item.Id == id);
}
