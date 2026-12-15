using System.Security.Cryptography;

namespace BuferTurn.Updates;

public sealed class StagedWindowsInstaller
{
    public string Path { get; }
    internal const string InternetMark = "[ZoneTransfer]\r\nZoneId=3\r\n";
    readonly ReleaseVersion installed;
    readonly int installedBuild;
    readonly bool requireInternetMark;
    internal WindowsReleaseOffer Offer { get; }
    internal StagedWindowsInstaller(string path, WindowsReleaseOffer offer, ReleaseVersion installed, int installedBuild,
        bool requireInternetMark)
    { Path = path; Offer = offer; this.installed = installed; this.installedBuild = installedBuild;
        this.requireInternetMark = requireInternetMark; }

    internal void ValidateInstallerIdentity(Stream file)
    {
        file.Position = 0;
        WindowsSetupEngine.ValidateX64(file);
        var properties = System.Diagnostics.FileVersionInfo.GetVersionInfo(Path);
        var culture = System.Globalization.CultureInfo.InvariantCulture;
        const string buildPrefix = "buferturn-build=";
        string? metadata = properties.Comments;
        if (properties.ProductName != "BuferTURN Setup" || properties.CompanyName != "BuferTURN" ||
            properties.ProductVersion != Offer.Version.Value ||
            metadata == null || !metadata.StartsWith(buildPrefix, StringComparison.Ordinal) ||
            !int.TryParse(metadata.AsSpan(buildPrefix.Length), System.Globalization.NumberStyles.None, culture, out int build) ||
            metadata != buildPrefix + build.ToString(culture) ||
            (Offer.SignedBuild is int signed && signed != build))
            throw WindowsManifest.Reject("installer-identity");
        // In digest mode there is no trusted build number in the release text:
        // only the embedded native metadata, after checking the download bytes.
        if (!installed.CanUpdateTo(Offer.Version, installedBuild, build))
            throw WindowsManifest.Reject("not-an-upgrade");
    }

    internal void Discard()
    {
        UpdatePaths.DeleteFile(Path);
        string folder = System.IO.Path.GetDirectoryName(Path)!;
        UpdatePaths.CheckPath(folder);
        if (Directory.Exists(folder) && !Directory.EnumerateFileSystemEntries(folder).Any()) Directory.Delete(folder);
    }

    // Lock the verified executable against modifications or renames through handoff.
    // The consumer can inject a fake launcher; metadata cannot supply any command.
    public void WithVerifiedInstaller(Action<string> launch)
    {
        UpdatePaths.RequireRegular(Path);
        using var file = new FileStream(Path, FileMode.Open, FileAccess.Read, FileShare.Read);
        if (file.Length != Offer.Size ||
            !CryptographicOperations.FixedTimeEquals(SHA256.HashData(file), Convert.FromHexString(Offer.Sha256)))
            throw WindowsManifest.Reject("staged-file-changed");
        ValidateInstallerIdentity(file);
        if (!requireInternetMark) { launch(Path); return; }

        FileStream zone;
        try { zone = new FileStream(Path + ":Zone.Identifier", FileMode.Open, FileAccess.Read, FileShare.Read); }
        catch (FileNotFoundException) { throw WindowsManifest.Reject("missing-internet-mark"); }
        using (zone)
        {
            Span<byte> mark = stackalloc byte[InternetMark.Length];
            if (zone.Length != mark.Length) throw WindowsManifest.Reject("missing-internet-mark");
            zone.ReadExactly(mark);
            if (!mark.SequenceEqual(System.Text.Encoding.ASCII.GetBytes(InternetMark)))
                throw WindowsManifest.Reject("missing-internet-mark");
            launch(Path);
        }
    }
}

