using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using BuferTurn.Updates;

static partial class Program
{
    sealed class SetupQaRegistration : IWindowsSetupRegistration
    {
        public void Apply(string app, SetupIdentity identity) => throw new InvalidOperationException("Cancellation reached registration.");
        public void Remove(string app) => throw new InvalidOperationException("Cancellation reached registration removal.");
    }

    sealed class SyncProgress(Action<int> action) : IProgress<int>
    {
        public void Report(int value) => action(value);
    }

    [StructLayout(LayoutKind.Sequential)]
    struct FixtureBlob { public int Length; public nint Data; }
    [DllImport("crypt32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool CryptProtectData(ref FixtureBlob input, nint desc, nint entropy, nint reserved, nint prompt,
        uint flags, out FixtureBlob output);
    [DllImport("kernel32.dll")]
    static extern nint LocalFree(nint handle);

    static byte[] ProtectSyntheticHistory()
    {
        // Real on-disk Vault schema v2, encrypted with the current test user's DPAPI.
        // The known invitation/device material is synthetic; no real profile is read.
        using var raw = new MemoryStream();
        using (var writer = new BinaryWriter(raw, Encoding.UTF8, leaveOpen: true))
        {
            string Url64(byte marker) => Convert.ToBase64String(Enumerable.Repeat(marker, 32).ToArray())
                .TrimEnd('=').Replace('+', '-').Replace('/', '_');
            writer.Write(2);
            writer.Write("https://example.invalid/isolated");
            writer.Write("dt2." + Url64(13) + "." + Url64(27));
            writer.Write(true);
            writer.Write(""); writer.Write(""); writer.Write(""); // No pending activation.
            writer.Write(1);
            writer.Write(Guid.Parse("bd4b0d52-bfc0-4b1e-a924-2fe777624c22").ToByteArray());
            writer.Write(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds());
            writer.Write((byte)1); // ClipType.Text
            byte[] item = Encoding.UTF8.GetBytes("Synthetic persisted Windows history");
            writer.Write(item.Length);
            writer.Write(item);
        }
        var bytes = raw.ToArray();
        var pinned = GCHandle.Alloc(bytes, GCHandleType.Pinned);
        try
        {
            var input = new FixtureBlob { Length = bytes.Length, Data = pinned.AddrOfPinnedObject() };
            if (!CryptProtectData(ref input, 0, 0, 0, 0, 1, out FixtureBlob output))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            try
            {
                var cipher = new byte[output.Length];
                Marshal.Copy(output.Data, cipher, 0, cipher.Length);
                return cipher;
            }
            finally { _ = LocalFree(output.Data); }
        }
        finally { pinned.Free(); CryptographicOperations.ZeroMemory(bytes); }
    }

    static async Task<int> TestSetup(string v4, string v5, string v5Payload, bool githubDigest)
    {
        if (!OperatingSystem.IsWindows()) return 2;
        static SetupIdentity Identity(string path)
        {
            var meta = FileVersionInfo.GetVersionInfo(path);
            const string tag = "buferturn-build=";
            if (meta.ProductName != "BuferTURN Setup" || meta.ProductVersion is not { } version ||
                meta.Comments is not { } comments || !comments.StartsWith(tag, StringComparison.Ordinal) ||
                !int.TryParse(comments[tag.Length..], System.Globalization.NumberStyles.None,
                    System.Globalization.CultureInfo.InvariantCulture, out int build) || build < 1)
                throw new InvalidDataException("Unexpected setup executable identity.");
            var identity = new SetupIdentity(version, build);
            if (Path.GetFileName(path) != WindowsManifest.InstallerName(identity.Release))
                throw new InvalidDataException("Noncanonical setup artifact name.");
            return identity;
        }
        var from = Identity(v4);
        var to = Identity(v5);
        if (!from.Release.CanUpdateTo(to.Release, from.Build, to.Build))
            throw new InvalidDataException("Expected a sequential same-channel release upgrade.");
        string root = Path.Combine(Path.GetTempPath(), "BuferTURN-InstallQA-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(root);
        var report = Path.Combine(root, "fixture-report.txt");
        var installed = Path.Combine(root, "app", "Current", "BuferTURN.exe");
        var ledger = Path.Combine(root, "app", "Current", "installed.json");
        var receipt = Path.Combine(root, "app", ".Committed");
        var registration = Path.Combine(root, "app", "fixture-shell-state.txt");
        var shortcut = Path.Combine(root, "start-menu", "BuferTURN.lnk");
        var profile = Path.Combine(root, "fixture-profile");
        Directory.CreateDirectory(profile);
        var history = Path.Combine(profile, "history.dpapi");
        var protectedHistory = ProtectSyntheticHistory();
        File.WriteAllBytes(history, protectedHistory);
        var untouched = Path.Combine(root, "scope-sentinel.txt");
        File.WriteAllText(untouched, "Must not be altered.");

        int Run(string executable, string mode)
        {
            var start = new ProcessStartInfo(executable) { UseShellExecute = false, CreateNoWindow = true };
            start.ArgumentList.Add(mode);
            start.ArgumentList.Add(root);
            start.ArgumentList.Add(report);
            using var process = Process.Start(start) ?? throw new InvalidOperationException("No setup process.");
            if (!process.WaitForExit(90_000)) throw new TimeoutException("Synthetic setup test did not exit.");
            return process.ExitCode;
        }
        string CurrentVersion()
        {
            using var mark = JsonDocument.Parse(File.ReadAllBytes(ledger));
            return mark.RootElement.GetProperty("Version").GetString()!;
        }
        string FileSha(string file)
        {
            using var f = File.OpenRead(file);
            return Convert.ToHexStringLower(SHA256.HashData(f));
        }
        void ProfileStillThere()
        {
            Check(File.ReadAllBytes(history).SequenceEqual(protectedHistory), "independent DPAPI profile preserved byte for byte");
            Check(File.ReadAllText(untouched) == "Must not be altered.", "outer fixture file outside install prefix preserved");
        }

        Console.WriteLine("Isolated E2E fixture " + root);
        Check(Run(v4, "--qa-install") == 0 && CurrentVersion() == from.Version, "real x64 initial Setup EXE");
        Check(File.Exists(shortcut) && File.Exists(registration), "real link within disposable fixture, not user Start");
        var firstSha = FileSha(installed);
        ProfileStillThere();

        // As if the first installer was interrupted just after moving known files.
        File.Delete(receipt);
        File.Delete(registration);
        File.Delete(shortcut);
        Check(Run(v4, "--qa-install") == 0 && File.Exists(receipt) && File.Exists(shortcut),
            "recover unacknowledged first install and retry");
        Check(FileSha(installed) == firstSha, "recovery installs identical first release");

        using (var payload = File.OpenRead(v5Payload))
        using (var cancel = new CancellationTokenSource())
        {
            var engine = new WindowsSetupEngine(Path.Combine(root, "app"), new SetupQaRegistration());
            try
            {
                engine.Install(payload, to,
                    new SyncProgress(n => { if (n > 3) cancel.Cancel(); }), cancel.Token);
                throw new InvalidOperationException("Expected mid-staging cancellation.");
            }
            catch (OperationCanceledException) { }
            Check(CurrentVersion() == from.Version && FileSha(installed) == firstSha, "cancelled before cutover");
            Check(!Directory.Exists(Path.Combine(root, "app", ".Stage")), "aborted writable stage removed");
        }
        ProfileStillThere();

        Check(Run(v5, "--qa-fail-update") == 10, "actual EXE with injected post-swap registration fault");
        Check(CurrentVersion() == from.Version && FileSha(installed) == firstSha &&
            File.ReadAllText(registration).StartsWith(from.Version + "\n", StringComparison.Ordinal),
            "restore original image, receipt and shortcut after activation failure");
        ProfileStillThere();

        byte[] actualExe = File.ReadAllBytes(v5);
        string digest = Convert.ToHexStringLower(SHA256.HashData(actualExe));
        string? key = null;
        byte[] manifest = [];
        string asset = FixtureAsset(to.Version, actualExe);
        if (!githubDigest)
        {
            string canonical = FormattableString.Invariant($"buferturn-update-v1\nrepo={WindowsManifest.Repository}\nchannel={to.Release.Channel}\nversion={to.Version}\nplatform=windows\narch=x64\nbuild={to.Build}\nasset={Path.GetFileName(v5)}\nsize={actualExe.Length}\nsha256={digest}\n");
            using var ephemeral = RSA.Create(3072);
            key = Convert.ToBase64String(ephemeral.ExportSubjectPublicKeyInfo());
            string sig = Convert.ToBase64String(ephemeral.SignData(Encoding.ASCII.GetBytes(canonical),
                HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1));
            manifest = Encoding.ASCII.GetBytes(canonical + "signature=" + sig + "\n");
            asset += "," + FixtureAsset(to.Version, manifest, 1021, name: WindowsManifest.ManifestName);
        }
        var listed = "[" + FixtureRelease(to.Version, 1020, asset) + "]";
        WindowsGithubFixture Template(string listing) => new()
        {
            Payload = actualExe, Manifest = manifest, Listing = listing,
            Redirect = "https://release-assets.githubusercontent.com/actual-fixture"
        };
        using var transport = Template(listed);
        using var updater = new WindowsReleaseClient(from.Release, from.Build, githubDigest ?
            WindowsUpdateVerification.GitHubDigest : WindowsUpdateVerification.SignedManifest, key, transport);
        var offer = await updater.CheckAsync() ?? throw new InvalidOperationException("Actual verified offer not found.");
        string staging = Path.Combine(root, "staged-downloads");
        if (githubDigest)
        {
            using (var downgrade = new WindowsReleaseClient(from.Release, to.Build,
                WindowsUpdateVerification.GitHubDigest, testTransport: Template(listed)))
            {
                var fakeNewer = (await downgrade.CheckAsync())!;
                await RejectUpdate(() => downgrade.StageAsync(fakeNewer, staging), "not-an-upgrade");
            }
            var wrongVersion = "[" + FixtureRelease("99.0.0", 1020, FixtureAsset("99.0.0", actualExe)) + "]";
            using (var misplaced = new WindowsReleaseClient(from.Release, from.Build,
                WindowsUpdateVerification.GitHubDigest, testTransport: Template(wrongVersion)))
            {
                var impostor = (await misplaced.CheckAsync())!;
                await RejectUpdate(() => misplaced.StageAsync(impostor, staging), "installer-identity");
            }
            var stale = await updater.StageAsync(offer, staging);
            transport.Listing = "[" + FixtureRelease(to.Version, 1029, asset) + "]";
            await RejectUpdate(() => updater.HandoffAsync(stale, _ => throw new InvalidOperationException("Stale installer launched.")),
                "offer-changed");
            Check(!File.Exists(stale.Path), "revoked offer removed from staging before launch");
            transport.Listing = listed;
            var modified = await updater.StageAsync(offer, staging);
            using (var mutation = new FileStream(modified.Path, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
            {
                int first = mutation.ReadByte();
                mutation.Position = 0;
                mutation.WriteByte((byte)(first ^ 1));
            }
            await RejectUpdate(() => updater.HandoffAsync(modified, _ => throw new InvalidOperationException("Modified installer launched.")),
                "staged-file-changed");
            Check(!File.Exists(modified.Path), "post-stage tamper removed from staging before launch");
            var markRemoved = await updater.StageAsync(offer, staging);
            File.Delete(markRemoved.Path + ":Zone.Identifier");
            await RejectUpdate(() => updater.HandoffAsync(markRemoved, _ =>
                throw new InvalidOperationException("Installer without Windows Internet mark launched.")), "missing-internet-mark");
            Check(!File.Exists(markRemoved.Path), "unmarked installer is not launched and is discarded");
            Check(FileSha(installed) == firstSha, "rejected updates never change installed app");
            ProfileStillThere();
        }
        var staged = await updater.StageAsync(offer, staging);
        Check(File.ReadAllText(staged.Path + ":Zone.Identifier").Contains("ZoneId=3", StringComparison.Ordinal), "Windows Internet Zone preserved");
        Check(FileSha(staged.Path) == digest, "staged actual executable verified");
        await updater.HandoffAsync(staged, path => Check(Run(path, "--qa-install") == 0, "only verified actual Setup PE launched in fixture"));
        Check(!transport.Leak, "no login, cookie or credential during updater");
        Check(CurrentVersion() == to.Version && FileSha(installed) != firstSha, "actual upgrade to new native app");
        ProfileStillThere();

        var setupDocs = Path.Combine(root, "app", "Current", "START.txt");
        var notice = Path.Combine(root, "app", "Current", "licenses", "NOTICE.txt");
        Check(File.Exists(notice) && File.ReadAllText(setupDocs).Contains("Пуск", StringComparison.Ordinal)
            && !File.ReadAllText(setupDocs).Contains("Распакуйте весь архив", StringComparison.Ordinal),
            "installed guide and license notice, not portable instructions");
        var appSmoke = Path.Combine(root, "native-smoke");
        var checkApp = new ProcessStartInfo(installed) { UseShellExecute = false, CreateNoWindow = true };
        checkApp.ArgumentList.Add("--smoke-capture");
        checkApp.ArgumentList.Add(appSmoke);
        using (var process = Process.Start(checkApp) ?? throw new InvalidOperationException("No app self-test process."))
            Check(process.WaitForExit(90_000) && process.ExitCode == 0, "actual installed application synthetic DPAPI v1/v2 and UI smoke");
        Check(File.ReadAllText(Path.Combine(appSmoke, "smoke-log.txt")).Contains("DPAPI migration", StringComparison.Ordinal),
            "actual Vault migrated old schema with history retained");
        ProfileStillThere();

        Check(Run(v4, "--qa-install") != 0 && CurrentVersion() == to.Version, "older standalone installer cannot downgrade");
        Check(Run(v5, "--qa-preview") == 0 && File.Exists(Path.Combine(root, "Setup-QA.png")), "native branded installer rendered");
        Check(Run(v4, "--qa-uninstall") == 0 && !File.Exists(installed) && !File.Exists(shortcut) && !File.Exists(registration),
            "real Setup removal only inside isolated prefix");
        ProfileStillThere();
        File.AppendAllText(report, $"{(githubDigest ? "GITHUB DIGEST" : "SIGNED")} SCOPE/RECOVERY/CANCEL/ROLLBACK/UPDATE/UNINSTALL PASS; {checks} assertions; setup SHA256={digest}\n");
        Console.WriteLine(File.ReadAllText(report));
        return 0;
    }
}