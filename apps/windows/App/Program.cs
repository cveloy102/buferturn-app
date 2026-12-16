namespace BuferTurn;

internal static class Program
{
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern nint SetThreadDpiAwarenessContext(nint value);

    [STAThread]
    static int Main(string[] args)
    {
#if BUFERTURN_ISOLATED_QA
        if (args is ["--smoke-station", var reportPath]) return Popup.TestOsClipboardOffline(reportPath);
        if (args is ["--qa-native-update-geometry", var proof]) return Popup.NativeUpdateProof(proof, standardDpi: false);
        if (args is ["--qa-native-update-geometry-96", var proof96]) return Popup.NativeUpdateProof(proof96, standardDpi: true);
#endif
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
        if (args is ["--smoke-capture-96", var standardDpi])
        {
            Application.SetHighDpiMode(HighDpiMode.DpiUnaware);
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            // Only this test process and this thread: never change the user display scaling.
            nint oldDpi = SetThreadDpiAwarenessContext(new nint(-1));
            if (oldDpi == 0) return 97;
            try { return Popup.SmokeTest(standardDpi); }
            finally { _ = SetThreadDpiAwarenessContext(oldDpi); }
        }
        ApplicationConfiguration.Initialize();
        if (args is ["--smoke"]) return Popup.SmokeTest();
        if (args is ["--smoke-capture", var captures]) return Popup.SmokeTest(captures);

#if BUFERTURN_ISOLATED_QA
        // QA does not use the normal profile or change startup; only the explicit owner mode uses the real clipboard.
        if (args is [] or ["--tray"]) return Popup.RunIsolatedPreview(startHidden: args.Length != 0);
        if (args is ["--qa-update-dialog-report", var screenshots]) return UpdateDialog.RunPreview(screenshots);
        if (args is ["--qa-update-digest-dialog-report", var digestCaptures])
            return UpdateDialog.RenderDigestOffer(digestCaptures);
        if (args is ["--qa-scroll-report", var report]) return Popup.RunScrollReport(report);
        if (args is ["--qa-live-test", var workdir]) return Popup.RunLiveQa(workdir);
        if (args is ["--qa-live-resume", var previous]) return Popup.RunLiveQa(previous, resume: true);
        if (args is ["--qa-linked-synthetic"]) return Popup.RunOwnerQa(hidden: false, linked: true);
        if (args is ["--qa-manual"] or ["--qa-manual", "--tray"]) return Popup.RunOwnerQa(args.Length == 2);
        return 2;
#else
        if (args is not ([] or ["--tray"])) return 2;
        try
        {
            // A second launch shows the popup, even when Explorer hides the tray icon in overflow.
            using var wake = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\BuferTURN.Show", out bool first);
            if (!first)
            {
                if (args is not ["--tray"]) wake.Set();
                return 0;
            }
            var folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "BuferTURN");
            using var context = new TrayContext(new Popup(new Vault(folder)), wake, startHidden: args is ["--tray"]);
            Application.Run(context);
            return 0;
        }
        catch (Exception)
        {
            MessageBox.Show("Не удалось открыть BuferTURN. Проверьте права на папку %LOCALAPPDATA%\\BuferTURN. "
                + "Если файл history.dpapi повреждён, сохраните его отдельно перед переименованием.",
                "BuferTURN", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
#endif
    }
}

internal sealed class TrayContext : ApplicationContext
{
    readonly Popup popup;
    readonly NotifyIcon tray;
    readonly ContextMenuStrip menu;
    readonly Icon icon, copiedIcon;
    readonly RegisteredWaitHandle wakeListener;
    readonly System.Windows.Forms.Timer feedback = new() { Interval = 1800 };
    readonly string name;
    bool closed;

    public TrayContext(Popup popup, EventWaitHandle wake, bool startHidden, string name = "BuferTURN")
    {
        this.name = name;
        this.popup = popup;
        icon = Theme.TrayIcon();
        copiedIcon = Theme.TrayIcon(copied: true);
        menu = new ContextMenuStrip();
        Point menuPoint = default;
        menu.Opening += (_, _) => menuPoint = Cursor.Position;
        menu.Items.Add("Открыть ленту", null, (_, _) => popup.Open(at: menuPoint));
        menu.Items.Add("Настройки", null, (_, _) => popup.Open(settings: true, at: menuPoint));
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("Выйти", null, (_, _) => ExitThread());
        tray = new NotifyIcon { Text = name, Icon = icon, ContextMenuStrip = menu, Visible = true };
        tray.MouseClick += (_, e) =>
        {
            if (e.Button == MouseButtons.Left) popup.ToggleFromTray(Cursor.Position);
        };
        popup.QuitRequested += ExitThread;
        popup.Copied += () =>
        {
            feedback.Stop();
            feedback.Start();
            UpdateTray();
        };
        feedback.Tick += (_, _) => { feedback.Stop(); UpdateTray(); };

        _ = popup.Handle;
        wakeListener = ThreadPool.RegisterWaitForSingleObject(wake, (_, _) =>
        {
            try { popup.BeginInvoke(() => { if (!closed) popup.Open(); }); }
            catch (InvalidOperationException) { } // Shutting down; no window handle remains.
        }, null, Timeout.Infinite, executeOnlyOnce: false);
        UpdateTray();
        if (!startHidden) popup.Open();
    }

    void UpdateTray()
    {
        if (closed) return;
        tray.Icon = feedback.Enabled ? copiedIcon : icon;
        tray.Text = name + (feedback.Enabled ? " · Скопировано" : "");
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing && !closed)
        {
            closed = true;
            wakeListener.Unregister(null);
            feedback.Dispose();
            popup.Dispose();
            tray.Visible = false;
            tray.Dispose();
            menu.Dispose();
            copiedIcon.Dispose();
            icon.Dispose();
        }
        base.Dispose(disposing);
    }
}
