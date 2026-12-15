using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms.Automation;
using BuferTurn.Updates;

namespace BuferTurn.Setup;

internal sealed class SetupWindow : Form
{
    static readonly Color Back = Color.FromArgb(0x10, 0x10, 0x10);
    static readonly Color Tile = Color.FromArgb(0x18, 0x18, 0x18);
    static readonly Color Ink = Color.FromArgb(0xE8, 0xE4, 0xD9);
    static readonly Color Muted = Color.FromArgb(0xAA, 0xA7, 0x9F);
    static readonly Color Accent = Color.FromArgb(0xF0, 0x44, 0x3E);
    static readonly Color Mint = Color.FromArgb(0x8C, 0xDB, 0xAD);
    static readonly Color Error = Color.FromArgb(0xFF, 0x9B, 0x91);
    static readonly Lazy<PrivateFontCollection> Inter = new(LoadInter);
    readonly Button primary, cancel;
    readonly Label status, heading;
    readonly CheckBox launch;
    readonly SetupProgress progress;
    readonly Action<IProgress<int>, CancellationToken> action;
    readonly bool remove, screenshot;
    readonly string verb;
    CancellationTokenSource? cancellation;
    public bool Completed { get; private set; }
    public bool OpenAfterSetup => launch.Checked;

    public SetupWindow(SetupIdentity target, SetupIdentity? installed, string installPath, bool remove,
        Action<IProgress<int>, CancellationToken> run, bool screenshot = false)
    {
        action = run;
        this.remove = remove; this.screenshot = screenshot;
        verb = remove ? "Удалить" : installed == null ? "Установить" : "Обновить";
        var update = installed != null && !remove;
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(516, 342);
        MaximumSize = new Size(920, 690);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        MinimizeBox = false;
        ShowInTaskbar = !screenshot;
        Font = NewFont(9.5f);
        BackColor = Background; ForeColor = Foreground;
        Text = "BuferTURN · " + (remove ? "удаление" : update ? "обновление" : "установка");
        var logo = ImageResource();
        var picture = new PictureBox
        {
            Bounds = new Rectangle(22, 22, 62, 62), SizeMode = PictureBoxSizeMode.Zoom,
            Image = logo, AccessibleRole = AccessibleRole.Graphic, AccessibleName = "Буфер обмена BuferTURN"
        };
        picture.Disposed += (_, _) => logo.Dispose();
        var eyebrow = Caption(remove ? "УДАЛЕНИЕ / WINDOWS" : update ? "ОБНОВЛЕНИЕ / WINDOWS" : "УСТАНОВКА / WINDOWS",
            new Rectangle(100, 26, 386, 21), Accent, 9.3f);
        heading = Caption("BuferTURN", new Rectangle(98, 47, 383, 40), Foreground, 23);
        var description = Caption(remove ? "Приложение будет удалено. История и подключение сохранятся." :
            update ? $"С версии {installed!.Version} на {target.Version}. Группа и история сохранятся." :
            "Одна лента буфера на ваших устройствах.", new Rectangle(24, 102, 464, 42), Tone, 10.2f);

        var info = new Panel { Bounds = new Rectangle(24, 151, 468, 65), BackColor = Surface };
        info.Controls.AddRange([
            Caption("WINDOWS X64  ·  " + target.Version, new Rectangle(12, 7, 441, 20), Foreground, 9.2f),
            Caption(installPath, new Rectangle(12, 29, 441, 28), Tone, 8.8f)
        ]);
        progress = new SetupProgress { Bounds = new Rectangle(24, 222, 468, 6), AccessibleName = "Прогресс установки", Visible = false };
        status = Caption("Для текущего пользователя, без прав администратора.", new Rectangle(24, 237, 468, 32), Tone, 9);
        status.LiveSetting = AutomationLiveSetting.Polite;
        launch = new CheckBox
        {
            Text = "Открыть BuferTURN", Bounds = new Rectangle(24, 284, 183, 32), Visible = false, AutoSize = false,
            ForeColor = Foreground, CheckAlign = ContentAlignment.MiddleLeft, AccessibleName = "Открыть BuferTURN после установки"
        };
        cancel = MakeButton("Отмена", new Rectangle(222, 281, 120, 41), false);
        primary = MakeButton(verb, new Rectangle(352, 281, 140, 41), true);
        primary.Click += async (_, _) => await Apply();
        cancel.Click += (_, _) => { if (cancellation != null) cancellation.Cancel(); else Close(); };
        AcceptButton = primary;
        CancelButton = cancel;
        Controls.AddRange([picture, eyebrow, heading, description, info, progress, status, launch, cancel, primary]);
        FormClosing += (_, e) =>
        {
            if (cancellation == null) return;
            e.Cancel = true;
            if (!remove) cancellation.Cancel();
        };
    }

    protected override bool ShowWithoutActivation => screenshot;

