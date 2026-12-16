using System.Drawing.Drawing2D;
using System.Windows.Forms.Automation;

namespace BuferTurn;

internal sealed partial class Popup : Form
{
    enum Page { Feed, Settings, Archive }
    const AnchorStyles FillSides = AnchorStyles.Left | AnchorStyles.Right;
    const AnchorStyles BottomLeft = AnchorStyles.Bottom | AnchorStyles.Left;
    const int PanelWidth = 432, PanelHeight = 531;
    const int HeaderActionLeft = PanelWidth - 22 - 109;
    const int HeaderTextRight = HeaderActionLeft - 12;
    const string PausedHint = "Лента отключена. Включите обмен в настройках.";
    const string PasteHelp = "Вставленное увидят устройства этой группы.";
    readonly Vault vault;
    readonly StartupRegistration startup;
    readonly Func<Clip> read;
    readonly Action<Clip> write;
    readonly Func<Pairing, Relay> openRelay;
    readonly Func<bool> clipboardFocus;
    readonly Func<IWin32Window, string?> choosePng;
    readonly Action<WebLink> openWebLink;
    PendingDevice? pending;
    History local;
    Pairing? pairing;
    Relay? relay;
    Page page = Page.Feed;
    bool settings => page == Page.Settings;
    bool archive => page == Page.Archive;
    int overlays;
#if BUFERTURN_ISOLATED_QA
    readonly bool nativeQaFullUpdateLayout;
    bool keepOpenDuringLiveQa;
#endif
    bool retrySave, cancelRequested;
    CancellationTokenSource? active;
    public bool Paused { get; private set; }
    public bool Paired => pairing != null;
    public event Action? Copied;
    public event Action? QuitRequested;

    readonly Panel sheet = new() { Bounds = new(0, 0, PanelWidth, PanelHeight) };
    readonly Panel home = new() { Bounds = new(0, 94, PanelWidth, 378) };
    readonly Panel config = new() { Bounds = new(0, 94, PanelWidth, 378), AutoScroll = true };
    readonly HistoryList list = new() { Bounds = new(22, 111, PanelWidth - 44, 265) };
    readonly TextBox server = new() { PlaceholderText = "https://example.org/buferturn", MaxLength = 2048 };
    readonly TextBox code = new() { UseSystemPasswordChar = true, MaxLength = 128, PlaceholderText = "ct2.…" };
    readonly TextBox archiveSearch = new() { PlaceholderText = "Найти в локальном архиве…", MaxLength = 128 };
    readonly Button gear, paste, connect, forget, pauseSwitch, startAtLogin, openArchive, clear;
    readonly Label kicker, title, note, empty, deviceInfo, helper, section, privacy;
    readonly ConnectionLabel badge;
    readonly ToolTip tips = new() { InitialDelay = 550, ReshowDelay = 260 };
    readonly ContextMenuStrip rowMenu = new(), linkPicker = new();
    readonly ToolStripMenuItem menuCopy, menuOpenLink, menuPreview, menuSave, menuArchive, menuDelete;
    readonly System.Windows.Forms.Timer expiry = new() { Interval = 60_000 };

    public Popup(Vault vault) : this(vault, NativeClipboard.Read, NativeClipboard.Write, pair => new Relay(pair),
        StartupRegistration.ForCurrentUser()) { }

