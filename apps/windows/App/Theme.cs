using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Runtime.InteropServices;

namespace BuferTurn;

internal static class Theme
{
    // «Пульт / Windows», Terminal 2.0 palette. Windows high-contrast mode wins.
    public static bool HighContrast => SystemInformation.HighContrast;
    public static Color Ink => HighContrast ? SystemColors.WindowText : Color.FromArgb(0xE8, 0xE4, 0xD9);
    public static Color Muted => HighContrast ? SystemColors.WindowText : Color.FromArgb(0xAA, 0xA7, 0x9F);
    public static Color Back => HighContrast ? SystemColors.Window : Color.FromArgb(0x10, 0x10, 0x10);
    public static Color Card => HighContrast ? SystemColors.Window : Color.FromArgb(0x18, 0x18, 0x18);
    public static Color Pick => HighContrast ? SystemColors.Highlight : Color.FromArgb(0x24, 0x22, 0x20);
    public static Color Line => HighContrast ? SystemColors.WindowText : Color.FromArgb(0x35, 0x35, 0x35);
    public static Color Accent => HighContrast ? SystemColors.Highlight : Color.FromArgb(0xF0, 0x44, 0x3E);
    public static Color AccentInk => HighContrast ? SystemColors.HighlightText : Color.FromArgb(0x10, 0x10, 0x10);
    public static Color Mint => HighContrast ? SystemColors.WindowText : Color.FromArgb(0x8C, 0xDB, 0xAD);
    public static Color Danger => HighContrast ? SystemColors.WindowText : Color.FromArgb(0xFF, 0x9B, 0x91);

    // GDI+ fonts private to this process, never installed into Windows. The backing buffer
    // must live for the lifetime of the collection. Distinct collections separate the Inter faces.
    sealed class Typeface
    {
        readonly PrivateFontCollection fonts = new();
        public Typeface(string name)
        {
            using var source = typeof(Theme).Assembly.GetManifestResourceStream("BuferTurn.Fonts." + name);
            if (source is null) return;
            using var bytes = new MemoryStream();
            source.CopyTo(bytes);
            nint storage = Marshal.AllocHGlobal((int)bytes.Length);
            try
            {
                Marshal.Copy(bytes.GetBuffer(), 0, storage, (int)bytes.Length);
                fonts.AddMemoryFont(storage, (int)bytes.Length);
            }
            catch
            {
                Marshal.FreeHGlobal(storage);
                throw;
            }
        }

        public bool HasFont => fonts.Families.Length != 0;

        public Font Create(float size, string fallback, FontStyle fallbackStyle = FontStyle.Regular)
        {
            var family = fonts.Families.FirstOrDefault();
            return family == null || !family.IsStyleAvailable(FontStyle.Regular)
                ? new Font(fallback, size, fallbackStyle)
                : new Font(family, size, FontStyle.Regular);
        }
    }

    static readonly Lazy<Typeface> mono = new(() => new("JetBrainsMono-Medium.ttf"));
    static readonly Lazy<Typeface> body = new(() => new("Inter-Medium.ttf"));
    static readonly Lazy<Typeface> display = new(() => new("Inter-Display-Black.ttf"));
    internal static bool EmbeddedFonts => mono.Value.HasFont && body.Value.HasFont && display.Value.HasFont;
    public static Font Mono(float size) => mono.Value.Create(size, "Consolas");
    public static Font Body(float size) => body.Value.Create(size, "Segoe UI");
    public static Font Display(float size) => display.Value.Create(size, "Segoe UI", FontStyle.Bold);

    public static Icon TrayIcon(bool copied = false)
    {
        string asset = copied ? "TrayCopied.ico" : "Tray.ico";
        using var stream = typeof(Theme).Assembly.GetManifestResourceStream("BuferTurn.Brand." + asset)
            ?? throw new InvalidOperationException("Missing an embedded BuferTURN tray icon.");
        return new Icon(stream, SystemInformation.SmallIconSize);
    }

