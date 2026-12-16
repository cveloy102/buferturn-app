using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace BuferTurn;

internal sealed partial class Popup
{
    // Tests have their own vault, typed IDataObject, restricted mock transport, and no clipboard or registry access.
    internal static int SmokeTest(string? captureDirectory = null)
    {
        var folder = Path.Combine(Path.GetTempPath(), "BuferTURN-smoke-" + Guid.NewGuid().ToString("N"));
        int stage = 1, count = 0;
        var report = new List<string>();
        try
        {
            if (captureDirectory != null)
            {
                captureDirectory = Path.GetFullPath(captureDirectory);
                if (Directory.Exists(captureDirectory) && Directory.EnumerateFileSystemEntries(captureDirectory).Any())
                    return 20;
                Directory.CreateDirectory(captureDirectory);
            }
            void Record(string line)
            {
                report.Add(line);
                if (captureDirectory != null) File.WriteAllLines(Path.Combine(captureDirectory, "smoke-log.txt"), report);
            }
            var vault = new Vault(folder);
            var pair = ActivationFixture().Device;
            var text = Clip.FromText("Тестовая запись · Windows QA");
            TestVault(folder, vault, pair, text);
            stage = 2;
            var tiny = TestClipboard(pair, text);
            var png = FixturePng();
            using var icon = Theme.TrayIcon();
            using var goodIcon = Theme.TrayIcon(copied: true);
            Check(icon.Width >= 16 && icon.Size == goodIcon.Size);
            if (captureDirectory != null)
            {
                using var actual = icon.ToBitmap();
                actual.Save(Path.Combine(captureDirectory, "tray-copies.png"), ImageFormat.Png);
                using var feedback = goodIcon.ToBitmap();
                feedback.Save(Path.Combine(captureDirectory, "tray-copies-feedback.png"), ImageFormat.Png);
                if (Environment.ProcessPath is { } path && Path.GetFileName(path) == "BuferTURN.exe")
                {
                    using var packaged = Icon.ExtractAssociatedIcon(path);
                    Check(packaged != null);
                    using var appIcon = packaged!.ToBitmap();
                    appIcon.Save(Path.Combine(captureDirectory, "executable-copies.png"), ImageFormat.Png);
                }
            }
            Check(Theme.EmbeddedFonts);
            long now = 10000;
            var state = new SimRelayState();
            var startup = new StartupRegistration(@"C:\Fixture\BuferTURN.exe", () => null, _ =>
                throw new InvalidOperationException("The test never writes startup state."));
            // Exercise the same per-user Run policy without reading/writing a real startup entry.
            const string samplePath = @"C:\Program Files\BuferTURN\BuferTURN.exe";
            object? runValue = null;
            var run = new StartupRegistration(samplePath, () => runValue, v => runValue = v);
            Check(run.Inspect() == StartupRegistration.State.Off && run.Toggle() == StartupRegistration.State.On);
            Check((string?)runValue == $"\"{samplePath}\" --tray" && run.Toggle() == StartupRegistration.State.Off && runValue == null);
            runValue = "different-copy";
            Check(run.Toggle() == StartupRegistration.State.Other && (string?)runValue == "different-copy");
            Check(new StartupRegistration(samplePath, () => throw new UnauthorizedAccessException(), _ =>
                throw new InvalidOperationException()).Toggle() == StartupRegistration.State.Unavailable);
            vault.Save(null, new History());
            var fixture = new DataObject();
            fixture.SetText(text.ReadText(), TextDataFormat.UnicodeText);
            int reads = 0, writes = 0;
            var opened = new List<WebLink>();
            bool rejectOpening = false;
            bool focusAuthorized = true;
            Clip? copied = null;
            var exported = Path.Combine(folder, "saved-output.png");
            using var ui = new Popup(vault, () => { ++reads; return NativeClipboard.ReadFrom(fixture); },
                clip =>
                {
                    ++writes;
                    NativeClipboard.Provide(clip, obj =>
                    {
                        if (clip.Kind == ClipType.Text)
                            Check(obj.TryGetData<string>(DataFormats.UnicodeText, false, out var value) && value == clip.ReadText());
                        else
                            Check(obj.TryGetData<MemoryStream>("PNG", false, out var bytes) && bytes.ToArray().SequenceEqual(clip.Bytes));
                    });
                    copied = clip;
                },
                pc => new Relay(pc, new SimRelayHandler(state)), startup, new FeedSchedule(() => now),
                choosePng: _ => exported, clipboardFocus: () => focusAuthorized,
                openWebLink: link =>
                {
                    if (rejectOpening) throw new InvalidOperationException("Synthetic browser failure.");
                    opened.Add(link);
                });

            using var app = new ApplicationContext();
            int result = 0;
            _ = ui.Handle;
            ui.BeginInvoke((Action)(async () =>
            {
                try { await Run(); }
                catch (Exception e)
                {
                    result = stage;
                    Record($"FAIL stage {stage}: {e.GetType().Name}");
                }
                finally { app.ExitThread(); }
            }));
            Application.Run(app);
            return result;

            void Check(bool success, [System.Runtime.CompilerServices.CallerLineNumber] int line = 0)
            {
                if (!success) Record($"Assertion at {line} failed.");
                Verify(success);
                ++count;
            }

            void FocusList()
            {
                // A hidden test desktop lacks foreground activation; selection must still be real.
                ui.ActiveControl = ui.list;
                ui.list.Select();
                Check(ui.list.Focused);
            }

            void SaveFrame(string file, Control form)
            {
                if (captureDirectory == null) return;
                using var canvas = new Bitmap(form.Width, form.Height);
                form.DrawToBitmap(canvas, new Rectangle(0, 0, form.Width, form.Height));
                canvas.Save(Path.Combine(captureDirectory, file), ImageFormat.Png);
            }

            async Task Wait(Func<bool> done)
            {
                long end = Environment.TickCount64 + 7500;
                while (!done() && Environment.TickCount64 < end) await Task.Delay(20);
                Check(done());
            }

            async Task Advance(long time, Func<bool> done)
            {
                now += time;
                await Wait(done); // Let the actual WinForms timer deliver the event.
            }

            bool Press(Keys key)
            {
                Message m = default;
                return ui.ProcessCmdKey(ref m, key);
            }

            async Task Run()
            {
                Record($"Monitor DPI: {ui.DeviceDpi}, panel is natively rendered on Windows.");
                stage = 3;
                ui.Open();
                await Task.Yield();
                Check(ui.Visible && !ui.Paired && !ui.ShowInTaskbar);
                Check(Screen.FromControl(ui).WorkingArea.Contains(ui.Bounds));
                Check(ui.page == Page.Feed && ui.list.Items.Count == 0 && !ui.feedTimer.Enabled);
                Check(!ui.IsUnwantedControlVisible());
                Check(ui.badge.Parent == ui.home && !ui.section.Bounds.IntersectsWith(ui.badge.Bounds));
                Check(ui.gear.Bottom <= ui.home.Top && ui.badge.Top >= ui.paste.Bottom);
                Check(ui.kicker.Right + ui.LogicalToDeviceUnits(8) <= ui.gear.Left);
                Check(ui.title.Right + ui.LogicalToDeviceUnits(8) <= ui.gear.Left);
                Check(ui.list.Bottom <= ui.home.Height && ui.note.Top >= ui.home.Bottom);
                Check(!ui.Font.Equals(SystemFonts.CaptionFont) && reads == 0 && writes == 0 && state.Requests == 0);
                Check(ui.empty.Visible && !ui.list.Visible);
                SaveFrame("01-not-connected.png", ui);
                Check(Press(Keys.Control | Keys.V) && reads == 0);
                ui.paste.PerformClick();
                Check(ui.settings && ui.code.UseSystemPasswordChar && state.Requests == 0);
                // Fetching the two parts in either order must survive a tray round-trip.
                ui.code.Text = FixtureInvitation;
                ui.Hide();
                ui.ToggleFromTray(new Point(800, 600));
                Check(ui.settings && ui.code.Text == FixtureInvitation && ui.code.UseSystemPasswordChar);
                Check(!File.Exists(Path.Combine(folder, "history.dpapi")));
                Check(Press(Keys.Escape) && !ui.settings && ui.code.TextLength == 0 && !ui.code.CanUndo);
                ui.Open(settings: true);
                ui.server.Text = pair.Server;
                ui.Hide();
                ui.ToggleFromTray(new Point(800, 600));
                Check(ui.settings && ui.server.Text == pair.Server && ui.code.TextLength == 0);
                ui.code.Text = FixtureInvitation;
                ui.Hide();
                ui.Open(settings: true);
                Check(ui.settings && ui.server.Text == pair.Server && ui.code.Text == FixtureInvitation);
                ui.gear.PerformClick();
                Check(!ui.settings && ui.code.TextLength == 0 && !ui.code.CanUndo);
                ui.Open(settings: true);
                ui.server.Text = "http://example.invalid/";
                ui.code.Text = FixtureInvitation;
                ui.connect.PerformClick();
                Check(!ui.Paired && state.Requests == 0);
                ui.server.Text = pair.Server;
                ui.code.Text = pair.Code;
                ui.connect.PerformClick();
                Check(!ui.Paired && state.Requests == 0); // Never import a dt2 token.

                stage = 4;
                state.Denied = true;
                ui.code.Text = FixtureInvitation;
                ui.connect.PerformClick();
                await Wait(() => ui.active == null);
                Check(!ui.Paired && ui.code.TextLength == 0 && !ui.code.CanUndo && vault.Load().Pending == null);
                state.Denied = false;
                state.BlockRequests = true;
                ui.code.Text = FixtureInvitation;
                ui.connect.PerformClick();
                await Wait(() => ui.active != null);
                Check(ui.server.ReadOnly && ui.code.ReadOnly && !ui.openArchive.Enabled);
                Check(Press(Keys.Escape));
                await Wait(() => ui.active == null);
                Check(ui.code.TextLength == 0 && !ui.code.CanUndo && !ui.Paired && !ui.code.ReadOnly && !ui.server.ReadOnly);
                state.BlockRequests = false;
                state.DropActivationReply = true;
                ui.code.Text = FixtureInvitation;
                ui.connect.PerformClick();
                await Wait(() => ui.active == null);
                var retry = vault.Load();
                Check(retry.Pending != null && retry.Pairing == null && ui.code.Text == FixtureInvitation);
                Check(ui.note.Text.Contains("Повторите", StringComparison.Ordinal));
                ui.Hide();
                ui.ToggleFromTray(new Point(800, 600));
                Check(ui.settings && ui.server.Text == pair.Server && ui.code.Text == FixtureInvitation);
                // No raw invitation in the DPAPI snapshot. A fresh process has no input draft.
                var decrypted = ProtectedData.Unprotect(File.ReadAllBytes(Path.Combine(folder, "history.dpapi")), null,
                    DataProtectionScope.CurrentUser);
                try { Check(decrypted.AsSpan().IndexOf(Encoding.ASCII.GetBytes(FixtureInvitation)) < 0); }
                finally { CryptographicOperations.ZeroMemory(decrypted); }
                using (var restarted = new Popup(vault, () => throw new InvalidOperationException(), _ => { },
                    _ => throw new InvalidOperationException(), startup))
                {
                    restarted.ShowPage(Page.Settings);
                    Check(restarted.code.TextLength == 0 && restarted.server.Text == pair.Server);
                }
                state.DropActivationReply = false;
                ui.connect.PerformClick();
                await Wait(() => ui.active == null && ui.refreshing == null && ui.feedState == FeedState.Current);
                Check(ui.Paired && ui.page == Page.Feed && ui.feedTimer.Enabled && ui.feed.Length == 0);
                Check(ui.code.TextLength == 0 && !ui.code.CanUndo);
                Check(vault.Load().Pairing?.Code == retry.Pending?.Device.Code && vault.Load().Pending == null);
                Check(reads == 0 && writes == 0 && state.Uploads == 0);
                Check(ui.empty.Visible && !ui.list.Visible);
                SaveFrame("02-connected-empty.png", ui);

                stage = 5;
                focusAuthorized = false;
                Check(Press(Keys.Control | Keys.V) && reads == 0 && state.Uploads == 0);
                focusAuthorized = true;
                Check(Press(Keys.Control | Keys.V));
                await Wait(() => ui.active == null);
                Check(state.Uploads == 1 && reads == 1 && ui.feed.Single().Clip.SameContent(text));
                Check(vault.Load().Local.Items.Count == 0);
                Check(!state.ContainsClear(text));
                Check(Press(Keys.Control | Keys.V) && state.Uploads == 1 && reads == 2);
                var blocked = new DataObject();
                blocked.SetText("Фиктивный маркер секретного источника", TextDataFormat.UnicodeText);
                blocked.SetData("CanIncludeInClipboardHistory", false, new byte[4]);
                fixture = blocked;
                Check(Press(Keys.Control | Keys.V) && state.Uploads == 1 && reads == 3);
                Check(ui.note.Text.Contains("Источник", StringComparison.Ordinal));
                fixture = new DataObject();
                fixture.SetText(FixtureInvitation, TextDataFormat.UnicodeText);
                Check(Press(Keys.Control | Keys.V) && state.Uploads == 1 && reads == 4);
                Check(ui.note.Text.Contains("Код", StringComparison.Ordinal));

                stage = 6;
                fixture = new DataObject();
                fixture.SetData("PNG", false, new MemoryStream(png.Bytes, writable: false));
                ui.paste.PerformClick();
                await Wait(() => ui.active == null && ui.feed.Length == 2);
                var normalized = ui.feed.Single(x => x.Clip.Kind == ClipType.Png);
                using (var after = NativeClipboard.Decode(normalized.Clip))
                using (var before = NativeClipboard.Decode(png))
                    Check(Enumerable.Range(0, after.Height).All(y => Enumerable.Range(0, after.Width)
                        .All(x => after.GetPixel(x, y).ToArgb() == before.GetPixel(x, y).ToArgb())));
                Check(state.Uploads == 2 && reads == 5 && writes == 0 && !state.ContainsClear(png));
                Check(ui.list.Items.Count == 2 && ui.list.Items.Cast<object>().Any(o => o.ToString()!.Contains(text.ReadText())));
                var peer = Clip.FromText("Тестовая запись · другое устройство");
                var currentPair = ui.pairing!;
                var beforePoll = state.IndexRequests;
                state.PutByPeer(currentPair, peer, DateTimeOffset.UtcNow.AddMilliseconds(10));
                state.PutByPeer(currentPair, text, DateTimeOffset.UtcNow.AddMilliseconds(5));
                await Advance(FeedSchedule.IdleIntervalMs, () => state.IndexRequests > beforePoll && ui.feed.Length == 3);
                Check(ui.feed[0].Clip.SameContent(peer));
                Check(ui.shared.Length == 4 && ui.feed.Count(x => x.Clip.SameContent(text)) == 1);
                Check(reads == 5 && writes == 0 && state.Uploads == 2);

                stage = 7;
                ui.list.SelectedIndex = 0;
                FocusList();
                SaveFrame("03-shared-feed.png", ui);
                if (captureDirectory != null) Check(CaptureNative(ui, Path.Combine(captureDirectory, "native-03-shared-feed.png"), ui.gear));
                Check(Press(Keys.Control | Keys.C) && writes == 1 && copied!.SameContent(peer) && !ui.Visible);
                var afterHide = state.IndexRequests;
                now += 60_000;
                await Task.Delay(950);
                Check(!ui.feedTimer.Enabled && afterHide == state.IndexRequests && writes == 1 && reads == 5);
                state.Offline = true;
                ui.Open();
                await Wait(() => ui.refreshing == null && ui.feedState == FeedState.Stale);
                Check(ui.feed.Length == 3 && ui.badge.Text == "Нет связи");
                SaveFrame("04-stale-feed.png", ui);
                var failedIndex = state.IndexRequests;
                now += 29_000;
                await Task.Delay(950);
                Check(failedIndex == state.IndexRequests); // First retry is after 30 seconds.
                state.Offline = false;
                await Advance(1_000, () => ui.refreshing == null && ui.feedState == FeedState.Current);
                Check(state.IndexRequests > failedIndex && ui.feed.Length == 3);

                stage = 8;
                var pngIndex = Array.FindIndex(ui.feed, f => f.Clip.Kind == ClipType.Png);
                ui.list.SelectedIndex = pngIndex;
                FocusList();
                Check(Press(Keys.Apps) && ui.rowMenu.Visible && ui.menuSave.Visible && ui.menuCopy.Visible);
                SaveFrame("05-context-menu.png", ui.rowMenu);
                ui.rowMenu.Close();
                ui.ArchiveSelected();
                Check(vault.Load().Local.Items.Single().Clip.SameContent(normalized.Clip));
                ui.SaveSelectedPng();
                Check(File.ReadAllBytes(exported).SequenceEqual(normalized.Clip.Bytes) && writes == 1);
                bool previewOk = false;
                using (var dismiss = new System.Windows.Forms.Timer { Interval = 200 })
                {
                    dismiss.Tick += (_, _) =>
                    {
                        if (Application.OpenForms.Cast<Form>().SingleOrDefault(f => f.Owner == ui) is not { } shown) return;
                        var image = shown.Controls.OfType<PictureBox>().SingleOrDefault()?.Image;
                        previewOk = image?.Width == png.Width && image.Height == png.Height;
                        SaveFrame("06-image-preview.png", shown);
                        dismiss.Stop();
                        shown.Close();
                    };
                    dismiss.Start();
                    ClickRow(ui.list, pngIndex, copy: false);
                }
                Check(previewOk && writes == 1);
                ClickRow(ui.list, pngIndex, copy: true);
                Check(writes == 2 && copied!.SameContent(normalized.Clip));
                Check(!ui.Visible && reads == 5);

                stage = 9;
                ui.Open(settings: true);
                SaveFrame("07-settings.png", ui);
                if (captureDirectory != null) Check(CaptureNative(ui, Path.Combine(captureDirectory, "native-07-settings.png"), ui.gear));
                Check(ui.settings && !ui.feedTimer.Enabled && !ui.paste.Visible && !ui.badge.Visible);
                var beforeSettings = state.IndexRequests;
                now += 120_000;
                await Task.Delay(950);
                Check(beforeSettings == state.IndexRequests);
                ui.ShowPage(Page.Archive);
                Check(ui.archive && !ui.feedTimer.Enabled && ui.list.Items.Count == 1);
                Check(vault.Load().Local.Items.Single().Clip.SameContent(normalized.Clip));
                SaveFrame("08-local-archive.png", ui);
                ui.ShowPage(Page.Settings);
                ui.TogglePause();
                Check(ui.Paused && ui.feed.Length == 0 && vault.Load().Paused);
                ui.TogglePause();
                Check(!ui.Paused && !vault.Load().Paused && vault.Load().Local.Items.Count == 1);
                ui.ShowPage(Page.Feed);
                await Wait(() => ui.feedState == FeedState.Current);
                state.BlockRequests = true;
                now += FeedSchedule.IdleIntervalMs;
                await Wait(() => ui.refreshing != null);
                ui.Hide();
                await Wait(() => ui.refreshing == null);
                Check(state.Cancelled > 0 && !ui.feedTimer.Enabled && ui.feedState == FeedState.Current);
                state.BlockRequests = false;
                state.Denied = true;
                now += FeedSchedule.MinimumGapMs;
                ui.Open();
                await Wait(() => !ui.Paired && ui.refreshing == null);
                Check(ui.feed.Length == 0 && vault.Load().Pairing == null);
                Check(reads == 5 && writes == 2 && state.Uploads == 2);
                Check(Screen.FromControl(ui).WorkingArea.Contains(ui.Bounds));
                Check(ui.gear.Bounds.Right <= ui.sheet.Width && ui.list.Bounds.Bottom <= ui.home.Height + 1);
                stage = 10;
                ui.Open();
                ui.list.Visible = true;
                ui.empty.Visible = false;
                ui.Status("");
                var single = Entry.New(Clip.FromText("Ссылка для проверки: https://example.org/guide?q=one&x=two."));
                var multiple = Entry.New(Clip.FromText("Две ссылки: https://example.org/a https://example.net/b"));
                var blockedLink = Entry.New(Clip.FromText("https://user@example.org/file"));
                ui.list.ShowItems([single, multiple, blockedLink]);
                ui.list.SelectedIndex = 0;
                FocusList();
                Check(ui.list.GetItemText(ui.list.Items[0])?.Contains("Ctrl+Enter", StringComparison.Ordinal) == true);
                Check(ui.list.SelectedLinks.Count == 1 && opened.Count == 0);
                var accessibleList = ui.list.AccessibilityObject;
                Check(accessibleList.GetChildCount() == 3 && accessibleList.GetSelected()?.Role == AccessibleRole.ListItem);
                Check(accessibleList.GetSelected()?.Name?.Contains("Ctrl+Enter", StringComparison.Ordinal) == true);
                // The marker is only a visual badge, not another action.
                ClickRow(ui.list, 0, copy: false);
                Check(opened.Count == 0 && writes == 2);
                var ordinary = Entry.New(Clip.FromText("Обычный текст без ссылки"));
                ui.list.ShowItems([single, ordinary, blockedLink, Entry.New(png)]);
                ui.list.SelectedIndex = 0;
                await Wait(() => ui.list.IsThumbnailReady(3));
                SaveFrame("09-link-marker-types.png", ui);
                if (captureDirectory != null)
                    Check(CaptureNative(ui, Path.Combine(captureDirectory, "native-09-link-marker-types.png"), ui.gear));
                foreach (int index in new[] { 1, 2, 3 })
                {
                    ui.list.SelectedIndex = index;
                    Check(ui.list.SelectedLinks.Count == 0);
                }
                ui.list.ShowItems([single, multiple, blockedLink]);
                ui.list.SelectedIndex = 0;
                ClickLink(ui.list, 0);
                Check(opened.Count == 1 && opened[0].Address == "https://example.org/guide?q=one&x=two" && ui.Visible);
                Check(Press(Keys.Control | Keys.Enter) && opened.Count == 2);
                Check(Press(Keys.Apps) && ui.rowMenu.Visible && ui.menuOpenLink.Visible &&
                    ui.menuOpenLink.AccessibleName == "Открыть ссылку");
                ui.menuOpenLink.PerformClick();
                ui.rowMenu.Close();
                Check(opened.Count == 3 && writes == 2 && reads == 5);

                ui.list.SelectedIndex = 1;
                ClickLink(ui.list, 1);
                Check(ui.linkPicker.Visible && ui.linkPicker.Items.Count == 2 && opened.Count == 3);
                SaveFrame("10-link-picker.png", ui.linkPicker);
                Check(Press(Keys.Escape) && !ui.linkPicker.Visible && opened.Count == 3 && ui.Visible);
                Check(Press(Keys.Control | Keys.Enter) && ui.linkPicker.Visible);
                Check(ui.linkPicker.Items[1].AccessibleName == "Открыть ссылку: https://example.net/b");
                ui.linkPicker.Items[1].PerformClick();
                ui.linkPicker.Close();
                Check(opened.Count == 4 && opened[^1].Address == "https://example.net/b");
                Check(Press(Keys.Apps) && ui.menuOpenLink.DropDownItems.Count == 2);
                ui.rowMenu.Close();

                ui.list.SelectedIndex = 2;
                Check(Press(Keys.Control | Keys.Enter) && opened.Count == 4);
                Check(Press(Keys.Shift | Keys.F10) && !ui.menuOpenLink.Visible);
                ui.rowMenu.Close();
                ui.list.SelectedIndex = 0;
                rejectOpening = true;
                ClickLink(ui.list, 0);
                Check(ui.note.Text == "Не удалось открыть ссылку. Проверьте браузер по умолчанию." && opened.Count == 4);
                rejectOpening = false;
                ClickRow(ui.list, 0, copy: true);
                Check(writes == 3 && reads == 5 && copied?.SameContent(single.Clip) == true && !ui.Visible);
                Check(opened.Count == 4);
                ui.Open();
                ui.list.Visible = true;
                ui.empty.Visible = false;
                ui.list.ShowItems([single]);
                ui.list.SelectedIndex = 0;
                FocusList();
                var row = ui.list.GetItemRectangle(0);
                typeof(HistoryList).GetMethod("OnMouseDoubleClick", BindingFlags.Instance | BindingFlags.NonPublic)!
                    .Invoke(ui.list, [new MouseEventArgs(MouseButtons.Left, 2, row.Left + ui.list.LogicalToDeviceUnits(80),
                        row.Top + ui.list.LogicalToDeviceUnits(26), 0)]);
                Check(writes == 4 && copied?.SameContent(single.Clip) == true && opened.Count == 4);
                ui.Hide();
                Record($"{count} WinForms assertions passed (plus DPAPI migration and format/protection checks); PNG fixture {tiny.Width}x{tiny.Height}.");
                Record("Verified: native panel and tray icon resources, group activation retry, one feed text+PNG, newest first, deduplication, clipboard filters, safe keyboard/mouse actions, explicit web links with injected browser, local PNG output, seconds-based polling, hide/deactivate cancellation, offline/backoff, pause/archive safety, rejection.");
            }
        }
        catch (Exception e)
        {
            if (captureDirectory != null && Directory.Exists(captureDirectory))
                File.AppendAllText(Path.Combine(captureDirectory, "smoke-log.txt"), $"Setup stage {stage}: {e.GetType().Name}\n");
            return stage;
        }
        finally
        {
            CleanupQaFolder(folder);
        }
    }