    internal Popup(Vault vault, Func<Clip> read, Action<Clip> write, Func<Pairing, Relay> openRelay,
        StartupRegistration startup, FeedSchedule? schedule = null, Func<IWin32Window, string?>? choosePng = null,
        Func<bool>? clipboardFocus = null, Action<WebLink>? openWebLink = null
#if BUFERTURN_ISOLATED_QA
        , bool nativeQaFullUpdateLayout = false
#endif
        )
    {
#if BUFERTURN_ISOLATED_QA
        this.nativeQaFullUpdateLayout = nativeQaFullUpdateLayout;
#endif
        this.vault = vault;
        this.read = read;
        this.write = write;
        this.openRelay = openRelay;
        this.startup = startup;
        this.clipboardFocus = clipboardFocus ?? (() => Visible && ContainsFocus && ActiveForm == this);
        this.choosePng = choosePng ?? ChoosePng;
        this.openWebLink = openWebLink ?? LaunchDefaultBrowser;
        feedSchedule = schedule ?? new();
        (pairing, local, Paused, pending) = vault.Load();
        relay = pairing == null ? null : openRelay(pairing);

        SuspendLayout();
        sheet.SuspendLayout();
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        using var fallbackFont = new Font("Segoe UI", 10);
        Font = (Font)fallbackFont.Clone();
        var formFont = Font;
        Disposed += (_, _) => formFont.Dispose();
        Text = "BuferTURN";
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        FormBorderStyle = FormBorderStyle.None;
        KeyPreview = true;
        TopMost = true;
        DoubleBuffered = true;
        BackColor = Theme.Back;
        ForeColor = Theme.Ink;
        ClientSize = sheet.Size;
        AutoScroll = true;
        Controls.Add(sheet);

        // WinForms transparent labels repaint their parent, not neighboring controls.
        // Give the kicker/title and Settings button disjoint native HWND rectangles.
        kicker = Caption("[ БУФЕР ОБМЕНА / WINDOWS ]", new(22, 11, HeaderTextRight - 22, 22), Theme.Coral, Theme.Mono(8.4f));
        title = new CaptionLabel
        {
            Text = "BuferTURN", MarkAccent = true, AccessibleName = "BuferTURN",
            Bounds = new(19, 30, HeaderTextRight - 19, 49), Font = Theme.Display(25), ForeColor = Theme.Ink
        };
        gear = Theme.Button("Настройки", new(HeaderActionLeft, 26, 109, 44), (_, _) =>
        {
            if (active != null) CancelNetwork();
            else ShowPage(settings ? Page.Feed : Page.Settings);
        });
        gear.Anchor = AnchorStyles.Top | AnchorStyles.Right;
        badge = new ConnectionLabel { Bounds = new(210, 83, 200, 25), Font = Theme.Body(9.6f) };
        badge.Anchor = AnchorStyles.Top | AnchorStyles.Right;

        paste = Theme.Button("", new(22, 0, 388, 52), (_, _) => Primary(), Theme.ButtonKind.Primary);
        paste.Anchor = FillSides | AnchorStyles.Top;
        helper = Caption(PasteHelp, new(22, 58, 388, 22), Theme.Muted, Theme.Body(9.2f));
        section = Caption("ЛЕНТА ГРУППЫ", new(22, 83, 180, 25), Theme.Muted, Theme.Mono(9));
        empty = Caption("", new(22, 99, 388, 137), Theme.Muted, Theme.Body(10.2f), StringAlignment.Center, wrap: true);
        note = Caption("", new(22, 479, 388, 31), Theme.Muted, Theme.Body(9.1f), wrap: true);
        note.LiveSetting = AutomationLiveSetting.Polite;
        note.Anchor = FillSides | AnchorStyles.Bottom;
        privacy = Caption("ЗАШИФРОВАНО · ТОЛЬКО ВАША ГРУППА", new(22, 508, 388, 17), Theme.Muted, Theme.Mono(7.7f));
        privacy.Anchor = BottomLeft;
        home.Anchor = config.Anchor = FillSides | AnchorStyles.Top | AnchorStyles.Bottom;
        sheet.Controls.AddRange([kicker, title, gear, note, privacy, home, config]);
        sheet.Paint += (_, e) => DrawFooterLine(e.Graphics);
        list.Anchor = FillSides | AnchorStyles.Top | AnchorStyles.Bottom;
        list.CopyRequested += () => Do(() => CopySelected());
        list.LinkRequested += () => Do(OpenSelectedLink);
        list.ItemOpened += () => Do(() => PreviewSelected());
        list.ContextMenuStrip = rowMenu;
        menuCopy = new ToolStripMenuItem("Скопировать", null, (_, _) => Do(() => CopySelected()));
        menuOpenLink = new ToolStripMenuItem(LinkActionName, null, (_, _) =>
        {
            if (list.SelectedLinks.Count == 1) Do(OpenSelectedLink);
        }) { AccessibleName = LinkActionName, ShortcutKeyDisplayString = "Ctrl+Enter" };
        menuPreview = new ToolStripMenuItem("Открыть изображение", null, (_, _) => Do(() => PreviewSelected()));
        menuSave = new ToolStripMenuItem("Сохранить PNG…", null, (_, _) => Do(() => SaveSelectedPng()));
        menuArchive = new ToolStripMenuItem("Сохранить локальную копию", null, (_, _) => Do(() => ArchiveSelected()));
        menuDelete = new ToolStripMenuItem("", null, (_, _) => Do(RemoveSelected));
        rowMenu.Items.AddRange([menuCopy, menuOpenLink, menuPreview, menuSave, new ToolStripSeparator(), menuArchive, menuDelete]);
        rowMenu.ShowImageMargin = linkPicker.ShowImageMargin = false;
        foreach (ToolStripItem menuItem in rowMenu.Items) menuItem.ForeColor = Theme.Ink;
        rowMenu.Renderer = linkPicker.Renderer = new ToolStripProfessionalRenderer(new MenuColors());
        rowMenu.Opening += (_, e) =>
        {
            var item = SelectedCurrent();
            if (item == null) { e.Cancel = true; return; }
            menuPreview.Visible = menuSave.Visible = item.Clip.Kind == ClipType.Png;
            UpdateLinkMenu(item.Id);
            menuArchive.Visible = !archive;
            menuDelete.Text = archive ? "Удалить локальную копию…" : "Удалить из группы…";
            menuDelete.Enabled = archive || active == null && !Paused;
        };
        rowMenu.Closed += (_, _) => CheckDeactivate();
        linkPicker.Closed += (_, _) => CheckDeactivate();
        archiveSearch.TextChanged += (_, _) => { if (archive) RefreshList(); };
        archiveSearch.Visible = false;
        SetupInput(archiveSearch, 0, "Поиск в локальном архиве");
        archiveSearch.Bounds = new(22, 11, 388, 32);
        home.Controls.AddRange([paste, helper, section, badge, list, empty, archiveSearch]);
        empty.BringToFront();

        SetupInput(server, 24, "Адрес сервера HTTPS");
        SetupInput(code, 85, "Одноразовый код");
        connect = Theme.Button("Подключить устройство", new(22, 129, 242, 48), (_, _) => Do(Connect), Theme.ButtonKind.Primary);
        forget = Theme.Button("Отключить", new(272, 129, 138, 48), (_, _) => Do(Forget));
        deviceInfo = Caption("", new(22, 183, 388, 31), Theme.Muted, Theme.Body(9.4f), wrap: true);
        pauseSwitch = Theme.Button("", new(22, 220, 388, 44), (_, _) => TogglePause());
        startAtLogin = Theme.Button("", new(22, 270, 388, 44), (_, _) => ToggleStartup());
        openArchive = Theme.Button("", new(22, 320, 388, 44), (_, _) => ShowPage(Page.Archive));
        clear = Theme.Button("Очистить локальный архив…", new(22, 61, 388, 40), (_, _) => Do(ClearLocal), Theme.ButtonKind.Quiet);
        config.Controls.AddRange([
            Caption("СЕРВЕР HTTPS", new(22, 0, 388, 23), Theme.Muted, Theme.Mono(8.7f)), server,
            Caption("ОДНОРАЗОВЫЙ КОД · ct2", new(22, 62, 388, 22), Theme.Muted, Theme.Mono(8.7f)), code,
            connect, forget, deviceInfo, pauseSwitch, startAtLogin, openArchive
        ]);
        // Keeping legacy copies out of the main feed does not delete them.
        home.Controls.Add(clear);
        InitializeUpdateUi();
        server.TextChanged += (_, _) => PairingEdited();
        code.TextChanged += (_, _) => PairingEdited();
        SetTabOrder(home, gear, config);
        SetTabOrder(paste, archiveSearch, clear, list);
        SetTabOrder(server, code, connect, forget, pauseSwitch, startAtLogin, openArchive);
        tips.SetToolTip(gear, "Настройки и подключение (Ctrl+,). Esc закрывает панель.");
        tips.SetToolTip(paste, "Вставить текст или изображение в общую ленту (Ctrl+V)");

        tips.SetToolTip(startAtLogin, "Запускать панель в трее при входе в Windows.");
        feedTimer.Tick += (_, _) => _ = RefreshFeedIfDue();
        expiry.Tick += (_, _) => Do(Expire);
        expiry.Start();
        ShowPage(Page.Feed);
        sheet.ResumeLayout(true);
        ResumeLayout(true);

        DpiChanged += (_, _) =>
        {
            if (IsHandleCreated && !Disposing && !IsDisposed) BeginInvoke(ReanchorPage);
        };
        Deactivate += (_, _) => CheckDeactivate();
        VisibleChanged += (_, _) =>
        {
            if (Disposing || IsDisposed) return;
            if (Visible) StartOrStopFeed(eager: true);
            else
            {
                StartOrStopFeed();
                rowMenu.Close();
                linkPicker.Close();
                // Losing focus while fetching the second field is not a cancellation.
                // Keep the masked control itself, never a second string or persisted draft.
                ResetBox(archiveSearch);
            }
        };
        FormClosing += (_, e) =>
        {
            if (e.CloseReason != CloseReason.UserClosing) return;
            e.Cancel = true;
            if (settings) ResetBox(code); // Alt+F4 is explicit, unlike focus loss.
            Hide();
        };
    }