    public static void DrawText(Graphics g, string text, Font font, Color ink, Rectangle bounds,
        StringAlignment align = StringAlignment.Near)
    {
        if (bounds.Width < 2 || bounds.Height < 2) return;
        using var brush = new SolidBrush(ink);
        using var style = new StringFormat(StringFormat.GenericDefault)
        {
            Alignment = align, LineAlignment = StringAlignment.Center,
            Trimming = StringTrimming.EllipsisCharacter, FormatFlags = StringFormatFlags.NoWrap
        };
        var old = g.TextRenderingHint;
        g.TextRenderingHint = TextRenderingHint.AntiAliasGridFit;
        g.DrawString(text, font, brush, bounds, style);
        g.TextRenderingHint = old;
    }

    public enum ButtonKind { Neutral, Primary, Quiet, Risk }

    public static Button Button(string caption, Rectangle bounds, EventHandler click, ButtonKind kind = ButtonKind.Neutral)
    {
        var font = Body(kind == ButtonKind.Primary ? 10.4f : 9.7f);
        var button = new PlateButton(kind)
        {
            Text = caption, Bounds = bounds, Font = font, BackColor = Back, ForeColor = Ink,
            Cursor = Cursors.Hand, UseMnemonic = false, TabStop = true, AccessibleRole = AccessibleRole.PushButton
        };
        button.Click += click;
        button.Disposed += (_, _) => font.Dispose();
        return button;
    }

    sealed class PlateButton : Button
    {
        readonly ButtonKind kind;
        bool hovering, pressed;

        public PlateButton(ButtonKind kind)
        {
            this.kind = kind;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
            FlatStyle = FlatStyle.Flat;
            FlatAppearance.BorderSize = 0;
            UseVisualStyleBackColor = false;
        }

        protected override void OnMouseEnter(EventArgs e) { base.OnMouseEnter(e); hovering = true; Invalidate(); }
        protected override void OnMouseLeave(EventArgs e) { base.OnMouseLeave(e); hovering = false; pressed = false; Invalidate(); }
        protected override void OnMouseDown(MouseEventArgs e) { base.OnMouseDown(e); pressed = e.Button == MouseButtons.Left; Invalidate(); }
        protected override void OnMouseUp(MouseEventArgs e) { base.OnMouseUp(e); pressed = false; Invalidate(); }
        protected override void OnGotFocus(EventArgs e) { base.OnGotFocus(e); Invalidate(); }
        protected override void OnLostFocus(EventArgs e) { base.OnLostFocus(e); Invalidate(); }
        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.Clear(Back);
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            int U(int n) => LogicalToDeviceUnits(n);
            var border = new Rectangle(1, 1, Width - 3, Height - 3);
            var primary = kind == ButtonKind.Primary && Enabled;
            var fill = primary ? (pressed || hovering ? ColorBlend(Accent, Back, .11) : Accent)
                : !Enabled || kind == ButtonKind.Quiet && !hovering ? Back : pressed || hovering ? Pick : Card;
            var ink = !Enabled ? Muted : primary ? AccentInk : kind == ButtonKind.Risk ? Danger : Ink;
            var outline = Focused ? (primary ? Ink : Accent) : primary ? Accent
                : Enabled && hovering ? Muted : kind != ButtonKind.Quiet ? Line : fill;
            if (HighContrast && primary) fill = Accent;
            using var brush = new SolidBrush(fill);
            using var frame = new Pen(outline, Focused ? U(2) : U(1));
            if (border.Width < 4 || border.Height < 4) return;
            e.Graphics.FillRoundedRectangle(brush, border, new Size(U(14), U(14)));
            e.Graphics.DrawRoundedRectangle(frame, border, new Size(U(14), U(14)));
            var target = Rectangle.Inflate(border, -U(9), -U(3));
            DrawText(e.Graphics, Text, Font, ink, target, StringAlignment.Center);
        }
    }

    static Color ColorBlend(Color front, Color back, double opacity) => Color.FromArgb(
        (int)(front.R * (1 - opacity) + back.R * opacity),
        (int)(front.G * (1 - opacity) + back.G * opacity),
        (int)(front.B * (1 - opacity) + back.B * opacity));
}

