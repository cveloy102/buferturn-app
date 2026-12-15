using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace BuferTurn;

public sealed class Pairing
{
    public string Server { get; }
    public string Code { get; }

    public static string NormalizeServer(string server)
    {
        if (server is not { Length: > 0 and <= 2048 } || !Uri.TryCreate(server, UriKind.Absolute, out var uri)
            || server.Any(char.IsControl) || Uri.UnescapeDataString(server).Any(char.IsControl)
            || Uri.UnescapeDataString(server).Replace((char)92, '/').Split('/').Any(s => s is "." or "..")
            || ContainsCode(Uri.UnescapeDataString(server)) || uri.Host.Length == 0 || uri.Port == 0
            || uri.Scheme != Uri.UriSchemeHttps || !uri.IsWellFormedOriginalString()
            || uri.UserInfo != "" || server.IndexOfAny(['#', '?', '@', '\\']) >= 0)
            throw new ArgumentException("Нужен адрес HTTPS без логина, запроса и фрагмента.");

        var result = uri.AbsoluteUri.TrimEnd('/');
        if (result.Length > 2048) throw new ArgumentException("Слишком длинный адрес HTTPS.");
        return result;
    }

    // Do not save an accidentally pasted pairing code as regular clipboard text or a URL.
    static readonly Regex CodePattern = new(@"(?:ct1|ct2|dt2)\.[a-zA-Z0-9_-]{43}",
        RegexOptions.CultureInvariant | RegexOptions.NonBacktracking);
    public static bool ContainsCode(string value)
    {
        var prefix = value.AsSpan().TrimStart();
        return prefix.StartsWith("ct1.", StringComparison.Ordinal) || prefix.StartsWith("ct2.", StringComparison.Ordinal)
            || prefix.StartsWith("dt2.", StringComparison.Ordinal) || CodePattern.IsMatch(value);
    }
    public bool IsDevice => Code.StartsWith("dt2.", StringComparison.Ordinal);

    public Pairing(string server, string code)
    {
        Server = NormalizeServer(server);
        // ct1 is only for the v1 envelope compatibility vectors. The UI, activation
        // flow and on-disk vault accept device credentials only.
        if (code is { Length: 47 } && code.StartsWith("ct1.", StringComparison.Ordinal))
            ValidateSegment(code[4..]);
        else ValidateDoubleCode(code, "dt2.");
        Code = code;
    }

    internal static void ValidateDoubleCode(string code, string prefix)
    {
        if (code is not { Length: 91 } || !code.StartsWith(prefix, StringComparison.Ordinal) || code[47] != '.')
            throw new ArgumentException("Неверный формат кода.");
        ValidateSegment(code[4..47]);
        ValidateSegment(code[48..]);
        if (code.AsSpan(4, 43).SequenceEqual(code.AsSpan(48)))
            throw new ArgumentException("Код должен содержать два независимых секрета.");
    }

    static void ValidateSegment(string segment)
    {
        byte[] raw;
        try { raw = Decode(segment); }
        catch (FormatException) { throw new ArgumentException("Некорректный код подключения."); }
        try
        {
            if (raw.Length != 32 || Encode(raw) != segment)
                throw new ArgumentException("Некорректный код подключения.");
        }
        finally { CryptographicOperations.ZeroMemory(raw); }
    }

    static byte[] Decode(string text) => Convert.FromBase64String(text.Replace('-', '+').Replace('_', '/') + "=");
    static string Encode(byte[] bytes) => Convert.ToBase64String(bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_');

    internal static string NewDeviceSecret()
    {
        var bytes = RandomNumberGenerator.GetBytes(32);
        try { return Encode(bytes); }
        finally { CryptographicOperations.ZeroMemory(bytes); }
    }

    static byte[] Derive(string prefix, string segment)
    {
        var raw = Decode(segment);
        try
        {
            using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            hash.AppendData(Encoding.ASCII.GetBytes(prefix));
            hash.AppendData(raw);
            return hash.GetHashAndReset();
        }
        finally { CryptographicOperations.ZeroMemory(raw); }
    }

    internal static string Token(string prefix, string segment)
    {
        var token = Derive(prefix, segment);
        try { return Encode(token); }
        finally { CryptographicOperations.ZeroMemory(token); }
    }

    internal static string Digest(string text)
    {
        var bytes = Encoding.ASCII.GetBytes(text);
        try { return Convert.ToHexStringLower(SHA256.HashData(bytes)); }
        finally { CryptographicOperations.ZeroMemory(bytes); }
    }

    public string Bearer => Token("clipturn/auth/v1:", IsDevice ? Code[48..] : Code[4..]);
    public string DeviceId => Digest(Bearer)[..12];

    AesGcm Cipher()
    {
        var key = Derive("clipturn/enc/v1:", Code[4..47]);
        try { return new AesGcm(key, 16); }
        finally { CryptographicOperations.ZeroMemory(key); }
    }

    static byte[] Aad(Guid id) => Encoding.ASCII.GetBytes($"clipturn/v1/{id:D}");

    public byte[] Encrypt(Guid id, Clip clip)
    {
        using var cipher = Cipher();
        var result = new byte[clip.Size];
        Span<byte> nonce = result.AsSpan(0, 12);
        RandomNumberGenerator.Fill(nonce);
        var body = result.AsSpan(12, clip.Bytes.Length + 1);
        body[0] = (byte)clip.Kind;
        clip.Bytes.CopyTo(body[1..]);
        cipher.Encrypt(nonce, body, body, result.AsSpan(^16), Aad(id));
        return result;
    }

    public Clip Decrypt(Guid id, ReadOnlySpan<byte> encrypted)
    {
        if (encrypted.Length is <= Clip.Overhead or > Clip.Limit + Clip.Overhead)
            throw new InvalidDataException("Неверный размер записи.");
        using var cipher = Cipher();
        var clear = new byte[encrypted.Length - 28];
        try
        {
            cipher.Decrypt(encrypted[..12], encrypted[12..^16], encrypted[^16..], clear, Aad(id));
            return new Clip((ClipType)clear[0], clear[1..]);
        }
        finally { CryptographicOperations.ZeroMemory(clear); }
    }
}

// Only these two fields may be persisted for an incomplete activation, inside DPAPI.
// The invite and its bearer are never written to disk.
public sealed class PendingDevice
{
    public Pairing Device { get; }
    public string InviteFingerprint { get; }

    public PendingDevice(Pairing device, string inviteFingerprint)
    {
        if (!device.IsDevice || inviteFingerprint.Length != 64 || !inviteFingerprint.All(char.IsAsciiHexDigit))
            throw new InvalidDataException();
        Device = device;
        InviteFingerprint = inviteFingerprint;
    }
}

public sealed class Activation
{
    public PendingDevice Pending { get; }
    public Pairing Device => Pending.Device;
    internal string InviteBearer { get; }

    public Activation(string server, string invitation, PendingDevice? previous = null)
    {
        var endpoint = Pairing.NormalizeServer(server);
        Pairing.ValidateDoubleCode(invitation, "ct2.");
        var fingerprint = Pairing.Digest(invitation);
        string prefix = "dt2." + invitation[4..48];
        // Re-use exactly D after a lost response, not for another invite or host.
        Pending = previous != null && previous.Device.Server == endpoint &&
            previous.InviteFingerprint == fingerprint && previous.Device.Code.StartsWith(prefix, StringComparison.Ordinal)
            ? previous
            : new PendingDevice(new Pairing(endpoint, prefix + Pairing.NewDeviceSecret()), fingerprint);
        InviteBearer = Pairing.Token("clipturn/pair/v2:", invitation[48..]);
    }
}
