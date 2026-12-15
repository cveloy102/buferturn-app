using Microsoft.Win32;

namespace BuferTurn.Setup;

internal sealed class DesktopRegistration(string root, string startMenu, bool isolated, bool failOnce = false)
    : BuferTurn.Updates.IWindowsSetupRegistration
{
    const string Entry = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\" +
        BuferTurn.Updates.WindowsSetupEngine.DesktopProductId;
    readonly string shortcut = Path.Combine(startMenu, "BuferTURN.lnk");
    readonly string testReceipt = Path.Combine(root, "fixture-shell-state.txt");
    bool fail = failOnce;

    public void Apply(string appExecutable, BuferTurn.Updates.SetupIdentity identity)
    {
        if (fail) { fail = false; throw new IOException("Synthetic registration fault."); }
        if (isolated)
        {
            // The test creates a real .lnk outside the user's Start menu.
            Shortcut(appExecutable);
            File.WriteAllText(testReceipt, identity.Version + "\n" + identity.Build);
            return;
        }
        RequireOwnedRegistration();
        var uninstall = Path.Combine(root, "Uninstall.exe");
        BuferTurn.Updates.UpdatePaths.RequireRegular(uninstall);
        Shortcut(appExecutable);
        using var entry = Registry.CurrentUser.CreateSubKey(Entry);
        entry.SetValue("DisplayName", "BuferTURN");
        entry.SetValue("Publisher", "BuferTURN");
        entry.SetValue("DisplayVersion", identity.Version);
        entry.SetValue("DisplayIcon", appExecutable + ",0");
        entry.SetValue("InstallLocation", root);
        entry.SetValue("UninstallString", $"\"{uninstall}\" --uninstall");
        entry.SetValue("NoModify", 1, RegistryValueKind.DWord);
        entry.SetValue("NoRepair", 1, RegistryValueKind.DWord);
    }

    public void Remove(string appExecutable)
    {
        if (!isolated) RequireOwnedRegistration();
        if (File.Exists(shortcut))
        {
            BuferTurn.Updates.UpdatePaths.RequireRegular(shortcut);
            dynamic shell = NewShell();
            dynamic link = shell.CreateShortcut(shortcut);
            if (!string.Equals((string)link.TargetPath, appExecutable, StringComparison.OrdinalIgnoreCase))
                throw new IOException("An unrelated Start shortcut uses the same name.");
            File.Delete(shortcut);
        }
        if (isolated)
        {
            if (File.Exists(testReceipt)) File.Delete(testReceipt);
        }
        else Registry.CurrentUser.DeleteSubKey(Entry, throwOnMissingSubKey: false);
    }

    void RequireOwnedRegistration()
    {
        using var existing = Registry.CurrentUser.OpenSubKey(Entry, writable: false);
        if (existing != null && !string.Equals(existing.GetValue("InstallLocation") as string, root,
            StringComparison.OrdinalIgnoreCase))
            throw new IOException("A different installation owns the uninstall entry.");
    }

    void Shortcut(string executable)
    {
        BuferTurn.Updates.UpdatePaths.CheckPath(startMenu);
        Directory.CreateDirectory(startMenu);
        BuferTurn.Updates.UpdatePaths.CheckPath(shortcut);
        dynamic shell = NewShell();
        if (File.Exists(shortcut))
        {
            dynamic old = shell.CreateShortcut(shortcut);
            if (!string.Equals((string)old.TargetPath, executable, StringComparison.OrdinalIgnoreCase))
                throw new IOException("An unrelated Start shortcut uses the same name.");
        }
        dynamic link = shell.CreateShortcut(shortcut);
        link.TargetPath = executable;
        link.WorkingDirectory = Path.GetDirectoryName(executable);
        link.IconLocation = executable + ",0";
        link.Description = "BuferTURN";
        link.Save();
    }

    static object NewShell() => Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell")
        ?? throw new IOException("Windows shell is unavailable.")) ?? throw new IOException("Windows shell is unavailable.");
}