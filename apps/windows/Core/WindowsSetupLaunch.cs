using System.Diagnostics;
using System.Globalization;

namespace BuferTurn.Updates;

public static class WindowsSetupLaunch
{
    // ShellExecute inherits the caller's directory when WorkingDirectory is empty.
    // The Start-menu shortcut uses Current as its directory, and keeping that
    // directory open prevents the installer itself from moving the old slot.
    public static ProcessStartInfo ForUpdate(string stagedInstaller, int previousProcessId)
    {
        if (previousProcessId <= 0) throw WindowsManifest.Reject("invalid-update-process");
        string full = Path.GetFullPath(stagedInstaller);
        UpdatePaths.RequireRegular(full);
        var start = new ProcessStartInfo(full)
        {
            UseShellExecute = true,
            WorkingDirectory = Path.GetDirectoryName(full) ?? throw WindowsManifest.Reject("invalid-stage-directory")
        };
        start.ArgumentList.Add("--update-from");
        start.ArgumentList.Add(previousProcessId.ToString(CultureInfo.InvariantCulture));
        return start;
    }

    // Setup must also stand alone: already-released clients have not set their
    // WorkingDirectory. Detach before any rename, including recovery/uninstall.
    public static bool ReleaseInheritedDirectory(string installPrefix, string fallbackDirectory)
    {
        string prefix = CanonicalDirectory(installPrefix);
        if (!IsInside(CanonicalDirectory(Environment.CurrentDirectory), prefix)) return false;
        string fallback = CanonicalDirectory(fallbackDirectory);
        if (IsInside(fallback, prefix) || !Directory.Exists(fallback))
            throw WindowsManifest.Reject("invalid-setup-working-directory");
        UpdatePaths.CheckPath(fallback);
        Environment.CurrentDirectory = fallback;
        return true;
    }

    static string CanonicalDirectory(string value) => Path.TrimEndingDirectorySeparator(Path.GetFullPath(value));

    static bool IsInside(string path, string prefix) =>
        path.Equals(prefix, StringComparison.OrdinalIgnoreCase) ||
        path.StartsWith(Path.EndsInDirectorySeparator(prefix) ? prefix : prefix + Path.DirectorySeparatorChar,
            StringComparison.OrdinalIgnoreCase);
}