internal sealed partial class HistoryList : Control
{
    sealed class Row(Entry entry) : IDisposable
    {
        public Entry Entry => entry;
        public string Preview { get; } = entry.Clip.Preview();
        public Bitmap? Thumb { get; set; }
        IReadOnlyList<WebLink>? links;
        public IReadOnlyList<WebLink> Links => links ??= entry.Clip.Kind == ClipType.Text && !entry.Clip.ContainsCredential
            ? WebLinks.Extract(entry.Clip.ReadText()) : [];
        public bool ThumbTried { get; set; }
        public bool Disposed { get; private set; }
        public override string ToString() =>
            $"{(Preview.Length == 0 ? "Пробелы" : Preview)}, {Entry.Created.LocalDateTime:dd.MM HH:mm}. Enter: скопировать." +
            (entry.Clip.Kind == ClipType.Text ? " Ctrl+Enter: открыть ссылку, если она есть." : "");

        public void Dispose() { Disposed = true; Thumb?.Dispose(); }
    }

    readonly Font medium = Theme.Mono(8.4f);
    readonly ToolTip rowTip = new() { InitialDelay = 420, ReshowDelay = 170 };
    string? actionTooltip;
    public IReadOnlyList<WebLink> SelectedLinks => (SelectedItem as Row)?.Links ?? [];
    public Entry? Selected => (SelectedItem as Row)?.Entry;
    public event Action? CopyRequested;
    public event Action? ItemOpened;
    public event Action? LinkRequested;


    int thumbnailJobs, thumbnailDpiEpoch;
    public bool IsThumbnailReady(int index) => index >= 0 && index < rows.Count && rows[index].Thumb != null;

    async void EnsureThumbnail(Row row, int width, int height)
    {
        if (row.Entry.Clip.Kind != ClipType.Png || row.ThumbTried || thumbnailJobs >= 2) return;
        row.ThumbTried = true;
        thumbnailJobs++;
        int epoch = thumbnailDpiEpoch;
        Bitmap? thumbnail = null;
        try
        {
            thumbnail = await Task.Run(() =>
            {
                using var image = NativeClipboard.Decode(row.Entry.Clip);
                double factor = Math.Min(width / (double)image.Width, height / (double)image.Height);
                int w = Math.Max(1, (int)Math.Floor(image.Width * factor));
                int h = Math.Max(1, (int)Math.Floor(image.Height * factor));
                var scaled = new Bitmap(w, h);
                using var canvas = Graphics.FromImage(scaled);
                canvas.InterpolationMode = InterpolationMode.HighQualityBilinear;
                canvas.DrawImage(image, new Rectangle(0, 0, w, h));
                return scaled;
            });
        }
        catch (Exception) { } // Broken data must not prevent other rows from scrolling.
        finally
        {
            thumbnailJobs--;
            if (epoch != thumbnailDpiEpoch || row.Disposed || Disposing || IsDisposed) thumbnail?.Dispose();
            else
            {
                row.Thumb = thumbnail;
                if (Visible) Invalidate(Viewport);
            }
        }
    }

    Rectangle CopyRect(Rectangle row) =>
        new(row.Right - LogicalToDeviceUnits(50), row.Top + LogicalToDeviceUnits(9),
            LogicalToDeviceUnits(44), LogicalToDeviceUnits(44));

    Rectangle LinkRect(Rectangle row) =>
        new(row.Right - LogicalToDeviceUnits(100), row.Top + LogicalToDeviceUnits(9),
            LogicalToDeviceUnits(44), LogicalToDeviceUnits(44));

    bool IsLinkHit(int i, Point point) =>
        Items[i] is Row { Links.Count: > 0 } && LinkRect(GetItemRectangle(i)).Contains(point);

