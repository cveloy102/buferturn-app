#if BUFERTURN_ISOLATED_QA
using System.Runtime.InteropServices;
using System.Text;

namespace BuferTurn;

internal sealed partial class Popup
{
    internal static int NativeUpdateProof(string folder, bool standardDpi)
    {
        // Main can already own a hidden platform window. A fresh STA has no
        // HWNDs, so it can attach before creating any WinForms controls.
        int result = 84;
        var thread = new Thread(() => result = NativeUpdateProofOnThread(folder, standardDpi));
        thread.SetApartmentState(ApartmentState.STA);
        thread.Start();
        thread.Join();
        return result;
    }

    static int NativeUpdateProofOnThread(string folder, bool standardDpi)
    {
        Directory.CreateDirectory(folder);
        var report = new StringBuilder();
        string result = Path.Combine(folder, "native-update.txt");
        // A different Win32 desktop, not a virtual monitor and never switched to.
        // Do not run visible controls if private desktop attachment fails.
        if (!UpdateProofDesktop.Enter())
        {
            File.WriteAllText(result, "Private desktop unavailable; no test windows shown.");
            return 84;
        }

        // WinForms caches system DPI on its first Application call. Set the private
        // test thread's virtual DPI first so DeviceDpi agrees with its native HWND.
        if (standardDpi && !UpdateProofDesktop.Use96ThreadContext()) { File.WriteAllText(result, "96 dpi thread context unavailable."); return 85; }
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
        Application.SetHighDpiMode(standardDpi ? HighDpiMode.DpiUnaware : HighDpiMode.PerMonitorV2);
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        int checks = 0;
        void Verify(bool pass, string fact)
        {
            if (!pass) throw new InvalidOperationException(fact);
            checks++;
        }
        static void RejectOutsideFixture() => throw new InvalidOperationException("The offline fixture attempted external access.");
        try
        {
            var startup = new StartupRegistration(@"C:\Fixture\BuferTURN.exe", () => null, _ => RejectOutsideFixture());
            using var ui = new Popup(new Vault(Path.Combine(folder, "synthetic-empty")), () =>
                throw new InvalidOperationException("Unexpected OS clipboard access"), _ => RejectOutsideFixture(),
                _ => throw new InvalidOperationException("Unexpected network access"), startup, nativeQaFullUpdateLayout: true);
            ui.keepOpenDuringLiveQa = true;
            var normal = new Rectangle(24, 20, 1500, 950);
            var anchor = new Point(normal.Right - 4, normal.Bottom);
            ui.qaLayoutWorkArea = normal;
            ui.Open(at: anchor);
            Application.DoEvents();
            int dpi = UpdateProofDesktop.Dpi(ui.Handle);
            Verify(dpi == ui.DeviceDpi && (!standardDpi || dpi == 96), $"Expected actual HWND DPI (native {dpi}, WinForms {ui.DeviceDpi})");
            report.AppendLine($"Private native desktop; HWND DPI={dpi}, effective {100.0*dpi/96:0}%.");
            int feedHeight = ui.Height;
            Verify(feedHeight == ui.LogicalToDeviceUnits(PanelHeight), "Feed stays compact");

            ui.ShowPage(Page.Settings);
            Application.DoEvents();
            int want = ui.LogicalToDeviceUnits(423);
            Verify(ui.config.Height >= want && !ui.config.VerticalScroll.Visible && ui.note.Top >= ui.config.Bottom,
                "Normal work area fits all update settings with no vertical micro-scroll");
            int fixedSettings = ui.Height;
            Verify(fixedSettings > feedHeight, "Only Settings grows as necessary");
            string fixedWindow = UpdateProofDesktop.WindowSize(ui.Handle);

            // Exercise the former shipping geometry against the same real HWND
            // and the same controls: y=373+44 and a 423 logical px scroll extent.
            ui.Height = feedHeight;
            ui.sheet.Height = feedHeight;
            ui.config.Height = ui.LogicalToDeviceUnits(378);
            ui.config.PerformLayout();
            Application.DoEvents();
            Verify(ui.config.VerticalScroll.Visible && ui.config.Height < want, "Native recreation of the old Settings scrollbar");
            int lost = want - ui.config.Height;
            ui.ReanchorPage();
            Application.DoEvents();
            Verify(ui.Height == fixedSettings && !ui.config.VerticalScroll.Visible, "Fixed Settings reopens without that scroll");
            report.AppendLine($"Native Settings: {lost} excess old pixels, now no scroll; fixed HWND {fixedWindow}.");

            var secondary = new Rectangle(-1540, -50, 1440, 900);
            ui.qaLayoutWorkArea = secondary;
            ui.Open(settings: true, at: new Point(secondary.Right - 4, secondary.Bottom));
            Application.DoEvents();
            Verify(secondary.Contains(ui.Bounds) && !ui.config.VerticalScroll.Visible, "Negative-coordinate secondary work area");
            var narrow = new Rectangle(30, 16, 750, 410);
            ui.qaLayoutWorkArea = narrow;
            ui.Open(settings: true, at: new Point(narrow.Right - 4, narrow.Bottom));
            Application.DoEvents();
            Verify(narrow.Contains(ui.Bounds) && ui.config.VerticalScroll.Visible, "Truly short native work area keeps scrolling");
            ui.config.ScrollControlIntoView(ui.updateCheck!);
            Application.DoEvents();
            Verify(ui.config.AutoScrollPosition.Y < 0 && ui.updateCheck!.Bottom <= ui.config.ClientSize.Height,
                "Bottom action is reachable by scrolling on the short work area");
            ui.qaLayoutWorkArea = normal;
            ui.Open(settings: false, at: anchor);
            Application.DoEvents();
            Verify(ui.Height == feedHeight, "Settings back restores compact Feed height");
            ui.Open(settings: true, at: anchor);
            Application.DoEvents();
            Verify(ui.config.AutoScrollPosition.Y == 0 && !ui.config.VerticalScroll.Visible,
                "Returning from a short viewport does not leave Settings scrolled");
            report.AppendLine("Negative-coordinate and short uses native resize; compact Feed and accessible last setting verified.");

            // Confirm the off-mode/default layout also fits without a dead scroll bar.
            using (var off = new Popup(new Vault(Path.Combine(folder, "synthetic-off")), () =>
                throw new InvalidOperationException(), _ => RejectOutsideFixture(), _ =>
                throw new InvalidOperationException(), startup))
            {
                off.keepOpenDuringLiveQa = true;
                off.qaLayoutWorkArea = normal;
                off.Open(settings: true, at: anchor);
                Application.DoEvents();
                Verify(off.config.Height >= off.LogicalToDeviceUnits(416) && !off.config.VerticalScroll.Visible,
                    "Default off-mode Settings without a scroll bar in a normal work area");
                off.Hide();
            }

            // Recreate the released configuration, then probe the repaired one
            // with actual HWND owner/disabled/z-band values, not screenshots alone.
            ui.Open(settings: true, at: anchor);
            using (var before = new UpdateDialog("1.0.0-rc.2", "1.0.0-rc.3", githubDigest: true))
            {
                bool ownerWasTopmost = false, oldSawDialogBehind = false;
                before.Shown += (_, _) => before.BeginInvoke((Action)(() =>
                {
                    ownerWasTopmost = UpdateProofDesktop.Topmost(ui.Handle);
                    ui.Open(settings: true, at: anchor); // the old tray reopen could call Activate on the owner
                    oldSawDialogBehind = !UpdateProofDesktop.Above(before.Handle, ui.Handle);
                    before.Close();
                }));
                _ = ui.WithOverlay(() => before.ShowDialog(ui));
                Verify(ui.TopMost, "Released raw dialog path left the native Popup configured topmost");
                report.AppendLine($"Old owner configured topmost; native topmost was {ownerWasTopmost}; activation replay put old dialog behind={oldSawDialogBehind}.");
            }

            Exception? failure = null;
            bool cancelled = false, confirmed = false;
            using (var dialog = new UpdateDialog("1.0.0-rc.2", "1.0.0-rc.3", githubDigest: true))
            {
                var primary = (Button)dialog.AcceptButton!;
                var cancel = (Button)dialog.CancelButton!;
                var progress = dialog.Controls.OfType<ProgressBar>().Single();
                async Task WaitFor(Func<bool> state)
                {
                    for (int i = 0; i < 120 && !state(); i++) await Task.Delay(15);
                    Verify(state(), "Timed-out modal state");
                }

                dialog.Shown += (_, _) => dialog.BeginInvoke((Action)(async () =>
                {
                    try
                    {
                        Verify(UpdateProofDesktop.Owner(dialog.Handle) == ui.Handle && !UpdateProofDesktop.Enabled(ui.Handle),
                            "Native modal owns and disables only its popup");
                        Verify(!UpdateProofDesktop.Topmost(ui.Handle) && !UpdateProofDesktop.Topmost(dialog.Handle) &&
                            UpdateProofDesktop.Above(dialog.Handle, ui.Handle), "Update dialog above owner in normal z-band");

                        ui.ToggleFromTray(anchor);
                        ui.Open(settings: false, at: anchor);
                        Verify(ui.Visible && ui.page == Page.Settings && ui.activeUpdateDialog == dialog &&
                            UpdateProofDesktop.Above(dialog.Handle, ui.Handle),
                            "Tray reopen cannot raise, hide or navigate the owner through its modal");

                        using (var other = new Form { Text = "Unrelated synthetic window", ShowInTaskbar = false })
                        {
                            other.Show();
                            UpdateProofDesktop.RaiseNormal(other.Handle);
                            Verify(!UpdateProofDesktop.Topmost(other.Handle) && UpdateProofDesktop.Above(other.Handle, dialog.Handle),
                                "Unrelated normal window can be on top of update modal");
                            ui.CheckDeactivate();
                            await Task.Delay(30);
                            Verify(ui.Visible && dialog.Visible && ui.activeUpdateDialog == dialog,
                                "Deactivation does not hide the owned modal or its popup");
                            other.Close();
                        }

                        dialog.OnDownload = async (p, cancellation) =>
                        {
                            p.Report(54);
                            try { await Task.Delay(15_000, cancellation); }
                            catch (OperationCanceledException) { cancelled = true; throw; }
                        };
                        primary.PerformClick();
                        await WaitFor(() => progress.Value == 54 && !primary.Enabled);
                        Verify(dialog.Controls.OfType<Label>().Any(l => l.Text.Contains("SHA-256", StringComparison.Ordinal)) &&
                            !dialog.Controls.OfType<Label>().Any(l => l.Text.Contains("подпись", StringComparison.OrdinalIgnoreCase)),
                            "GitHub digest progress describes SHA-256, not a signature");
                        cancel.PerformClick();
                        await WaitFor(() => cancelled && primary.Enabled);
                        Verify(dialog.Visible && !dialog.HandedOff && UpdateProofDesktop.Above(dialog.Handle, ui.Handle),
                            "Cancel during download stays on the visible owned dialog");
                        dialog.OnDownload = (_, _) => throw new IOException("Fixture error only.");
                        primary.PerformClick();
                        await WaitFor(() => primary.Text == "Повторить" && primary.Enabled);
                        Verify(dialog.Visible && !dialog.HandedOff && !UpdateProofDesktop.Enabled(ui.Handle),
                            "Retry stays available with correctly disabled owner");
                        dialog.OnDownload = (_, _) => { confirmed = true; return Task.CompletedTask; };
                        primary.PerformClick();
                    }
                    catch (Exception x)
                    {
                        failure = x;
                        dialog.Close();
                    }
                }));
                _ = ui.ShowOwnedUpdateDialog(dialog);
                if (failure != null) throw failure;
                Verify(confirmed && dialog.HandedOff && cancelled, "Only fake retry handoff was called (no installer/network)");
            }
            Verify(ui.activeUpdateDialog == null && ui.overlays == 0 && UpdateProofDesktop.Enabled(ui.Handle) &&
                ui.TopMost, "Modal closes with enabled owner and its original tray z-band policy");
            report.AppendLine("Dialog owner/normal band, repeated activation, outside window, cancel, retry and close verified; zero focus/input on the real desktop.");
            report.AppendLine($"{checks} native assertions passed.");
            File.WriteAllText(result, report.ToString());
            return 0;
        }
        catch (Exception failure)
        {
            report.AppendLine("FAIL: " + failure.Message);
            File.WriteAllText(result, report.ToString());
            return 83;
        }
    }
}