    void DrawFooterLine(Graphics g)
    {
        using var line = new Pen(Theme.Line);
        int x = LogicalToDeviceUnits(22);
        int y = sheet.Height - LogicalToDeviceUnits(60);
        g.DrawLine(line, x, y, sheet.Width - x, y);
    }

    void CheckDeactivate()
    {
#if BUFERTURN_ISOLATED_QA
        if (keepOpenDuringLiveQa) return;
#endif
        if (!IsHandleCreated || Disposing || IsDisposed) return;
        BeginInvoke(() =>
        {
            if (Visible && overlays == 0 && activeUpdateDialog == null && !rowMenu.Visible && !linkPicker.Visible && ActiveForm != this && !ContainsFocus) Hide();
        });
    }

    sealed class MenuColors : ProfessionalColorTable
    {
        public override Color MenuItemSelected => Theme.Pick;
        public override Color MenuItemSelectedGradientBegin => Theme.Pick;
        public override Color MenuItemSelectedGradientEnd => Theme.Pick;
        public override Color MenuBorder => Theme.Line;
        public override Color MenuItemBorder => Theme.Line;
        public override Color ToolStripDropDownBackground => Theme.Card;
        public override Color SeparatorDark => Theme.Line;
        public override Color SeparatorLight => Theme.Line;
    }

