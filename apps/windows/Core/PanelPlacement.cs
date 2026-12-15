using System.Drawing;

namespace BuferTurn;

public static class PanelPlacement
{
    // All values are device pixels in virtual desktop coordinates. The taskbar may
    // be on any edge, on a secondary monitor, or hidden (point inside work area).
    public static Rectangle At(Point point, Rectangle work, Size preferred, int margin)
    {
        if (work.Width <= 0 || work.Height <= 0 || preferred.Width <= 0 || preferred.Height <= 0 || margin < 0)
            throw new ArgumentOutOfRangeException();
        int pad = Math.Min(margin, (Math.Min(work.Width, work.Height) - 1) / 2);
        var bounds = Rectangle.Inflate(work, -pad, -pad);
        int width = Math.Min(preferred.Width, bounds.Width);
        int height = Math.Min(preferred.Height, bounds.Height);
        int left = point.X - width / 2;
        int top = point.Y < work.Top + work.Height / 2 ? point.Y + pad : point.Y - height - pad;
        if (point.X < work.Left || point.X >= work.Right)
        {
            left = point.X < work.Left ? bounds.Left : bounds.Right - width;
            top = point.Y - height / 2;
        }
        return new Rectangle(Math.Clamp(left, bounds.Left, bounds.Right - width),
            Math.Clamp(top, bounds.Top, bounds.Bottom - height), width, height);
    }
}
