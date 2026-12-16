using System.Drawing;

namespace BuferTurn;

internal sealed partial class Popup
{
    const int ConfigTop = 94, FooterReserve = PanelHeight - ConfigTop - 378;
    int settingsContentHeight = 378;
    Point? trayAnchor;
    bool anchoring;
#if BUFERTURN_ISOLATED_QA
    Rectangle? qaLayoutWorkArea;
#endif

    void SetSettingsContentHeight(int logicalHeight)
    {
        settingsContentHeight = logicalHeight;
        config.AutoScrollMinSize = new Size(0, LogicalToDeviceUnits(logicalHeight));
    }

    Rectangle WorkAreaFor(Point point)
    {
#if BUFERTURN_ISOLATED_QA
        if (qaLayoutWorkArea is { } fixture) return fixture;
#endif
        return Screen.FromPoint(point).WorkingArea;
    }

    void ReanchorPage()
    {
        if (!Visible || Disposing || IsDisposed || activeUpdateDialog != null || trayAnchor is not Point anchor) return;
        AnchorPopup(anchor, WorkAreaFor(anchor));
    }

    void AnchorPopup(Point point, Rectangle work)
    {
        if (anchoring) return;
        trayAnchor = point;
        anchoring = true;
        try
        {
            var size = LogicalToDeviceUnits(new Size(PanelWidth, PanelHeight));
            int content = LogicalToDeviceUnits(settingsContentHeight);
            int top = LogicalToDeviceUnits(ConfigTop);
            int footer = LogicalToDeviceUnits(FooterReserve);
            if (settings)
                size.Height = Math.Max(size.Height, top + content + footer);

            var target = PanelPlacement.At(point, work, size, LogicalToDeviceUnits(8));
            Bounds = target;
            sheet.Size = new Size(size.Width, Math.Max(LogicalToDeviceUnits(435), target.Height));
            // A real small work area still scrolls; the regular settings page
            // gets enough space for its last button without stealing feed height.
            if (settings)
            {
                config.AutoScrollMinSize = new Size(0, content);
                config.Height = Math.Max(1, sheet.Height - config.Top - footer);
                if (config.Height >= content) config.AutoScrollPosition = Point.Empty;
            }
            SetCardGeometry();
        }
        finally { anchoring = false; }
    }
}