public sealed partial class WindowsReleaseClient
{
    public async Task<StagedWindowsInstaller> StageAsync(WindowsReleaseOffer offer, string root,
        IProgress<int>? progress = null, CancellationToken cancellation = default, bool internetZone = true)
    {
        var current = await CheckAsync(cancellation).ConfigureAwait(false);
        if (!offer.SameAs(current)) throw Reject("offer-changed");
        var target = offer;
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        timeout.CancelAfter(TimeSpan.FromMinutes(10));
        var token = timeout.Token;
        root = Path.GetFullPath(root);
        UpdatePaths.CheckPath(root);
        Directory.CreateDirectory(root);
        UpdatePaths.CheckPath(root);
        string folder = Path.Combine(root, Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        var part = Path.Combine(folder, ".download");
        var result = Path.Combine(folder, target.InstallerName);
        try
        {
            using var response = await OpenAsset(offer.PayloadId, token).ConfigureAwait(false);
            ContentLength(response.Content, target.Size, target.Size);
            using var incoming = await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false);
            using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            var buffer = new byte[64 * 1024];
            int total = 0, percent = -1;
            await using (var output = new FileStream(part, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                buffer.Length, FileOptions.Asynchronous | FileOptions.SequentialScan))
            {
                while (await incoming.ReadAsync(buffer, token).ConfigureAwait(false) is int count && count > 0)
                {
                    if (count > target.Size - total) throw Reject("payload-too-large");
                    await output.WriteAsync(buffer.AsMemory(0, count), token).ConfigureAwait(false);
                    digest.AppendData(buffer, 0, count);
                    total += count;
                    int now = (int)(100L * total / target.Size);
                    if (percent != now) { percent = now; progress?.Report(now); }
                }
                await output.FlushAsync(token).ConfigureAwait(false);
                output.Flush(flushToDisk: true);
            }
            if (total != target.Size ||
                !CryptographicOperations.FixedTimeEquals(digest.GetHashAndReset(), Convert.FromHexString(target.Sha256)))
                throw Reject("payload-content");
            token.ThrowIfCancellationRequested();
            File.Move(part, result);
            // HttpClient does not apply the downloaded-file mark itself. The normal
            // Windows launch still goes through Explorer/default platform policy.
            bool protectWindowsLaunch = OperatingSystem.IsWindows() && internetZone;
            if (protectWindowsLaunch) File.WriteAllText(result + ":Zone.Identifier", StagedWindowsInstaller.InternetMark);
            var ready = new StagedWindowsInstaller(result, target, installed, installedBuild, protectWindowsLaunch);
            if (verification == WindowsUpdateVerification.GitHubDigest)
            {
                using var binary = new FileStream(result, FileMode.Open, FileAccess.Read, FileShare.Read);
                ready.ValidateInstallerIdentity(binary);
            }
            token.ThrowIfCancellationRequested();
            return ready;
        }
        catch
        {
            UpdatePaths.DeleteFile(part);
            UpdatePaths.DeleteFile(result);
            if (Directory.Exists(folder) && !Directory.EnumerateFileSystemEntries(folder).Any()) Directory.Delete(folder);
            throw;
        }
    }

    public async Task HandoffAsync(StagedWindowsInstaller installer, Action<string> launch,
        CancellationToken cancellation = default)
    {
        try
        {
            // Check again after a slow download, before the real platform launch. The
            // handoff below holds a read lock through the final integrity/PE checks.
            var newest = await CheckAsync(cancellation).ConfigureAwait(false);
            if (!installer.Offer.SameAs(newest)) throw Reject("offer-changed");
            await Task.Run(() => installer.WithVerifiedInstaller(path =>
            {
                cancellation.ThrowIfCancellationRequested();
                launch(path);
            }), cancellation).ConfigureAwait(false);
        }
        catch
        {
            try { installer.Discard(); }
            catch (Exception error) when (error is UpdateRejected or IOException or UnauthorizedAccessException) { }
            throw;
        }
    }

    static string Sha(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));

    static void ContentLength(HttpContent content, int limit, int? expected)
    {
        long? length = content.Headers.ContentLength;
        if (length != null && (length < 1 || length > limit || (expected != null && length != expected)))
            throw Reject("content-length");
        if (content.Headers.ContentEncoding.Count != 0) throw Reject("unsupported-encoding");
    }

    static async Task<byte[]> ReadCapped(HttpContent content, int limit, int? expected, CancellationToken token)
    {
        ContentLength(content, limit, expected);
        using var source = await content.ReadAsStreamAsync(token).ConfigureAwait(false);
        using var buffer = new MemoryStream();
        var block = new byte[16 * 1024];
        while (await source.ReadAsync(block, token).ConfigureAwait(false) is int count && count > 0)
        {
            if (count > limit - buffer.Length) throw Reject("bounded-response");
            buffer.Write(block, 0, count);
        }
        if (buffer.Length == 0 || (expected != null && buffer.Length != expected)) throw Reject("short-response");
        return buffer.ToArray();
    }
}

public static class UpdatePaths
{
    public static void CheckPath(string path)
    {
        for (string? here = Path.GetFullPath(path); here != null; here = Path.GetDirectoryName(here))
        {
            try
            {
                if ((File.GetAttributes(here) & FileAttributes.ReparsePoint) != 0)
                    throw WindowsManifest.Reject("linked-path");
            }
            catch (FileNotFoundException) { }
            catch (DirectoryNotFoundException) { }
        }
    }

    public static void RequireRegular(string path)
    {
        CheckPath(path);
        if (!File.Exists(path)) throw WindowsManifest.Reject("missing-staged-file");
    }

    internal static void DeleteFile(string path)
    {
        if (File.Exists(path))
        {
            RequireRegular(path);
            File.Delete(path);
        }
    }
}