    void SetActionTooltip(string? label)
    {
        if (actionTooltip == label) return;
        actionTooltip = label;
        rowTip.SetToolTip(this, label);
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        base.OnMouseMove(e);
        int i = IndexFromPoint(e.Location);
        bool copy = i >= 0 && CopyRect(GetItemRectangle(i)).Contains(e.Location);
        bool openLink = i >= 0 && !copy && IsLinkHit(i, e.Location);
        bool preview = i >= 0 && !copy && Items[i] is Row { Entry.Clip.Kind: ClipType.Png };
        Cursor = copy || openLink || preview ? Cursors.Hand : Cursors.Default;
        SetActionTooltip(openLink ? "Открыть ссылку (Ctrl+Enter)" : copy ? "Скопировать (Enter или Ctrl+C)"
            : preview ? "Открыть изображение" : null);
    }

    protected override void OnMouseLeave(EventArgs e)
    {
        base.OnMouseLeave(e);
        SetActionTooltip(null);
    }

    protected override void OnMouseDown(MouseEventArgs e)
    {
        base.OnMouseDown(e);
        if (e.Button is MouseButtons.Left or MouseButtons.Right)
        {
            StopMotion();
            Focus();
            var i = IndexFromPoint(e.Location);
            if (e.Button == MouseButtons.Right || i >= 0) SelectIndex(i, ensureVisible: false);
        }
    }

    protected override void OnMouseUp(MouseEventArgs e)
    {
        base.OnMouseUp(e);
        int i = IndexFromPoint(e.Location);
        if (e.Button != MouseButtons.Left || i < 0) return;
        SelectIndex(i, ensureVisible: false);
        if (CopyRect(GetItemRectangle(i)).Contains(e.Location)) CopyRequested?.Invoke();
        else if (IsLinkHit(i, e.Location))
        {
            if (e.Clicks < 2) LinkRequested?.Invoke();
        }
        else if (Items[i] is Row { Entry.Clip.Kind: ClipType.Png }) ItemOpened?.Invoke();
    }

    protected override void OnMouseDoubleClick(MouseEventArgs e)
    {
        base.OnMouseDoubleClick(e);
        int i = IndexFromPoint(e.Location);
        if (e.Button != MouseButtons.Left || i < 0 || CopyRect(GetItemRectangle(i)).Contains(e.Location)
            || IsLinkHit(i, e.Location) || Items[i] is not Row { Entry.Clip.Kind: ClipType.Text }) return;
        SelectIndex(i, ensureVisible: false);
        CopyRequested?.Invoke();
    }