    // Captures just one of our test forms through its native HWND (never the desktop).
    [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)]
    static extern bool PrintWindow(nint window, nint target, uint flags);

    static bool CaptureNative(Form knownFixture, string file, Control headerAction)
    {
        if (!knownFixture.IsHandleCreated || !knownFixture.Visible) return false;
        knownFixture.Update();
        using var pixels = new Bitmap(knownFixture.Width, knownFixture.Height);
        using var dc = Graphics.FromImage(pixels);
        nint target = dc.GetHdc();
        bool captured;
        try { captured = PrintWindow(knownFixture.Handle, target, 2); }
        finally { dc.ReleaseHdc(target); }
        if (!captured) return false;
        pixels.Save(file, ImageFormat.Png);
        if (Theme.HighContrast) return true;
        var origin = knownFixture.PointToClient(headerAction.PointToScreen(Point.Empty));
        // Sample just inside the rounded button along its straight upper portion.
        // Before the fix this whole band on the left had the underlying page color.
        int y = origin.Y + knownFixture.LogicalToDeviceUnits(5);
        for (int x = origin.X + headerAction.Width / 4; x < origin.X + headerAction.Width / 2; x++)
            if (pixels.GetPixel(x, y).ToArgb() == Theme.Back.ToArgb()) return false;
        return true;
    }

    bool IsUnwantedControlVisible() =>
        home.Controls.Cast<Control>().Any(c => c.Visible && c is Button b
            && new[] { "На ПК", "Общие", "Пауза", "Обновить", "Отправить буфер", "Сохранить буфер" }
                .Any(label => b.Text.StartsWith(label, StringComparison.Ordinal)));

    static void ClickRow(HistoryList control, int index, bool copy)
    {
        var b = control.GetItemRectangle(index);
        var point = new Point(copy ? b.Right - control.LogicalToDeviceUnits(27) : b.Left + control.LogicalToDeviceUnits(24),
            b.Top + control.LogicalToDeviceUnits(27));
        typeof(HistoryList).GetMethod("OnMouseUp", BindingFlags.Instance | BindingFlags.NonPublic)!
            .Invoke(control, [new MouseEventArgs(MouseButtons.Left, 1, point.X, point.Y, 0)]);
    }

    static void ClickLink(HistoryList control, int index)
    {
        var row = control.GetItemRectangle(index);
        var point = new Point(row.Right - control.LogicalToDeviceUnits(76), row.Top + control.LogicalToDeviceUnits(27));
        typeof(HistoryList).GetMethod("OnMouseUp", BindingFlags.Instance | BindingFlags.NonPublic)!
            .Invoke(control, [new MouseEventArgs(MouseButtons.Left, 1, point.X, point.Y, 0)]);
    }

    const string FixtureInvitation = "ct2." + "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" +
        ".BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBA";

    static Activation ActivationFixture() => new("https://example.invalid/demo", FixtureInvitation);

    static Clip FixturePng()
    {
        using var bitmap = new Bitmap(400, 270, PixelFormat.Format32bppArgb);
        using var g = Graphics.FromImage(bitmap);
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.Clear(Color.FromArgb(21, 28, 39));
        using var paper = new SolidBrush(Color.FromArgb(26, 47, 69));
        using var terra = new SolidBrush(Color.FromArgb(237, 82, 71));
        using var light = new SolidBrush(Color.FromArgb(241, 210, 149));
        for (int i = 20; i < 400; i += 28)
            for (int j = 20; j < 270; j += 28) g.FillEllipse(paper, i, j, 2, 2);
        g.FillEllipse(terra, 126, 62, 148, 148);
        g.FillRectangle(light, 184, 115, 32, 39);
        using var outline = new Pen(Color.FromArgb(232, 228, 217), 3);
        g.DrawRoundedRectangle(outline, new Rectangle(175, 102, 50, 64), new Size(11, 11));
        using var bytes = new MemoryStream();
        bitmap.Save(bytes, ImageFormat.Png);
        return new Clip(ClipType.Png, bytes.ToArray());
    }

    internal static int RunIsolatedPreview(bool startHidden)
    {
        string folder = Path.Combine(Path.GetTempPath(), "BuferTURN-smoke-" + Guid.NewGuid().ToString("N"));
        using var wake = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\BuferTURN.IsolatedQa.Show", out bool first);
        if (!first) { wake.Set(); return 0; }
        try
        {
            var vault = new Vault(folder);
            var pair = ActivationFixture().Device;
            vault.Save(pair, new History());
            var fake = new SimRelayState();
            var now = DateTimeOffset.UtcNow;
            fake.PutByPeer(pair, Clip.FromText("До встречи в 19:30 · записка с телефона"), now.AddMinutes(-14));
            fake.PutByPeer(pair, FixturePng(), now.AddMinutes(-8));
            fake.PutByPeer(pair, Clip.FromText("Номер образца: BT-QA-2048"), now.AddMinutes(-2));
            int cursor = 0;
            Clip Sample() => ++cursor % 2 == 0 ? FixturePng() : Clip.FromText($"Синтетическая запись · QA {cursor:D2}");
            using var ui = new Popup(vault, Sample, _ => { }, pc => new Relay(pc, new SimRelayHandler(fake)),
                new StartupRegistration(null, () => null, _ => { }));
            ui.Text = "BuferTURN QA — демо";
            using var context = new TrayContext(ui, wake, startHidden, "BuferTURN QA · изолировано");
            Application.Run(context);
            return 0;
        }
        catch (Exception) { return 1; }
        finally { CleanupQaFolder(folder); }
    }

    static void CleanupQaFolder(string folder)
    {
        // Only a freshly generated child of the system temp directory with an exact one-component name.
        var temp = Path.GetFullPath(Path.GetTempPath());
        var full = Path.GetFullPath(folder);
        var suffix = Path.GetFileName(full);
        if (suffix.Length == 48 && suffix.StartsWith("BuferTURN-smoke-", StringComparison.Ordinal)
            && Guid.TryParseExact(suffix[16..], "N", out _)
            && string.Equals(full, Path.Combine(temp, suffix), StringComparison.OrdinalIgnoreCase)
            && Directory.Exists(full) && !File.GetAttributes(full).HasFlag(FileAttributes.ReparsePoint))
        {
            foreach (var name in new[] { "history.dpapi", "history.dpapi.new", "saved-output.png" })
            {
                var file = Path.Combine(full, name);
                if (File.Exists(file) && !File.GetAttributes(file).HasFlag(FileAttributes.ReparsePoint)) File.Delete(file);
            }
            if (!Directory.EnumerateFileSystemEntries(full).Any()) Directory.Delete(full);
        }
    }


    static void Verify(bool value, [System.Runtime.CompilerServices.CallerLineNumber] int line = 0)
    {
        if (value) return;
        Console.Error.WriteLine($"Synthetic smoke assertion failed at line {line}.");
        throw new InvalidOperationException();
    }

    static void TestVault(string folder, Vault vault, Pairing pair, Clip text)
    {
        var history = new History();
        history.Add(Entry.New(text), DateTimeOffset.UtcNow);
        vault.Save(pair, history);
        var path = Path.Combine(folder, "history.dpapi");
        var encrypted = File.ReadAllBytes(path);
        Verify(encrypted.AsSpan().IndexOf(text.Bytes) == -1);
        Verify(encrypted.AsSpan().IndexOf(Encoding.UTF8.GetBytes(pair.Code)) == -1);
        File.WriteAllBytes(path + ".new", [1, 2]); // Interrupted replacement.
        var restored = vault.Load();
        Verify(restored.Pairing?.Code == pair.Code && restored.Local.Items.Single().Clip.SameContent(text));
        Verify(!File.Exists(path + ".new"));
        encrypted[^1] ^= 1;
        File.WriteAllBytes(path, encrypted);
        try { vault.Load(); throw new InvalidOperationException(); }
        catch (CryptographicException) { Verify(File.ReadAllBytes(path).SequenceEqual(encrypted)); }
        using var v1 = new MemoryStream();
        using (var old = new BinaryWriter(v1, Encoding.UTF8, leaveOpen: true))
        {
            old.Write(1);
            old.Write(pair.Server);
            old.Write("ct1." + new string('A', 43));
            old.Write(1);
            old.Write(Guid.NewGuid().ToByteArray());
            old.Write(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds());
            old.Write((byte)ClipType.Text);
            old.Write(text.Bytes.Length);
            old.Write(text.Bytes);
        }
        File.WriteAllBytes(path, ProtectedData.Protect(v1.ToArray(), null, DataProtectionScope.CurrentUser));
        var migrated = vault.Load();
        Verify(migrated.Pairing == null && migrated.Local.Items.Single().Clip.SameContent(text));
        Verify(vault.Load().Pairing == null);
        var past = DateTimeOffset.UtcNow.AddDays(-8);
        var expired = new History();
        expired.Add(new(Guid.NewGuid(), past, text), past);
        vault.Save(null, expired);
        Verify(vault.Load().Local.Items.Count == 0 && !File.Exists(path));
    }

    static Clip TestClipboard(Pairing pair, Clip text)
    {
        static void Rejected(IDataObject obj)
        {
            try { NativeClipboard.ReadFrom(obj); throw new InvalidOperationException(); }
            catch (ClipboardIssue) { }
        }
        var input = new DataObject();
        input.SetText(text.ReadText(), TextDataFormat.UnicodeText);
        Verify(NativeClipboard.ReadFrom(input).SameContent(text));
        input.SetText("test " + pair.Code, TextDataFormat.UnicodeText);
        Rejected(input);
        input.SetText("private", TextDataFormat.UnicodeText);
        foreach (var marker in new[] { "CanUploadToCloudClipboard", "CanIncludeInClipboardHistory",
            "ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore", "Password Manager" })
        {
            var protectedItem = new DataObject();
            protectedItem.SetText("private", TextDataFormat.UnicodeText);
            protectedItem.SetData(marker, false, new byte[4]);
            Rejected(protectedItem);
        }
        NativeClipboard.Provide(text, obj =>
        {
            Rejected(obj);
            Verify(obj.TryGetData<string>(DataFormats.UnicodeText, false, out var value) && value == text.ReadText());
        });
        using var bitmap = new Bitmap(7, 4, PixelFormat.Format32bppArgb);
        bitmap.SetPixel(2, 1, Color.Coral);
        using var source = new MemoryStream();
        bitmap.Save(source, ImageFormat.Png);
        var picture = new DataObject();
        picture.SetData("PNG", false, source);
        var png = NativeClipboard.ReadFrom(picture);
        Verify(png.Kind == ClipType.Png && png.Width == 7 && png.Height == 4);
        NativeClipboard.Provide(png, obj =>
        {
            Rejected(obj);
            Verify(obj.GetDataPresent(DataFormats.Bitmap, false));
            Verify(obj.TryGetData<MemoryStream>("PNG", false, out var copy) && copy.ToArray().SequenceEqual(png.Bytes));
        });
        using var decoded = NativeClipboard.Decode(png);
        Verify(decoded.GetPixel(2, 1).A == 255 && decoded.GetPixel(0, 0).A == 0);
        var bitmapInput = new DataObject();
        bitmapInput.SetImage(new Bitmap(bitmap));
        Verify(NativeClipboard.ReadFrom(bitmapInput).Width == 7);
        return png;
    }



    internal sealed class SimRelayState
    {
        readonly object gate = new();
        readonly List<(Guid Id, long Created, byte[] Body)> store = [];
        public int Requests, Uploads, IndexRequests, Cancelled;
        public volatile bool Denied, Offline, BlockRequests, DropActivationReply;
        public string? Digest;

        public void PutByPeer(Pairing pair, Clip payload, DateTimeOffset stamp)
        {
            var id = Guid.NewGuid();
            Add(id, pair.Encrypt(id, payload), stamp.ToUnixTimeMilliseconds());
        }

        public void Add(Guid id, byte[] bytes, long created)
        {
            lock (gate) store.Insert(0, (id, created, bytes));
        }

        public string Index()
        {
            lock (gate)
                return JsonSerializer.Serialize(new
                {
                    items = store.OrderByDescending(row => row.Created).Select(row =>
                        new { id = row.Id, createdAt = row.Created, size = row.Body.Length }).ToArray()
                });
        }

        public byte[]? Get(Guid id)
        {
            lock (gate) return store.FirstOrDefault(row => row.Id == id).Body;
        }

        public void Delete(Guid id)
        {
            lock (gate) store.RemoveAll(row => row.Id == id);
        }

        public bool ContainsClear(Clip clip)
        {
            lock (gate) return store.Any(row => row.Body.AsSpan().IndexOf(clip.Bytes) >= 0);
        }
    }

    internal sealed class SimRelayHandler(SimRelayState state) : HttpMessageHandler
    {
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken ct)
        {
            Interlocked.Increment(ref state.Requests);
            var path = req.RequestUri!.AbsolutePath;
            bool list = req.Method == HttpMethod.Get && path == "/demo/v1/clips";
            if (list) Interlocked.Increment(ref state.IndexRequests);
            if (state.BlockRequests)
            {
                try { await Task.Delay(Timeout.Infinite, ct); }
                catch (OperationCanceledException) { Interlocked.Increment(ref state.Cancelled); throw; }
            }
            if (state.Offline) throw new HttpRequestException();
            if (state.Denied) return new(HttpStatusCode.Unauthorized);
            if (path == "/demo/v1/device" && req.Method == HttpMethod.Put)
            {
                var digest = await req.Content!.ReadAsStringAsync(ct);
                if (state.Digest != null && state.Digest != digest) return new(HttpStatusCode.Unauthorized);
                var duplicate = state.Digest == digest;
                state.Digest = digest;
                if (state.DropActivationReply) throw new HttpRequestException();
                return new(duplicate ? HttpStatusCode.NoContent : HttpStatusCode.Created);
            }
            if (list) return new(HttpStatusCode.OK) { Content = new StringContent(state.Index()) };
            if (!Guid.TryParse(req.RequestUri!.Segments[^1], out var id)) return new(HttpStatusCode.NotFound);
            if (req.Method == HttpMethod.Put)
            {
                Interlocked.Increment(ref state.Uploads);
                var body = await req.Content!.ReadAsByteArrayAsync(ct);
                state.Add(id, body, DateTimeOffset.UtcNow.ToUnixTimeMilliseconds());
                return new(HttpStatusCode.Created);
            }
            if (req.Method == HttpMethod.Delete)
            {
                state.Delete(id);
                return new(HttpStatusCode.NoContent);
            }
            if (state.Get(id) is not { } bytes) return new(HttpStatusCode.NotFound);
            var binary = new ByteArrayContent(bytes);
            binary.Headers.ContentType = new("application/octet-stream");
            return new(HttpStatusCode.OK) { Content = binary };
        }
    }
}