    async Task Apply()
    {
        if (Completed) { Close(); return; }
        if (cancellation != null) return;
        using var tokenSource = new CancellationTokenSource();
        cancellation = tokenSource;
        progress.Visible = true;
        progress.Position = 0;
        primary.Enabled = false;
        cancel.Enabled = !remove;
        status.ForeColor = Tone;
        status.Text = remove ? "Удаляю установленные файлы…" : "Проверяю и устанавливаю файлы…";
        var progressUI = new Progress<int>(amount =>
        {
            progress.Position = amount;
            if (amount >= 82 && !remove && !Completed) status.Text = "Сохраняю новую версию и ярлык…";
        });
        try
        {
            await Task.Run(() => action(progressUI, tokenSource.Token));
            Completed = true;
            heading.Text = remove ? "Удалено" : "Всё готово";
            status.ForeColor = SystemInformation.HighContrast ? SystemColors.WindowText : Mint;
            status.Text = remove ? "Локальные данные и привязка не удалены." : "BuferTURN установлен. Можно открыть.";
            progress.Position = 100;
            launch.Visible = !remove;
            cancel.Visible = false;
            primary.Text = "Готово";
        }
        catch (OperationCanceledException)
        {
            status.Text = "Отменено. Можно попробовать снова.";
            primary.Text = verb;
        }
        catch (Exception error)
        {
            status.ForeColor = SystemInformation.HighContrast ? SystemColors.WindowText : Error;
            status.Text = error is UpdateRejected { Reason: "not-an-upgrade" } ? "Эта версия не новее установленной."
                : "Не удалось завершить. Закройте BuferTURN и повторите.";
            primary.Text = "Повторить";
        }
        finally { cancellation = null; primary.Enabled = cancel.Enabled = true; }
    }

    static Color Background => SystemInformation.HighContrast ? SystemColors.Window : Back;
    static Color Foreground => SystemInformation.HighContrast ? SystemColors.WindowText : Ink;
    static Color Tone => SystemInformation.HighContrast ? SystemColors.WindowText : Muted;
    static Color Surface => SystemInformation.HighContrast ? SystemColors.Control : Tile;

    static Label Caption(string text, Rectangle bounds, Color color, float size)
    {
        var font = NewFont(size);
        var c = new Label { Text = text, Bounds = bounds, ForeColor = color, Font = font,
            TextAlign = ContentAlignment.MiddleLeft, AutoEllipsis = true, UseMnemonic = false };
        c.Disposed += (_, _) => font.Dispose();
        return c;
    }

    static Button MakeButton(string text, Rectangle bounds, bool main)
    {
        var font = NewFont(10);
        var b = new Button
        {
            Text = text, Bounds = bounds, Font = font, FlatStyle = FlatStyle.Flat, UseVisualStyleBackColor = false,
            BackColor = main && !SystemInformation.HighContrast ? Accent : Surface,
            ForeColor = main && !SystemInformation.HighContrast ? Back : Foreground,
            Cursor = Cursors.Hand, AccessibleName = text
        };
        b.TextChanged += (_, _) => b.AccessibleName = b.Text;
        b.FlatAppearance.BorderColor = main ? Accent : Tone;
        b.Disposed += (_, _) => font.Dispose();
        return b;
    }

    static PrivateFontCollection LoadInter()
    {
        var fonts = new PrivateFontCollection();
        using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("BuferTurn.Setup.Inter.ttf");
        if (stream == null) return fonts;
        using var copy = new MemoryStream();
        stream.CopyTo(copy);
        var buffer = copy.ToArray();
        // GDI+ refers to this buffer until process exit; always private to setup.
        nint p = Marshal.AllocHGlobal(buffer.Length);
        try { Marshal.Copy(buffer, 0, p, buffer.Length); fonts.AddMemoryFont(p, buffer.Length); }
        catch { Marshal.FreeHGlobal(p); }
        return fonts;
    }

    static Font NewFont(float size) => Inter.Value.Families.FirstOrDefault() is { } font
        ? new Font(font, size) : new Font("Segoe UI", size);

    static Image ImageResource()
    {
        using var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("BuferTurn.Setup.Brand.png")
            ?? throw new InvalidDataException();
        using var picture = Image.FromStream(stream);
        return new Bitmap(picture);
    }

    sealed class SetupProgress : Control
    {
        int amount;
        [System.ComponentModel.DesignerSerializationVisibility(System.ComponentModel.DesignerSerializationVisibility.Hidden)]
        internal int Position
        {
            set { amount = Math.Clamp(value, 0, 100); Invalidate(); }
        }
        public SetupProgress()
        {
            AccessibleRole = AccessibleRole.ProgressBar;
            SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint | ControlStyles.UserPaint, true);
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            int radius = Math.Max(2, Height / 2);
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            using var muted = new SolidBrush(Surface);
            using var ink = new SolidBrush(SystemInformation.HighContrast ? SystemColors.Highlight : Accent);
            e.Graphics.FillRoundedRectangle(muted, new Rectangle(0, 0, Width, Height), new Size(radius, radius));
            int visible = Width * amount / 100;
            if (visible >= radius) e.Graphics.FillRoundedRectangle(ink, new Rectangle(0, 0, visible, Height), new Size(radius, radius));
        }
    }
}