    static void SetTabOrder(params Control[] controls)
    {
        for (int i = 0; i < controls.Length; ++i) controls[i].TabIndex = i;
    }

    static void SetupInput(TextBox box, int y, string name)
    {
        box.Bounds = new Rectangle(22, y, 388, 34);
        box.BackColor = Theme.Card;
        box.ForeColor = Theme.Ink;
        box.BorderStyle = BorderStyle.FixedSingle;
        box.AccessibleName = name;
    }

    static void ResetBox(TextBox box)
    {
        if (box.IsDisposed) return;
        box.Clear();
        if (box.IsHandleCreated) box.ClearUndo();
    }

    static Label Caption(string text, Rectangle bounds, Color color, Font font,
        StringAlignment align = StringAlignment.Near, bool wrap = false) => new CaptionLabel
    {
        Text = text, Bounds = bounds, ForeColor = color, Font = font, Align = align, Wrap = wrap
    };

    sealed class CaptionLabel : Label
    {
        [System.ComponentModel.DesignerSerializationVisibility(System.ComponentModel.DesignerSerializationVisibility.Hidden)]
        internal StringAlignment Align { get; init; }
        [System.ComponentModel.DesignerSerializationVisibility(System.ComponentModel.DesignerSerializationVisibility.Hidden)]
        internal bool Wrap { get; init; }
        [System.ComponentModel.DesignerSerializationVisibility(System.ComponentModel.DesignerSerializationVisibility.Hidden)]
        internal bool MarkAccent { get; init; }
        public CaptionLabel()
        {
            AutoSize = false; UseMnemonic = false; BackColor = Color.Transparent;
            SetStyle(ControlStyles.OptimizedDoubleBuffer, true);
            AccessibleRole = AccessibleRole.StaticText;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            if (!Wrap)
            {
                if (MarkAccent)
                {
                    // One typographic baseline, two ink colors. Mixing GDI+ default
                    // padding and typographic measurement put the old block under N.
                    using var style = new StringFormat(StringFormat.GenericTypographic)
                    {
                        LineAlignment = StringAlignment.Center
                    };
                    using var ink = new SolidBrush(ForeColor);
                    using var mark = new SolidBrush(Theme.Accent);
                    e.Graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
                    var origin = new PointF(LogicalToDeviceUnits(5), Height / 2f);
                    e.Graphics.DrawString(Text, Font, ink, origin, style);
                    origin.X += e.Graphics.MeasureString(Text, Font, PointF.Empty, style).Width;
                    e.Graphics.DrawString("_", Font, mark, origin, style);
                    return;
                }
                Theme.DrawText(e.Graphics, Text, Font, ForeColor,
                    Rectangle.FromLTRB(Padding.Left, Padding.Top, Width - Padding.Right, Height - Padding.Bottom), Align);
                return;
            }
            using var brush = new SolidBrush(ForeColor);
            using var format = new StringFormat { Alignment = Align, LineAlignment = StringAlignment.Center,
                Trimming = StringTrimming.EllipsisCharacter };
            var box = Rectangle.Inflate(ClientRectangle, -LogicalToDeviceUnits(3), -LogicalToDeviceUnits(2));
            e.Graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
            if (box.Width > 0 && box.Height > 0) e.Graphics.DrawString(Text, Font, brush, box, format);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing) Font.Dispose();
            base.Dispose(disposing);
        }
    }

    sealed class ConnectionLabel : Label
    {
        bool online;
        public ConnectionLabel()
        {
            AutoSize = false;
            UseMnemonic = false;
            BackColor = Color.Transparent;
            AccessibleRole = AccessibleRole.StaticText;
        }

        internal void ShowConnection(string text, bool isOnline)
        {
            Text = text;
            online = isOnline;
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            int size = LogicalToDeviceUnits(7), space = LogicalToDeviceUnits(8);
            using var layout = new StringFormat(StringFormat.GenericDefault)
            { LineAlignment = StringAlignment.Center, FormatFlags = StringFormatFlags.NoWrap, Trimming = StringTrimming.None };
            int textWidth = (int)Math.Ceiling(e.Graphics.MeasureString(Text, Font, int.MaxValue, layout).Width)
                + LogicalToDeviceUnits(5);
            int textX = Math.Max(size + space, Width - textWidth - LogicalToDeviceUnits(3));
            var ink = online ? Theme.Mint : Theme.Muted;
            using var color = new SolidBrush(ink);
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            e.Graphics.FillEllipse(color, textX - size - space, (Height - size) / 2, size, size);
            e.Graphics.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
            e.Graphics.DrawString(Text, Font, color, new Rectangle(textX, 0, Width - textX, Height), layout);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing) Font.Dispose();
            base.Dispose(disposing);
        }
    }

    protected override CreateParams CreateParams
    {
        get
        {
            var cp = base.CreateParams;
            cp.ClassStyle |= 0x20000; // CS_DROPSHADOW
            return cp;
        }
    }

    public void Open(bool settings = false, Point? at = null)
    {
        if (FocusOwnedUpdate()) return;
        Do(Expire);
        if (active == null)
        {
            if (!Visible) Status("");
            bool resumeDraft = !Visible && this.settings &&
                (code.TextLength != 0 || server.Text != (pairing?.Server ?? pending?.Device.Server ?? ""));
            ShowPage(settings || resumeDraft ? Page.Settings : Page.Feed);
        }
        var work = WorkAreaFor(at ?? Cursor.Position);
        var point = at ?? new Point(work.Right - 1, work.Bottom);
        AutoScrollPosition = Point.Empty;
        AnchorPopup(point, work);
        if (!Visible) Show();
        // Re-anchor after the first native handle picks up this monitor's DPI.
        AnchorPopup(point, work);
        Activate();
        FocusDefault();
        _ = CheckForRelease(manual: false);
    }


    void SetCardGeometry()
    {
        using var path = new GraphicsPath();
        int w = ClientSize.Width, h = ClientSize.Height;
        if (w < 4 || h < 4) return;
        path.AddRoundedRectangle(new Rectangle(0, 0, w, h), new Size(LogicalToDeviceUnits(17), LogicalToDeviceUnits(17)));
        var old = Region;
        Region = new Region(path);
        old?.Dispose();
    }

    protected override bool ProcessCmdKey(ref Message msg, Keys key)
    {
        if (key == (Keys.Control | Keys.Q))
        {
            QuitRequested?.Invoke();
            return true;
        }
        if (key == Keys.Escape)
        {
            if (linkPicker.Visible) linkPicker.Close();
            else if (rowMenu.Visible) rowMenu.Close();
            else if (active != null) CancelNetwork();
            else if (archive) ShowPage(Page.Settings);
            else if (settings) ShowPage(Page.Feed);
            else Hide();
            return true;
        }
        if (active != null) return base.ProcessCmdKey(ref msg, key);
        switch (key)
        {
            case Keys.Control | Keys.Oemcomma:
                ShowPage(settings ? Page.Feed : Page.Settings);
                return true;
            case Keys.Control | Keys.V when page == Page.Feed:
                if (Paired && !Paused) Do(PasteClipboard);
                return true;
            case Keys.Enter when settings && (server.Focused || code.Focused):
                if (server.Focused && !Paired) code.Focus();
                else Do(Connect);
                return true;
            case Keys.Enter when !settings && list.Focused:
            case Keys.Control | Keys.C when !settings && list.Focused:
                Do(() => CopySelected());
                return true;
            case Keys.Control | Keys.Enter when !settings && list.Focused:
                Do(OpenSelectedLink);
                return true;
            case Keys.Delete when !settings && list.Focused:
                Do(RemoveSelected);
                return true;
            case Keys.Apps when !settings && list.Focused:
            case Keys.Shift | Keys.F10 when !settings && list.Focused:
                if (list.SelectedIndex >= 0)
                    rowMenu.Show(list, new Point(LogicalToDeviceUnits(22), list.GetItemRectangle(list.SelectedIndex).Bottom));
                return true;
            case Keys.Control | Keys.F when archive:
                archiveSearch.Focus();
                archiveSearch.SelectAll();
                return true;
        }
        return base.ProcessCmdKey(ref msg, key);
    }

    void FocusDefault()
    {
        if (!Visible) return;
        if (active != null) gear.Focus();
        else if (settings) server.Focus();
        else if (list.Items.Count != 0) list.Focus();
        else if (archive) archiveSearch.Focus();
        else if (paste.Enabled) paste.Focus();
        else gear.Focus();
    }

    void ShowPage(Page next)
    {
        if (page != next)
        {
            ResetBox(code);
            ResetBox(archiveSearch);
            page = next;
            if (settings)
            {
                server.Text = pairing?.Server ?? pending?.Device.Server ?? "";
                if (server.IsHandleCreated) server.ClearUndo();
                config.AutoScrollPosition = Point.Empty;
            }
            Status("");
        }
        if (settings) RenderStartup(startup.Inspect());
        archiveSearch.Visible = archive;
        home.Visible = !settings;
        config.Visible = settings;
        ReanchorPage();
        Redraw();
        StartOrStopFeed(eager: page == Page.Feed);
        FocusDefault();
    }

    void PairingEdited()
    {
        var current = Paired && code.TextLength == 0 && server.Text == pairing!.Server;
        connect.Text = current ? "Проверить подключение" : "Подключить устройство";
        code.PlaceholderText = current ? "Новый код для перепривязки" : "ct2.…";
    }

    void RedrawState()
    {
        bool waiting = feedState == FeedState.Waiting;
        badge.Visible = page == Page.Feed;
        badge.ShowConnection(Paused ? "Обмен выключен" : !Paired ? "Не подключено"
            : feedState == FeedState.Stale ? "Нет связи" : waiting ? "Подключаюсь…" : "В сети",
            Paired && !Paused && feedState == FeedState.Current);
        paste.Text = Paired ? "Вставить из буфера     ↳" : "Подключить устройство";
        paste.AccessibleName = Paired ? "Вставить из буфера в общую ленту" : "Подключить устройство";
        paste.Enabled = !Paused && active == null;
        helper.Text = archive ? "Новые записи сюда не добавляются автоматически."
            : Paused ? PausedHint : !Paired ? "Один код подключает этот ПК к вашей группе."
            : feedState == FeedState.Stale && feed.Length != 0 ? "Нет связи. Показаны последние записи." : PasteHelp;
        privacy.Text = archive ? "ТОЛЬКО НА ЭТОМ ПК · DPAPI" : "ЗАШИФРОВАНО · ТОЛЬКО ВАША ГРУППА";
        gear.Text = active != null ? "Отменить" : page == Page.Feed ? "Настройки" : "Назад";
        server.ReadOnly = code.ReadOnly = active != null;
        openArchive.Enabled = active == null;
        connect.Enabled = active == null;
        forget.Enabled = active == null && (Paired || pending != null);
        pauseSwitch.Enabled = active == null;
        paste.Visible = !archive;
        helper.Visible = !archive;
        clear.Visible = archive;
        section.Visible = !archive;
        archiveSearch.Visible = archive;
        RefreshEmpty();
    }

    void Redraw()
    {
        section.Text = archive ? "ЛОКАЛЬНЫЙ АРХИВ" : "ЛЕНТА ГРУППЫ";
        pauseSwitch.Text = Paused ? "Включить обмен" : "Приостановить обмен";
        deviceInfo.Text = Paired ? $"ID устройства: {pairing!.DeviceId} · отзыв на сервере"
            : pending != null ? "Подключение не завершилось. Повторите с тем же кодом."
            : "Нужны адрес и отдельный код для этого ПК.";
        openArchive.Text = $"Локальный архив · {local.Items.Count}";
        clear.Enabled = local.Items.Count != 0;
        PairingEdited();
        RedrawState();
        RefreshList();
    }

    void RefreshList()
    {
        var query = archiveSearch.Text.Trim();
        var items = archive ? local.Items : feed;
        list.AccessibleName = archive ? "Локальный архив" : "Лента группы";
        list.ShowItems(items.Where(x => !archive || x.Clip.Matches(query)));
        RefreshEmpty();
    }

    void RefreshEmpty()
    {
        empty.Top = list.Top;
        list.Visible = !settings && list.Items.Count != 0;
        empty.Visible = !settings && list.Items.Count == 0;
        empty.Text = archive ? archiveSearch.TextLength == 0 ? "Сохранённых локальных копий пока нет." : "Ничего не найдено."
            : Paused ? PausedHint
            : !Paired ? "Подключите этот ПК, чтобы видеть общие записи."
            : feedState == FeedState.Waiting ? "Открываю ленту группы…"
            : feedState == FeedState.Stale ? "Сервер пока недоступен. Повторю автоматически."
            : "Пока пусто.\nВставьте текст или картинку для первой записи.";
    }
}
