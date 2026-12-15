using System.Globalization;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using BuferTurn.Updates;

namespace BuferTurn;

internal sealed record ConfiguredUpdate(ReleaseVersion Version, int Build, WindowsUpdateVerification Verification,
    string? Key, string Directory)
{
    // This one shared test key is never a production trust root, even by build mistake.
    static readonly HashSet<string> RehearsalKeyDigests = new(StringComparer.Ordinal)
    {
        "B4722BBE114F4786535A8CD3D89D4F0FA0048493E1F410DDE7AC3C6A8484CBDB",  // current inert interop pin
        "7E25BDEB7E8AFCF47D2781349E2BD54980D7F547D73AF44CF93CEFB5EA3F1D02",  // retired interop pin
        "8615B8A6FED1DE7738025CFB31EEFE6E43CAB62A82A5002AE22E2119081DEDD5",  // closed RC rehearsal only
    };

    public static ConfiguredUpdate? Read()
    {
        if (RuntimeInformation.ProcessArchitecture != Architecture.X64) return null;
#if BUFERTURN_ISOLATED_QA
        return null;
#else
        var meta = typeof(ConfiguredUpdate).Assembly.GetCustomAttributes<AssemblyMetadataAttribute>()
            .Where(m => m.Key.StartsWith("BuferUpdate", StringComparison.Ordinal))
            .ToDictionary(m => m.Key, m => m.Value ?? "");
        string Value(string name) => meta.TryGetValue("BuferUpdate" + name, out string? x) ? x : "";
        string mode = Value("Mode");
        if (mode is not ("github-public" or "github-digest") || Value("Repository") != WindowsManifest.Repository) return null;
        var method = mode == "github-digest" ? WindowsUpdateVerification.GitHubDigest :
            WindowsUpdateVerification.SignedManifest;
        var root = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string expected = Path.Combine(root, "Programs", "BuferTURN", WindowsSetupEngine.UserProgramFolder, "Current", "BuferTURN.exe");
        if (!string.Equals(expected, Environment.ProcessPath, StringComparison.OrdinalIgnoreCase)) return null;
        try
        {
            string key = Value("Key");
            var version = ReleaseVersion.Parse(Value("Version"));
            string rawBuild = Value("Build");
            if (version.Channel != Value("Channel") || !int.TryParse(rawBuild, NumberStyles.None,
                CultureInfo.InvariantCulture, out int build) || build <= 0 ||
                rawBuild != build.ToString(CultureInfo.InvariantCulture)) return null;
            if (method == WindowsUpdateVerification.SignedManifest)
            {
                byte[] spki = WindowsManifest.CanonicalBase64(key, 1024);
                if (RehearsalKeyDigests.Contains(Convert.ToHexString(SHA256.HashData(spki)))) return null;
                using var rsa = WindowsManifest.ReadKey(key);
            }
            else if (key.Length != 0) return null;
            return new ConfiguredUpdate(version, build, method, key.Length == 0 ? null : key,
                Path.Combine(root, "BuferTURN-Updater"));
        }
        catch (UpdateRejected) { return null; }
#endif
    }

    public bool TakeDailySlot()
    {
        var time = Path.Combine(Directory, "last-attempt-utc.txt");
        try
        {
            UpdatePaths.CheckPath(time);
            if (File.Exists(time) && new FileInfo(time).Length <= 100 && DateTimeOffset.TryParseExact(File.ReadAllText(time),
                "O", CultureInfo.InvariantCulture, DateTimeStyles.None, out var last) &&
                DateTimeOffset.UtcNow - last < TimeSpan.FromDays(1)) return false;
            System.IO.Directory.CreateDirectory(Directory);
            UpdatePaths.CheckPath(time);
            File.WriteAllText(time, DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture));
        }
        catch (Exception error) when (error is UpdateRejected or IOException or UnauthorizedAccessException) { return false; }
        return true;
    }
}