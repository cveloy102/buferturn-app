using System.Diagnostics;
using System.Text.Json;
using BuferTurn.Updates;

static partial class Program
{
    static int TestSetupLegacyWorkingDirectory(string old2, string old3, string patched)
    {
        if (!OperatingSystem.IsWindows()) return 2;
        // Only the QA twins (not the released installers) accept the isolated
        // commands below. No test path points at LocalAppData/Start/clipboard.
        foreach (var (file, version) in new[] { (old2, "1.0.0-rc.2"), (old3, "1.0.0-rc.3"), (patched, "1.0.0-rc.4") })
        {
            var id = FileVersionInfo.GetVersionInfo(file);
            Check(id.ProductName == "BuferTURN Setup" && id.ProductVersion == version &&
                Path.GetFileName(file) == WindowsManifest.InstallerName(ReleaseVersion.Parse(version)),
                "Isolated test executable identity");
        }

        int Invoke(string setup, string root, bool legacy, bool patchedLauncher = false)
        {
            string current = Path.Combine(root, "app", "Current");
            string report = Path.Combine(root, "fixture-report.txt");
            var start = patchedLauncher ? WindowsSetupLaunch.ForUpdate(setup, Environment.ProcessId) :
                new ProcessStartInfo(setup) { UseShellExecute = legacy, CreateNoWindow = !legacy };
            if (patchedLauncher)
            {
                Check(start.UseShellExecute && start.WorkingDirectory == Path.GetDirectoryName(Path.GetFullPath(setup)) &&
                    start.ArgumentList.SequenceEqual(new[] { "--update-from", Environment.ProcessId.ToString(
                        System.Globalization.CultureInfo.InvariantCulture) }),
                    "Patched launcher binds absolute staging directory without changing shell policy");
                // Keep the real launch policy and cwd, substitute only the isolated QA arguments.
                start.ArgumentList.Clear();
            }
            start.WindowStyle = ProcessWindowStyle.Hidden;
            start.ArgumentList.Add("--qa-install");
            start.ArgumentList.Add(root);
            start.ArgumentList.Add(report);
            var previous = Environment.CurrentDirectory;
            Process process;
            try
            {
                Environment.CurrentDirectory = Directory.Exists(current) ? current : root;
                process = Process.Start(start) ?? throw new InvalidOperationException("Synthetic installer did not open.");
            }
            finally
            {
                // The launcher must not be what keeps Current locked.
                Environment.CurrentDirectory = previous;
            }
            using (process)
            {
                if (!process.WaitForExit(45_000)) throw new TimeoutException("Synthetic installer did not close.");
                return process.ExitCode;
            }
        }

        (string Root, byte[] Profile) Prepare(string stillInstalled)
        {
            string root = Path.Combine(Path.GetTempPath(), "BuferTURN-InstallQA-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            byte[] profile = ProtectSyntheticHistory();
            File.WriteAllBytes(Path.Combine(root, "synthetic-history.dpapi"), profile);
            Check(Invoke(stillInstalled, root, legacy: false) == 0, "Clean earlier release installed into disposable prefix");
            return (root, profile);
        }

        string Installed(string root)
        {
            using var reader = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(root, "app", "Current", "installed.json")));
            string? version = reader.RootElement.GetProperty("Version").GetString();
            Check(version != null && FileVersionInfo.GetVersionInfo(Path.Combine(root, "app", "Current", "BuferTURN.exe"))
                .ProductVersion == version, "Native App and transaction marker agree");
            Check(!Directory.Exists(Path.Combine(root, "app", ".Rollback")) &&
                !Directory.Exists(Path.Combine(root, "app", ".Stage")), "No orphaned transaction slot");
            return version!;
        }

        void ProfileIntact(string root, byte[] expected)
        {
            Check(File.ReadAllBytes(Path.Combine(root, "synthetic-history.dpapi")).SequenceEqual(expected),
                "Only synthetic encrypted profile remains unchanged");
        }

        var first = Prepare(old2);
        Check(Invoke(old3, first.Root, legacy: true) == 4 && Installed(first.Root) == "1.0.0-rc.2" &&
            File.ReadAllText(Path.Combine(first.Root, "fixture-report.txt")).Contains("--qa-install IOException 1.0.0-rc.2",
                StringComparison.Ordinal), "Unchanged release reproduced self-locked Current with legacy inherited cwd");
        ProfileIntact(first.Root, first.Profile);
        Check(Invoke(patched, first.Root, legacy: true) == 0 && Installed(first.Root) == "1.0.0-rc.4",
            "Legacy RC.2 launcher inherited Current, but patched Setup detached itself before the rename");
        Check(File.ReadAllText(Path.Combine(first.Root, "fixture-report.txt")).Contains(
            "working-directory: detached from managed prefix", StringComparison.Ordinal), "Explicit Setup-side defense ran");
        ProfileIntact(first.Root, first.Profile);

        var second = Prepare(old3);
        Check(Invoke(patched, second.Root, legacy: true) == 0 && Installed(second.Root) == "1.0.0-rc.4",
            "Legacy RC.3 launcher inherited Current, but patched Setup was independently compatible");
        Check(File.ReadAllText(Path.Combine(second.Root, "fixture-report.txt")).Contains(
            "working-directory: detached from managed prefix", StringComparison.Ordinal), "RC.3 path exercised Setup relocation");
        ProfileIntact(second.Root, second.Profile);

        var third = Prepare(old3);
        Check(Invoke(patched, third.Root, legacy: false, patchedLauncher: true) == 0 &&
            Installed(third.Root) == "1.0.0-rc.4", "Patched launcher supplies staging cwd and reaches real Setup");
        Check(File.ReadAllText(Path.Combine(third.Root, "fixture-report.txt")).Contains(
            "working-directory: already outside managed prefix", StringComparison.Ordinal), "Patched launcher did not need Setup fallback");
        ProfileIntact(third.Root, third.Profile);

        Console.WriteLine($"Windows legacy working-directory: {checks} isolated assertions passed.");
        return 0;
    }
}
