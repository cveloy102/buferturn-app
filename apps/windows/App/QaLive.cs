#if BUFERTURN_ISOLATED_QA
using System.Drawing.Imaging;
using System.Security.Cryptography;
using System.Text;

namespace BuferTurn;

internal sealed partial class Popup
{
    // Fresh group only: no reference to an installed profile, OCR, or either user's clipboard.
    internal static int RunLiveQa(string workdir, bool resume = false)
    {
        workdir = Path.GetFullPath(workdir);
        string journal = Path.Combine(workdir, resume ? "windows-live-resumed.log" : "windows-live.log");
        string profile = Path.Combine(workdir, "win-live-profile");
        if (File.Exists(journal) || resume != Directory.Exists(profile)) return 10;
        var report = new List<string>();
        void Log(string line)
        {
            report.Add(line);
            File.WriteAllLines(journal, report);
        }

        try
        {
            var endpoint = Pairing.NormalizeServer(File.ReadAllText(Path.Combine(workdir, "endpoint.txt")).Trim());
            string invitation = "";
            if (!resume)
            {
                byte[] secret = ProtectedData.Unprotect(File.ReadAllBytes(Path.Combine(workdir, "windows.dpapi")),
                    null, DataProtectionScope.CurrentUser);
                try { invitation = Encoding.ASCII.GetString(secret); }
                finally { CryptographicOperations.ZeroMemory(secret); }
            }

            var marker = Clip.FromText("BT_QA_WINDOWS_E2E_20261216");
            var picture = FixturePng();
            var androidMarker = File.ReadAllText(Path.Combine(workdir, "android-fixture.txt")).Trim();
            if (androidMarker.Length == 0 || androidMarker.Length > 128 || Pairing.ContainsCode(androidMarker)) return 11;
            string resultPath = Path.Combine(workdir, "from-android.png");
            int reads = 0, writes = 0, stage = 12;
            Clip? lastCopied = null;
            DataObject synth = new();
            var vault = new Vault(profile);
            using var ui = new Popup(vault, () => { ++reads; return NativeClipboard.ReadFrom(synth); },
                clip => { ++writes; NativeClipboard.Provide(clip, _ => { }); lastCopied = clip; },
                key => new Relay(key), new StartupRegistration(null, () => null, _ => { }),
                choosePng: _ => resultPath, clipboardFocus: () => true);
            ui.keepOpenDuringLiveQa = true;
            using var loop = new ApplicationContext();
            _ = ui.Handle;
            int result = 0;
            ui.BeginInvoke((Action)(async () =>
            {
                try { await Run(); }
                catch (Exception ex) { result = stage; Log($"FAIL stage={stage}, type={ex.GetType().Name}"); }
                finally { loop.ExitThread(); }
            }));
            Application.Run(loop);
            return result;

            bool Key(Keys key)
            {
                Message message = default;
                return ui.ProcessCmdKey(ref message, key);
            }

            async Task WaitFor(Func<bool> fn, int millis)
            {
                var limit = Environment.TickCount64 + millis;
                while (!fn() && Environment.TickCount64 < limit) await Task.Delay(45);
                Verify(fn());
            }

            async Task Run()
            {
                var watch = System.Diagnostics.Stopwatch.StartNew();
                stage = 13;
                if (resume)
                {
                    Verify(ui.Paired && ui.pairing?.Server == endpoint);
                    ui.Open();
                    await WaitFor(() => ui.refreshing == null && ui.feedState == FeedState.Current, 35_000);
                    var localKnown = ui.feed.Single(x => x.Clip.Kind == ClipType.Text && x.Clip.SameContent(marker));
                    _ = localKnown.Id;
                    Verify(ui.feed.Any(x => x.Clip.Kind == ClipType.Png && x.Clip.Width == 400 && x.Clip.Height == 270));
                    Log("Reopened the already paired synthetic Windows profile; no manual refresh and no new upload.");
                }
                else
                {
                    ui.Open(settings: true);
                    ui.server.Text = endpoint;
                    ui.code.Text = invitation;
                    invitation = "";
                    ui.connect.PerformClick();
                    await WaitFor(() => ui.active == null && ui.refreshing == null && ui.feedState == FeedState.Current, 30_000);
                    Verify(ui.Paired && ui.page == Page.Feed && ui.feed.Length == 0);
                    Log($"Connected Windows, fresh group empty, trusted system HTTPS, ms={watch.ElapsedMilliseconds}.");

                    stage = 14;
                    synth.SetText(marker.ReadText(), TextDataFormat.UnicodeText);
                    Verify(Key(Keys.Control | Keys.V));
                    await WaitFor(() => ui.active == null && ui.feed.Length == 1, 32_000);
                    Verify(ui.feed[0].Clip.SameContent(marker));
                    Verify(Key(Keys.Control | Keys.V) && ui.active == null && ui.feed.Length == 1);
                    Verify(reads == 2 && writes == 0);
                    Log($"Windows text sent and decrypted: bytes={marker.Bytes.Length}, hash={Hash(marker.Bytes)}. Repeated paste ignored.");

                    stage = 15;
                    synth = new DataObject();
                    synth.SetData("PNG", false, new MemoryStream(picture.Bytes, writable: false));
                    ui.paste.PerformClick();
                    await WaitFor(() => ui.active == null && ui.feed.Length == 2, 32_000);
                    Verify(ui.feed[0].Clip.Kind == ClipType.Png);
                    var sentPng = ui.feed[0].Clip;
                    using (var a = NativeClipboard.Decode(sentPng))
                    using (var b = NativeClipboard.Decode(picture))
                        Verify(RgbHash(a) == RgbHash(b) && a.Size == b.Size);
                    using var checkedPng = NativeClipboard.Decode(sentPng);
                    Log($"Windows PNG sent: {sentPng.Width}x{sentPng.Height}, bytes={sentPng.Bytes.Length}, PNG={Hash(sentPng.Bytes)}, RGB={RgbHash(checkedPng)}.");
                    Verify(reads == 3 && writes == 0);
                }
                stage = 16;
                // No manual refresh or pulling files: wait for the normal visible-window timer.
                string expectedRgb = "832AD640BC0355421B20EFB08979F5E604E2229E68A187DBDA499296C099C7FE";
                var awaitingPeer = watch.ElapsedMilliseconds;
                Log("Windows ready, waiting for Android through the normal 15 s timer.");
                await WaitFor(() => ui.feed.Any(x => x.Clip.Kind == ClipType.Text && x.Clip.ReadText() == androidMarker) &&
                    ui.feed.Any(x => x.Clip.Kind == ClipType.Png && x.Clip.Width == 72 && x.Clip.Height == 48), 8 * 60_000);
                Verify(ui.feed.Length == 4);
                Verify(ui.feed.Zip(ui.feed.Skip(1), (early, late) => early.Created >= late.Created).All(x => x));
                var arrived = ui.feed.Single(x => x.Clip.Kind == ClipType.Png && x.Clip.Width == 72 && x.Clip.Height == 48);
                using (var decoded = NativeClipboard.Decode(arrived.Clip)) Verify(RgbHash(decoded) == expectedRgb);
                Log($"Both Android records arrived by auto-refresh after {watch.ElapsedMilliseconds - awaitingPeer} ms; PNG 72x48 RGB exact, PNG bytes={arrived.Clip.Bytes.Length}, sha256={Hash(arrived.Clip.Bytes)}.");

                stage = 17;
                int imageIndex = Array.FindIndex(ui.feed, x => x.Id == arrived.Id);
                ui.list.SelectedIndex = imageIndex;
                ui.SaveSelectedPng();
                Verify(File.ReadAllBytes(resultPath).SequenceEqual(arrived.Clip.Bytes));
                ClickRow(ui.list, imageIndex, copy: true);
                Verify(lastCopied?.SameContent(arrived.Clip) == true && !ui.Visible);
                ui.Open();
                await WaitFor(() => ui.refreshing == null && ui.feed.Length == 4, 30_000);
                ui.list.SelectedIndex = Array.FindIndex(ui.feed, x => x.Clip.Kind == ClipType.Text && x.Clip.ReadText() == androidMarker);
                ui.list.Focus();
                if (ui.list.Focused) Verify(Key(Keys.Control | Keys.C));
                else ui.CopySelected();
                Verify(lastCopied?.ReadText() == androidMarker && writes == 2 && reads == (resume ? 0 : 3) && !ui.Visible);
                Log("Windows copied PNG and text through the isolated IDataObject output and explicitly saved exact PNG; no working clipboard access.");
                Log($"PASS Windows integrated test, 4 rows, full elapsed ms={watch.ElapsedMilliseconds}.");
            }
        }
        catch (Exception ex)
        {
            Log($"Setup failed: {ex.GetType().Name}.");
            return 19;
        }
    }

    static string Hash(byte[] bytes) => Convert.ToHexString(SHA256.HashData(bytes));
    static string RgbHash(Bitmap picture)
    {
        var rgb = new byte[picture.Width * picture.Height * 3];
        int i = 0;
        for (int y = 0; y < picture.Height; y++)
            for (int x = 0; x < picture.Width; x++)
            {
                var pixel = picture.GetPixel(x, y);
                rgb[i++] = pixel.R;
                rgb[i++] = pixel.G;
                rgb[i++] = pixel.B;
            }
        return Hash(rgb);
    }
}
#endif
