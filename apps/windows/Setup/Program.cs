using System.Diagnostics;
using System.Globalization;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using BuferTurn.Updates;

namespace BuferTurn.Setup;

internal static class Program
{
    static readonly Assembly Assembly = Assembly.GetExecutingAssembly();
    static readonly string Prefix = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "Programs", "BuferTURN", WindowsSetupEngine.UserProgramFolder);
    static readonly string Cache = Path.Combine(Prefix, "Uninstall.exe");
    static readonly string Start = Environment.GetFolderPath(Environment.SpecialFolder.Programs);

    [STAThread]
    static int Main(string[] args)
    {
        ApplicationConfiguration.Initialize();
        try
        {
            if (RuntimeInformation.OSArchitecture != Architecture.X64)
                throw new PlatformNotSupportedException("Нужна 64‑битная Windows на x64.");
#if BUFERTURN_SETUP_QA
            if (args.Length == 3 && args[0].StartsWith("--qa-", StringComparison.Ordinal))
                return RunQa(args[0], args[1], args[2]);
#endif
            WindowsSetupLaunch.ReleaseInheritedDirectory(Prefix,
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData));
            if (args is ["--cleanup-cached", var pidText] && int.TryParse(pidText, out int cleanupPid))
                return FinishUninstall(cleanupPid);
            bool remove = args is ["--uninstall"];
            if (args is ["--update-from", var from])
            {
                var expected = Path.Combine(Prefix, "Current", "BuferTURN.exe");
                if (!int.TryParse(from, NumberStyles.None, CultureInfo.InvariantCulture, out int processId))
                    return 3;
                WaitForProcess(processId, expected);
            }
            else if (args.Length != 0 && !remove) return 3;
            var engine = new WindowsSetupEngine(Prefix, new DesktopRegistration(Prefix, Start, isolated: false));
            var product = remove ? engine.Installed ?? Identity() : Identity();
            using var window = new SetupWindow(product, engine.Installed, Prefix, remove, (progress, token) =>
            {
                if (remove) engine.Uninstall(progress);
                else
                {
                    using var pack = Payload();
                    bool createdCache = PrepareUninstaller();
                    try { engine.Install(pack, product, progress, token); }
                    catch
                    {
                        if (createdCache && engine.Installed == null)
                        {
                            UpdatePaths.RequireRegular(Cache);
                            File.Delete(Cache);
                        }
                        throw;
                    }
                }
            });
            Application.Run(window);
            if (remove && window.Completed) ScheduleCacheCleanup();
            else if (window.Completed && window.OpenAfterSetup)
                Process.Start(new ProcessStartInfo { FileName = engine.AppExecutable, UseShellExecute = true })?.Dispose();
            return window.Completed ? 0 : 1;
        }
        catch (Exception error)
        {
#if BUFERTURN_SETUP_QA
            if (args.Length == 3 && args[0].StartsWith("--qa-", StringComparison.Ordinal)) return 4;
#endif
            MessageBox.Show(SetupFeedback.Describe(error),
                "BuferTURN · установка", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 4;
        }
    }

    static SetupIdentity Identity()
    {
        var metadata = Assembly.GetCustomAttributes<AssemblyMetadataAttribute>().ToDictionary(x => x.Key, x => x.Value);
        return new SetupIdentity(metadata["SetupVersion"] ?? "", int.Parse(metadata["SetupBuild"] ?? "", CultureInfo.InvariantCulture));
    }

    static Stream Payload() => Assembly.GetManifestResourceStream("BuferTurn.Setup.Payload.zip")
        ?? throw new InvalidDataException("Missing embedded payload");

    static void WaitForProcess(int pid, string expected)
    {
        if (pid <= 0 || pid == Environment.ProcessId) throw new InvalidDataException();
        Process previous;
        try { previous = Process.GetProcessById(pid); }
        catch (ArgumentException) { return; } // It exited after clicking install.
        using (previous)
        {
            if (!string.Equals(previous.MainModule?.FileName, expected, StringComparison.OrdinalIgnoreCase))
                throw new IOException("Another process holds the recorded ID.");
            if (!previous.WaitForExit(18000)) throw new IOException("The previous program is still open.");
        }
    }

    static bool PrepareUninstaller()
    {
        UpdatePaths.CheckPath(Prefix);
        Directory.CreateDirectory(Prefix);
        if (File.Exists(Cache)) { UpdatePaths.RequireRegular(Cache); return false; }
        string src = Environment.ProcessPath ?? throw new IOException();
        string temporary = Cache + "." + Guid.NewGuid().ToString("N");
        try
        {
            UpdatePaths.RequireRegular(src);
            File.Copy(src, temporary, overwrite: false);
            File.Move(temporary, Cache);
            return true;
        }
        finally
        {
            if (File.Exists(temporary)) { UpdatePaths.RequireRegular(temporary); File.Delete(temporary); }
        }
    }

    static void ScheduleCacheCleanup()
    {
        string src = Environment.ProcessPath ?? throw new IOException();
        // A user running the standalone installer with --uninstall need not spawn a helper.
        if (!string.Equals(src, Cache, StringComparison.OrdinalIgnoreCase))
        {
            RemoveOwnedCache();
            return;
        }
        string temp = Path.Combine(Path.GetTempPath(), "BuferTURN-Setup-Cleanup-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(temp);
        UpdatePaths.CheckPath(temp);
        string helper = Path.Combine(temp, "BuferTURN-Setup.exe");
        File.Copy(src, helper);
        var options = new ProcessStartInfo(helper) { UseShellExecute = false, CreateNoWindow = true };
        options.ArgumentList.Add("--cleanup-cached");
        options.ArgumentList.Add(Environment.ProcessId.ToString(CultureInfo.InvariantCulture));
        Process.Start(options)?.Dispose();
    }

    static int FinishUninstall(int pid)
    {
        var self = Environment.ProcessPath ?? throw new IOException();
        var folder = Path.GetDirectoryName(self) ?? throw new IOException();
        string key = Path.GetFileName(folder);
        const string lead = "BuferTURN-Setup-Cleanup-";
        if (Path.GetFileName(self) != "BuferTURN-Setup.exe" ||
            folder != Path.Combine(Path.GetTempPath(), key) || !key.StartsWith(lead, StringComparison.Ordinal) ||
            !Guid.TryParseExact(key[lead.Length..], "N", out _)) return 3;
        WaitForProcess(pid, Cache);
        UpdatePaths.RequireRegular(Cache);
        byte[] Hash(string file) { using var f = File.OpenRead(file); return SHA256.HashData(f); }
        if (!CryptographicOperations.FixedTimeEquals(Hash(self), Hash(Cache))) return 3;
        RemoveOwnedCache();
        return 0;
    }

    static void RemoveOwnedCache()
    {
        if (Directory.Exists(Path.Combine(Prefix, "Current")) || Directory.Exists(Path.Combine(Prefix, ".Rollback"))) return;
        if (File.Exists(Cache)) { UpdatePaths.RequireRegular(Cache); File.Delete(Cache); }
        if (Directory.Exists(Prefix) && !Directory.EnumerateFileSystemEntries(Prefix).Any()) Directory.Delete(Prefix);
    }

#if BUFERTURN_SETUP_QA
    static int RunQa(string command, string test, string report)
    {
        string full = Path.GetFullPath(test);
        string name = Path.GetFileName(full);
        const string prefix = "BuferTURN-InstallQA-";
        if (full != Path.Combine(Path.GetTempPath(), name) || !name.StartsWith(prefix, StringComparison.Ordinal) ||
            !Guid.TryParseExact(name[prefix.Length..], "N", out _) ||
            Path.GetFullPath(report) != Path.Combine(full, "fixture-report.txt")) return 3;
        UpdatePaths.CheckPath(full);
        if (!Directory.Exists(full)) return 3;
        var engine = new WindowsSetupEngine(Path.Combine(full, "app"),
            new DesktopRegistration(Path.Combine(full, "app"), Path.Combine(full, "start-menu"), isolated: true,
                failOnce: command == "--qa-fail-update"));
        try
        {
            bool detached = WindowsSetupLaunch.ReleaseInheritedDirectory(Path.Combine(full, "app"), full);
            File.AppendAllText(report, detached ? "working-directory: detached from managed prefix\n" :
                "working-directory: already outside managed prefix\n");
            if (command is "--qa-install" or "--qa-fail-update")
            {
                using var archive = Payload();
                engine.Install(archive, Identity());
            }
            else if (command == "--qa-uninstall") engine.Uninstall();
            else if (command == "--qa-preview")
            {
                using var window = new SetupWindow(Identity(), null, full, false, (_, _) => { }, screenshot: true);
                window.Shown += (_, _) =>
                {
                    using var frame = new Bitmap(window.Width, window.Height);
                    window.DrawToBitmap(frame, new Rectangle(0, 0, window.Width, window.Height));
                    frame.Save(Path.Combine(full, "Setup-QA.png"), System.Drawing.Imaging.ImageFormat.Png);
                    window.Close();
                };
                Application.Run(window);
            }
            else return 3;
            File.AppendAllText(report, command + " PASS " + (engine.Installed?.Version ?? "not-installed") + "\n");
            return 0;
        }
        catch (Exception error)
        {
            File.AppendAllText(report, command + " " + error.GetType().Name + " " + (engine.Installed?.Version ?? "not-installed") + "\n");
            return command == "--qa-fail-update" ? 10 : 4;
        }
    }
#endif
}