internal static class UpdateProofDesktop
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern nint CreateDesktop(string name, string? device, nint mode, uint flags, uint access, nint security);
    [DllImport("user32.dll", SetLastError = true)] static extern bool SetThreadDesktop(nint desktop);
    [DllImport("user32.dll")] static extern nint GetThreadDesktop(uint id);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool GetUserObjectInformation(nint handle, int index, StringBuilder data, int bytes, out int required);
    [DllImport("user32.dll")] static extern int GetDpiForWindow(nint window);
    [DllImport("user32.dll")] static extern nint SetThreadDpiAwarenessContext(nint context);
    [DllImport("user32.dll")] static extern nint GetWindow(nint window, uint command);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")] static extern nint GetStyle(nint window, int index);
    [DllImport("user32.dll")] static extern bool IsWindowEnabled(nint window);
    [DllImport("user32.dll")] static extern bool SetWindowPos(nint window, nint peer, int x, int y, int w, int h, uint flags);
    [DllImport("user32.dll")] static extern bool GetWindowRect(nint window, out NativeRect rect);
    [StructLayout(LayoutKind.Sequential)] struct NativeRect { public int Left, Top, Right, Bottom; }

    internal static bool Enter()
    {
        string tag = "BuferTURNUpdateQA-" + Guid.NewGuid().ToString("N");
        nint previous = GetThreadDesktop(GetCurrentThreadId());
        // RW objects, create forms/menus and enumeration. No SwitchDesktop access.
        nint desk = CreateDesktop(tag, null, 0, 0, 0xC7, 0);
        if (desk == 0 || !SetThreadDesktop(desk) || GetThreadDesktop(GetCurrentThreadId()) == previous) return false;
        var name = new StringBuilder(200);
        return GetUserObjectInformation(desk, 2, name, name.Capacity * sizeof(char), out _) && name.ToString() == tag;
    }

    internal static bool Use96ThreadContext() => SetThreadDpiAwarenessContext(new nint(-1)) != 0;
    internal static int Dpi(nint window) => GetDpiForWindow(window);
    internal static nint Owner(nint window) => GetWindow(window, 4);
    internal static bool Topmost(nint window) => (GetStyle(window, -20) & (nint)8) != 0;
    internal static bool Enabled(nint window) => IsWindowEnabled(window);
    internal static bool Above(nint higher, nint lower)
    {
        nint here = lower;
        for (int i = 0; i < 100 && here != 0; i++, here = GetWindow(here, 3))
            if (here == higher) return true;
        return false;
    }
    internal static void RaiseNormal(nint window) => SetWindowPos(window, 0, 0, 0, 0, 0, 0x13);
    internal static string WindowSize(nint window) => GetWindowRect(window, out var rect)
        ? $"{rect.Right - rect.Left}x{rect.Bottom - rect.Top}" : "unavailable";
}
#endif
