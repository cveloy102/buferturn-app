#if BUFERTURN_ISOLATED_QA
using System.Runtime.InteropServices;
using System.Text;

namespace BuferTurn;

internal static class QaWindowStation
{
    // A window station owns the clipboard, not an individual desktop in WinSta0.
    // These are QA-only calls, before any WinForms handles; we never switch the user's desktop.
    // https://learn.microsoft.com/windows/win32/winstation/window-stations
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern nint CreateWindowStation(string name, uint flags, uint access, nint security);
    [DllImport("user32.dll", SetLastError = true)]
    static extern bool SetProcessWindowStation(nint station);
    [DllImport("user32.dll")] static extern nint GetProcessWindowStation();
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern nint CreateDesktop(string name, string? device, nint mode, uint flags, uint access, nint security);
    [DllImport("user32.dll", SetLastError = true)]
    static extern bool SetThreadDesktop(nint desktop);
    [DllImport("user32.dll")] static extern nint GetThreadDesktop(uint thread);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool GetUserObjectInformation(nint handle, int index, StringBuilder buffer, int bytes, out int used);

    static bool Named(nint handle, string expected)
    {
        var sb = new StringBuilder(160);
        return handle != 0 && GetUserObjectInformation(handle, 2, sb, sb.Capacity * sizeof(char), out _)
            && string.Equals(expected, sb.ToString(), StringComparison.Ordinal);
    }

    internal static Func<bool>? Enter()
    {
        var stationName = "BuferTurnClipboardQa-" + Guid.NewGuid().ToString("N");
        const string desktopName = "BuferTurnTestDesktop";
        const uint access = 0x3f; // enum/read attrs, clipboard, create desktop, write attrs, global atoms
        var station = CreateWindowStation(stationName, 0, access, 0);
        if (!Named(station, stationName) || !SetProcessWindowStation(station)) return null;
        const uint desktopAccess = 0x00C7; // read objects, create window/menu, enumerate, write objects; no switch
        var desktop = CreateDesktop(desktopName, null, 0, 0, desktopAccess, 0);
        if (desktop == 0 || !SetThreadDesktop(desktop)) return null;
        bool Check() => Named(GetProcessWindowStation(), stationName) && Named(GetThreadDesktop(GetCurrentThreadId()), desktopName);
        // Keep handles open in this short-lived, explicitly noninteractive process. OS closes both on exit.
        return Check() ? Check : null;
    }
}

internal sealed partial class Popup
{
    internal static int TestOsClipboardOffline(string reportPath)
    {
        if (File.Exists(reportPath)) return 80;
        var guard = QaWindowStation.Enter();
        if (guard == null)
        {
            File.WriteAllText(reportPath, "Private window station unavailable; no clipboard access.\n");
            return 81;
        }
        try
        {
            Verify(guard());
            const string text = "BT_WINDOWS_ISOLATED_TEXT_151226";
            Clipboard.SetText(text, TextDataFormat.UnicodeText);
            Verify(guard() && NativeClipboard.Read().ReadText() == text);
            var checkedText = NativeClipboard.Read();
            NativeClipboard.Write(checkedText);
            Verify(guard() && Clipboard.GetText(TextDataFormat.UnicodeText) == text);
            try { NativeClipboard.Read(); return 82; } // Own managed copy is excluded from recapture.
            catch (ClipboardIssue) { }
            var expected = FixturePng();
            using var image = NativeClipboard.Decode(expected);
            var data = new DataObject();
            data.SetImage(image);
            Verify(guard());
            Clipboard.SetDataObject(data, true);
            Verify(guard());
            var got = NativeClipboard.Read();
            using var pixels = NativeClipboard.Decode(got);
            Verify(pixels.Width == image.Width && pixels.Height == image.Height);
            for (int y = 0; y < image.Height; y++)
                for (int x = 0; x < image.Width; x++)
                    Verify(image.GetPixel(x, y).ToArgb() == pixels.GetPixel(x, y).ToArgb());
            Verify(guard());
            NativeClipboard.Write(got);
            Verify(guard());
            var output = Clipboard.GetDataObject() ?? throw new InvalidOperationException();
            Verify(output.TryGetData<MemoryStream>("PNG", false, out var saved) && saved.ToArray().SequenceEqual(got.Bytes));
            Clipboard.Clear();
            File.WriteAllText(reportPath, "OS clipboard on an independently named, validated noninteractive window station: exact text, 108000 PNG pixels, exact PNG bytes after copy, own-write exclusion. Interactive clipboard untouched.\n");
            return 0;
        }
        catch (Exception ex)
        {
            File.WriteAllText(reportPath, $"Isolated OS clipboard unavailable after validation ({ex.GetType().Name}); no fallback to interactive clipboard.\n");
            return 83;
        }
    }
}
#endif
