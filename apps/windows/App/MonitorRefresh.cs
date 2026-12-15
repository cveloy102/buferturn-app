using System.Runtime.InteropServices;

namespace BuferTurn;

internal static class MonitorRefresh
{
    [StructLayout(LayoutKind.Explicit, Size = 220)]
    struct DisplayMode
    {
        [FieldOffset(68)] public ushort Size;
        [FieldOffset(184)] public uint Frequency;
    }

    [DllImport("user32.dll", EntryPoint = "EnumDisplaySettingsW", CharSet = CharSet.Unicode)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool EnumDisplaySettings(string device, int mode, ref DisplayMode settings);

    public static int GetHz(Screen screen)
    {
        var mode = new DisplayMode { Size = (ushort)Marshal.SizeOf<DisplayMode>() };
        return EnumDisplaySettings(screen.DeviceName, -1, ref mode) && mode.Frequency is >= 24 and <= 480
            ? (int)mode.Frequency : 0;
    }
}