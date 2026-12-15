using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace BuferTurn.Updates;

public sealed record SetupIdentity(string Version, int Build)
{
    public ReleaseVersion Release => ReleaseVersion.Parse(Version);
}

public interface IWindowsSetupRegistration
{
    void Apply(string appExecutable, SetupIdentity identity);
    void Remove(string appExecutable);
}

public sealed partial class WindowsSetupEngine
{
    public const string UserProgramFolder = "Desktop";
    // Match previous installer builds. The key is per user and independent of version or locale.
    public const string DesktopProductId = "BuferTURN.Desktop";
    readonly string root, active, backup, next, receipt, app;
    readonly IWindowsSetupRegistration shell;
    sealed record Marker(string Format, string Version, int Build, string Transaction, string AppSha256)
    {
        public SetupIdentity Identity => new(Version, Build);
    }
    const string Format = "buferturn-install-v1";

    public WindowsSetupEngine(string prefix, IWindowsSetupRegistration registration)
    {
        root = Path.GetFullPath(prefix);
        if (Path.GetPathRoot(root) == root) throw Failure("invalid-setup-root");
        UpdatePaths.CheckPath(root);
        shell = registration;
        active = Child("Current");
        backup = Child(".Rollback");
        next = Child(".Stage");
        receipt = Child(".Committed");
        app = Path.Combine(active, "BuferTURN.exe");
    }

    public string AppExecutable => app;
    public SetupIdentity? Installed
    {
        get
        {
            UpdatePaths.CheckPath(active);
            return Directory.Exists(active) ? ReadMarker(active).Identity : null;
        }
    }

    public void Install(Stream bundle, SetupIdentity product, IProgress<int>? progress = null,
        CancellationToken token = default)
    {
        var version = product.Release;
        if (product.Build <= 0) throw Failure("invalid-setup-build");
        using var held = Lock();
        Recover();
        Marker? previous = Directory.Exists(active) ? ReadMarker(active) : null;
        if (previous != null && !previous.Identity.Release.CanUpdateTo(version, previous.Build, product.Build))
            throw Failure("not-an-upgrade");
        string transaction = Guid.NewGuid().ToString("N");
        bool registrationTouched = false, movedPrevious = false, movedNext = false, committed = false;
        try
        {
            token.ThrowIfCancellationRequested();
            Directory.CreateDirectory(next);
            Extract(bundle, next, progress, token);
            using (var image = OpenRegular(Path.Combine(next, "BuferTURN.exe")))
            {
                ValidateX64(image);
                image.Position = 0;
                WriteDurable(Path.Combine(next, "installed.json"), JsonSerializer.Serialize(new Marker(Format,
                    product.Version, product.Build, transaction, Convert.ToHexStringLower(SHA256.HashData(image)))));
            }
            progress?.Report(84);
            token.ThrowIfCancellationRequested();
            if (previous != null) { MoveSlot(active, backup); movedPrevious = true; }
            MoveSlot(next, active);
            movedNext = true;
            registrationTouched = true;
            shell.Apply(app, product);
            WriteAtomically(receipt, transaction);
            committed = true;
            progress?.Report(100);
        }
        catch
        {
            if (!committed)
            {
                if (movedNext && Directory.Exists(active)) MoveSlot(active, next);
                if (movedPrevious && Directory.Exists(backup) && !Directory.Exists(active)) MoveSlot(backup, active);
                if (registrationTouched)
                {
                    if (previous != null) shell.Apply(app, previous.Identity);
                    else shell.Remove(app);
                }
                if (Directory.Exists(next)) RemoveSlot(next);
            }
            throw;
        }
        if (Directory.Exists(backup))
        {
            try { RemoveSlot(backup); }
            catch (IOException) { } // Known prior version remains recoverable on next setup launch.
        }
    }

    public void Uninstall(IProgress<int>? progress = null)
    {
        using var held = Lock();
        Recover();
        if (!Directory.Exists(active)) return;
        Marker previous = ReadMarker(active);
        MoveSlot(active, backup);
        try
        {
            shell.Remove(app);
            if (File.Exists(receipt)) UpdatePaths.DeleteFile(receipt);
        }
        catch
        {
            if (!Directory.Exists(active) && Directory.Exists(backup)) MoveSlot(backup, active);
            shell.Apply(app, previous.Identity);
            throw;
        }
        RemoveSlot(backup);
        progress?.Report(100);
    }