    void PaintRow(Graphics graphics, Rectangle area, Row row, bool selected)
    {
        int U(int n) => LogicalToDeviceUnits(n);
        using var backdrop = new SolidBrush(Theme.Back);
        graphics.FillRectangle(backdrop, area);
        graphics.SmoothingMode = SmoothingMode.AntiAlias;
        var card = new Rectangle(area.X + 1, area.Y + 1, area.Width - 3, area.Height - U(7));
        if (card.Width <= 10 || card.Height <= 10) return;
        using var fill = new SolidBrush(selected ? Theme.Pick : Theme.Card);
        using var stroke = new Pen(selected && Focused ? Theme.Accent : Theme.Line, U(1));
        graphics.FillRoundedRectangle(fill, card, new Size(U(14), U(14)));
        graphics.DrawRoundedRectangle(stroke, card, new Size(U(14), U(14)));
        var ink = selected && Theme.HighContrast ? SystemColors.HighlightText : Theme.Ink;
        var muted = selected && Theme.HighContrast ? ink : Theme.Muted;
        bool hasLink = row.Links.Count > 0;
        var tile = new Rectangle(area.X + U(10), area.Y + U(9), U(46), U(43));
        using var plate = new SolidBrush(Theme.Back);
        graphics.FillRoundedRectangle(plate, tile, new Size(U(9), U(9)));
        EnsureThumbnail(row, Math.Max(1, tile.Width - U(6)), Math.Max(1, tile.Height - U(6)));
        if (row.Thumb is { } picture)
            graphics.DrawImageUnscaled(picture, tile.X + (tile.Width - picture.Width) / 2, tile.Y + (tile.Height - picture.Height) / 2);
        else if (hasLink) DrawLinkMarker(graphics, tile);
        else Theme.DrawText(graphics, row.Entry.Clip.Kind == ClipType.Text ? "Aa" : "PNG",
            medium, Theme.Muted, tile, StringAlignment.Center);

        int x = area.X + U(68);
        int width = Math.Max(1, (hasLink ? LinkRect(area).Left - U(6) : area.Right - U(56)) - x);
        Theme.DrawText(graphics, row.Preview.Length == 0 ? "Пробелы" : row.Preview, Font, ink,
            new Rectangle(x, area.Y + U(6), width, U(25)));
        string stamp = $"{row.Entry.Created.LocalDateTime:dd.MM  HH:mm}   ·   {Math.Max(1, (row.Entry.Clip.Bytes.Length + 1023) / 1024)} КиБ";
        Theme.DrawText(graphics, stamp, medium, muted, new Rectangle(x, area.Y + U(31), width, U(22)));
        var copy = CopyRect(area);
        var action = Rectangle.Inflate(copy, -U(7), -U(7));
        using var frame = new Pen(Theme.Line, U(1));
        graphics.DrawRoundedRectangle(frame, action, new Size(U(8), U(8)));
        using var glyph = new Pen(ink, Math.Max(1f, 1.3f * DeviceDpi / 96f)) { LineJoin = LineJoin.Round };
        var glyphX = action.Left + U(9); var glyphY = action.Top + U(8);
        var topCard = new Rectangle(glyphX + U(4), glyphY + U(3), U(9), U(11));
        graphics.DrawRoundedRectangle(glyph, topCard, new Size(U(2), U(2)));
        graphics.DrawLines(glyph, [new Point(glyphX + U(8), glyphY), new Point(glyphX, glyphY),
            new Point(glyphX, glyphY + U(11))]);
        if (hasLink)
        {
            var open = Rectangle.Inflate(LinkRect(area), -U(7), -U(7));
            graphics.DrawRoundedRectangle(frame, open, new Size(U(8), U(8)));
            int left = open.Left + U(8), top = open.Top + U(8);
            Point P(int x, int y) => new(left + U(x), top + U(y));
            graphics.DrawLines(glyph, [P(6, 2), P(1, 2), P(1, 13), P(12, 13), P(12, 8)]);
            graphics.DrawLines(glyph, [P(8, 0), P(14, 0), P(14, 6)]);
            graphics.DrawLine(glyph, P(7, 7), P(14, 0));
        }
    }
    void DrawLinkMarker(Graphics graphics, Rectangle tile)
    {
        var previous = graphics.Save();
        try
        {
            graphics.TranslateTransform(tile.Left + tile.Width / 2f, tile.Top + tile.Height / 2f);
            graphics.RotateTransform(-43);
            float scale = DeviceDpi / 96f;
            using var pen = new Pen(Theme.Ink, 1.65f * scale)
            {
                StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round
            };
            using var ends = new GraphicsPath();
            ends.AddLine(-2.8f * scale, -4.2f * scale, -6.8f * scale, -4.2f * scale);
            ends.AddArc(-11f * scale, -4.2f * scale, 8.4f * scale, 8.4f * scale, -90, -180);
            ends.AddLine(-6.8f * scale, 4.2f * scale, -2.8f * scale, 4.2f * scale);
            ends.StartFigure();
            ends.AddLine(2.8f * scale, -4.2f * scale, 6.8f * scale, -4.2f * scale);
            ends.AddArc(2.6f * scale, -4.2f * scale, 8.4f * scale, 8.4f * scale, -90, 180);
            ends.AddLine(6.8f * scale, 4.2f * scale, 2.8f * scale, 4.2f * scale);
            graphics.DrawPath(pen, ends);
            graphics.DrawLine(pen, -4.1f * scale, 0, 4.1f * scale, 0);
        }
        finally { graphics.Restore(previous); }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            StopMotion();
            foreach (var row in rows) row.Dispose();
            rowTip.Dispose();
            medium.Dispose();
            Font.Dispose();
        }
        base.Dispose(disposing);
    }
}
