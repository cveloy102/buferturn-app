using System.Drawing.Imaging;
using System.Runtime.InteropServices;

namespace BuferTurn;

// Only fixed, application-owned messages may cross the clipboard/UI boundary.
internal sealed class ClipboardIssue(string message) : Exception(message);

internal static class NativeClipboard
{
    const string Excluded = "ExcludeClipboardContentFromMonitorProcessing";

    [DllImport("user32.dll")] public static extern uint GetClipboardSequenceNumber();

    public static Clip Read()
    {
        var before = GetClipboardSequenceNumber();
        var obj = Clipboard.GetDataObject() ?? throw new ClipboardIssue("Буфер пуст. Скопируйте текст или изображение.");
        var result = ReadFrom(obj);
        if (before != GetClipboardSequenceNumber())
            throw new ClipboardIssue("Буфер изменился. Повторите действие.");
        return result;
    }

    // Work on a single snapshot. Never inspect privacy flags on one object and read another.
    internal static Clip ReadFrom(IDataObject obj)
    {
        // Be conservative: even if a source sets one of the allow DWORDs to 1, skip it.
        string[] privateFormats = [Excluded, "CanIncludeInClipboardHistory",
            "CanUploadToCloudClipboard", "Clipboard Viewer Ignore", "Password Manager"];
        if (privateFormats.Any(name => obj.GetDataPresent(name, false)))
            throw new ClipboardIssue("Источник запретил сохранение этого фрагмента.");

        if (obj.TryGetData<MemoryStream>("PNG", false, out var png))
        {
            using (png)
            {
                if (png.Length > Clip.Limit) throw new ClipboardIssue("PNG больше 5 МиБ.");
                using var bitmap = Decode(new Clip(ClipType.Png, png.ToArray()));
                return Encode(bitmap);
            }
        }
        if (obj.TryGetData<Bitmap>(DataFormats.Bitmap, true, out var image))
        {
            using (image) return Encode(image);
        }
        if (obj.TryGetData<string>(DataFormats.UnicodeText, true, out var text))
        {
            if (text.Length > Clip.Limit) throw new ClipboardIssue("Текст больше 5 МиБ.");
            if (Pairing.ContainsCode(text)) throw new ClipboardIssue("Код подключения не сохраняется и не отправляется.");
            return Clip.FromText(text);
        }
        throw new ClipboardIssue("Скопируйте текст или изображение.");
    }

    static Clip Encode(Image image)
    {
        Clip.CheckDimensions(image.Width, image.Height);
        // Flatten source metadata; accept one frame only.
        using var bitmap = new Bitmap(image.Width, image.Height, PixelFormat.Format32bppArgb);
        using (var graphics = Graphics.FromImage(bitmap))
            graphics.DrawImageUnscaled(image, 0, 0);
        using var stream = new MemoryStream();
        bitmap.Save(stream, ImageFormat.Png);
        if (stream.Length > Clip.Limit) throw new ClipboardIssue("PNG больше 5 МиБ.");
        return new Clip(ClipType.Png, stream.ToArray());
    }

    public static Bitmap Decode(Clip clip)
    {
        using var source = new MemoryStream(clip.Bytes, writable: false);
        using var image = Image.FromStream(source, useEmbeddedColorManagement: false, validateImageData: true);
        if (image.RawFormat.Guid != ImageFormat.Png.Guid || image.Width != clip.Width || image.Height != clip.Height)
            throw new InvalidDataException("Не удалось прочитать PNG.");
        return new Bitmap(image);
    }

    public static void Write(Clip clip) =>
        Provide(clip, data => Clipboard.SetDataObject(data, true, 4, 35));

    internal static void Provide(Clip clip, Action<IDataObject> output)
    {
        var data = new DataObject();
        using var exclude = new MemoryStream([1, 0, 0, 0]);
        data.SetData(Excluded, false, exclude);
        if (clip.Kind == ClipType.Text)
        {
            data.SetText(clip.ReadText(), TextDataFormat.UnicodeText);
            output(data);
            return;
        }
        using var bitmap = Decode(clip);
        using var png = new MemoryStream(clip.Bytes, writable: false);
        data.SetImage(bitmap);
        data.SetData("PNG", false, png);
        output(data);
    }
}