    void Recover()
    {
        if (Directory.Exists(backup))
        {
            _ = ReadMarker(backup);
            if (!Directory.Exists(active)) MoveSlot(backup, active);
            else
            {
                Marker now = ReadMarker(active);
                bool finished = File.Exists(receipt) && ReadSmall(receipt) == now.Transaction;
                if (finished) RemoveSlot(backup);
                else
                {
                    if (Directory.Exists(next)) RemoveSlot(next);
                    MoveSlot(active, next);
                    MoveSlot(backup, active);
                }
            }
            shell.Apply(app, ReadMarker(active).Identity);
        }
        if (Directory.Exists(active) && !Directory.Exists(backup))
        {
            var installed = ReadMarker(active);
            if (!File.Exists(receipt))
            {
                // Interrupted first cutover: only own validated slot, no acknowledged commit.
                if (Directory.Exists(next)) RemoveSlot(next);
                MoveSlot(active, next);
                shell.Remove(app);
            }
            else if (ReadSmall(receipt) != installed.Transaction)
                throw Failure("invalid-install-state");
        }
        if (Directory.Exists(next)) RemoveSlot(next);
    }

    FileStream Lock()
    {
        UpdatePaths.CheckPath(root);
        Directory.CreateDirectory(root);
        var path = Child(".SetupLock");
        UpdatePaths.CheckPath(path);
        return new FileStream(path, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None, 1, FileOptions.DeleteOnClose);
    }

    string Child(string name) => Path.Combine(root, name);
    void EnsureOwnedSlot(string path)
    {
        if (path != active && path != backup && path != next) throw Failure("outside-setup-prefix");
        UpdatePaths.CheckPath(path);
    }

    void MoveSlot(string from, string to)
    {
        EnsureOwnedSlot(from); EnsureOwnedSlot(to);
        ValidateSlotFiles(from);
        Directory.Move(from, to);
    }

    void RemoveSlot(string folder)
    {
        EnsureOwnedSlot(folder);
        var files = ValidateSlotFiles(folder);
        foreach (var file in files) UpdatePaths.DeleteFile(file);
        string permits = Path.Combine(folder, "licenses");
        if (Directory.Exists(permits)) Directory.Delete(permits);
        Directory.Delete(folder);
    }

    Marker ReadMarker(string folder)
    {
        EnsureOwnedSlot(folder);
        ValidateSlotFiles(folder);
        Marker? own;
        try { own = JsonSerializer.Deserialize<Marker>(ReadSmall(Path.Combine(folder, "installed.json"))); }
        catch (JsonException) { throw Failure("invalid-install-state"); }
        if (own == null || own.Format != Format || own.Build <= 0 ||
            !Guid.TryParseExact(own.Transaction, "N", out _) || !WindowsManifest.IsDigest(own.AppSha256) ||
            !ReleaseVersion.TryParse(own.Version, out _)) throw Failure("invalid-install-state");
        using var executable = OpenRegular(Path.Combine(folder, "BuferTURN.exe"));
        if (!CryptographicOperations.FixedTimeEquals(SHA256.HashData(executable), Convert.FromHexString(own.AppSha256)))
            throw Failure("installed-file-changed");
        return own;
    }

    static string ReadSmall(string path)
    {
        using var f = OpenRegular(path);
        if (f.Length <= 0 || f.Length > 4096) throw Failure("invalid-install-state");
        using var text = new StreamReader(f, Encoding.UTF8);
        return text.ReadToEnd();
    }

    static FileStream OpenRegular(string path)
    {
        UpdatePaths.RequireRegular(path);
        return new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
    }

    static void WriteDurable(string path, string text)
    {
        using var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        output.Write(Encoding.UTF8.GetBytes(text));
        output.Flush(flushToDisk: true);
    }

    static void WriteAtomically(string destination, string content)
    {
        UpdatePaths.CheckPath(destination);
        string temp = destination + "." + Guid.NewGuid().ToString("N");
        try
        {
            WriteDurable(temp, content);
            File.Move(temp, destination, overwrite: true);
        }
        finally { if (File.Exists(temp)) UpdatePaths.DeleteFile(temp); }
    }

    static UpdateRejected Failure(string cause) => WindowsManifest.Reject(cause);
}