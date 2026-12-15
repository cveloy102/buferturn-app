using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace BuferTurn.Updates;

public sealed class UpdateRejected : Exception
{
    public string Reason { get; }
    internal UpdateRejected(string reason) : base(reason) => Reason = reason;
}

// Exact subset of SemVer in protocol/updates/v1. No culture-sensitive numbers,
// legacy dotted versions, build metadata, arbitrary suffixes or lexical sort.
public sealed partial class ReleaseVersion : IComparable<ReleaseVersion>
{
    public string Value { get; }
    public string Channel { get; }
    public string Family { get; }
    readonly int major, minor, patch;
    readonly string[] suffix;
    readonly string train;

    ReleaseVersion(string raw, int major, int minor, int patch, string prerelease)
    {
        Value = raw; this.major = major; this.minor = minor; this.patch = patch;
        suffix = prerelease.Length == 0 ? [] : prerelease.Split('.');
        Channel = prerelease.Length == 0 ? "stable" : prerelease.StartsWith("rc.", StringComparison.Ordinal) &&
            !prerelease.Contains("-feed.", StringComparison.Ordinal) ? "rc" : "qa";
        Family = Channel != "qa" ? Channel : prerelease.StartsWith("rc.", StringComparison.Ordinal) ? "rc-feed.qa" :
            prerelease.StartsWith("feed.", StringComparison.Ordinal) ? "feed.qa" : "qa";
        train = Family == "rc-feed.qa" ? prerelease[..prerelease.IndexOf("-feed.", StringComparison.Ordinal)] : "";
    }

    [GeneratedRegex(@"\A(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,9})(?:-(rc\.[1-9][0-9]{0,9}|(?:rc\.[1-9][0-9]{0,9}-)?feed\.qa\.[1-9][0-9]{0,9}|qa\.[1-9][0-9]{0,9}))?\z",
        RegexOptions.CultureInvariant | RegexOptions.NonBacktracking)]
    private static partial Regex VersionPattern();
    [GeneratedRegex("[0-9]+", RegexOptions.CultureInvariant | RegexOptions.NonBacktracking)]
    private static partial Regex DecimalRuns();

    public static ReleaseVersion Parse(string raw)
    {
        var match = raw is { Length: > 0 and <= 80 } ? VersionPattern().Match(raw) : Match.Empty;
        if (!match.Success) throw new UpdateRejected("invalid-version");
        int ParsePart(string s) => int.TryParse(s, NumberStyles.None, CultureInfo.InvariantCulture, out int n)
            ? n : throw new UpdateRejected("version-overflow");
        string suffix = match.Groups[4].Value;
        foreach (Match embedded in DecimalRuns().Matches(suffix)) _ = ParsePart(embedded.Value);
        return new ReleaseVersion(raw, ParsePart(match.Groups[1].Value), ParsePart(match.Groups[2].Value),
            ParsePart(match.Groups[3].Value), suffix);
    }

    public static bool TryParse(string? raw, out ReleaseVersion? version)
    {
        if (raw == null) { version = null; return false; }
        try { version = Parse(raw); return true; }
        catch (UpdateRejected) { version = null; return false; }
    }

    public bool Compatible(ReleaseVersion offered) =>
        (Channel == "rc" && offered.Channel == "stable") ||
        (Channel == offered.Channel && Family == offered.Family && train == offered.train);

    public bool CanUpdateTo(ReleaseVersion offered, int installedBuild, int offeredBuild) =>
        installedBuild > 0 && offeredBuild > installedBuild && Compatible(offered) && offered.CompareTo(this) > 0;

    public int CompareTo(ReleaseVersion? other)
    {
        if (other == null) return 1;
        int diff = major.CompareTo(other.major);
        if (diff == 0) diff = minor.CompareTo(other.minor);
        if (diff == 0) diff = patch.CompareTo(other.patch);
        if (diff != 0) return diff;
        if (suffix.Length == 0 || other.suffix.Length == 0)
            return (suffix.Length == 0).CompareTo(other.suffix.Length == 0);
        for (int i = 0; i < Math.Min(suffix.Length, other.suffix.Length); i++)
        {
            bool numeric = int.TryParse(suffix[i], NumberStyles.None, CultureInfo.InvariantCulture, out int a);
            bool otherNumeric = int.TryParse(other.suffix[i], NumberStyles.None, CultureInfo.InvariantCulture, out int b);
            diff = numeric && otherNumeric ? a.CompareTo(b) : numeric != otherNumeric ? (numeric ? -1 : 1) :
                StringComparer.Ordinal.Compare(suffix[i], other.suffix[i]);
            if (diff != 0) return diff;
        }
        return suffix.Length.CompareTo(other.suffix.Length);
    }
}

public sealed class VerifiedWindowsManifest
{
    public ReleaseVersion Version { get; }
    public int Build { get; }
    public int Size { get; }
    public string Sha256 { get; }
    public string InstallerName => WindowsManifest.InstallerName(Version);

    internal VerifiedWindowsManifest(ReleaseVersion version, int build, int size, string digest)
    { Version = version; Build = build; Size = size; Sha256 = digest; }
}

public static class WindowsManifest
{
    public const string Repository = "cveloy102/buferturn-app";
    public const string ManifestName = "BuferTURN-update-v1-windows-x64.txt";
    public const int MaxPayload = 512 * 1024 * 1024;
    public const int MaxManifest = 4096;
    const string Header = "buferturn-update-v1";
    static readonly string[] Fields = ["repo", "channel", "version", "platform", "arch", "build", "asset", "size", "sha256", "signature"];

    public static string InstallerName(ReleaseVersion version) => $"BuferTURN-{version.Value}-windows-x64-setup.exe";

    public static VerifiedWindowsManifest Verify(ReadOnlySpan<byte> wire, string pinnedKey, string tag)
    {
        if (wire.IsEmpty || wire.Length > MaxManifest || wire[^1] != 10) throw Reject("invalid-wire-size");
        foreach (byte value in wire)
            if (value != 10 && (value < 32 || value > 126)) throw Reject("non-ascii-or-controls");
        string[] lines = Encoding.ASCII.GetString(wire[..^1]).Split('\n');
        if (lines.Length != 11 || lines[0] != Header) throw Reject("invalid-layout");
        for (int i = 0; i < Fields.Length; i++)
            if (!lines[i + 1].StartsWith(Fields[i] + "=", StringComparison.Ordinal)) throw Reject("wrong-field-order");
        string Get(int i) => lines[i + 1][(Fields[i].Length + 1)..];
        var version = ReleaseVersion.Parse(Get(2));
        int build = Positive(Get(5), int.MaxValue);
        int size = Positive(Get(7), MaxPayload);
        string digest = Get(8), encodedSignature = Get(9);
        if (tag != "v" + version.Value) throw Reject("wrong-tag");
        if (Get(0) != Repository || Get(1) != version.Channel || Get(3) != "windows" ||
            Get(4) != "x64" || Get(6) != InstallerName(version) || !IsDigest(digest))
            throw Reject("target-or-layout");
        byte[] signature = CanonicalBase64(encodedSignature, 512);
        if (signature.Length != 384) throw Reject("invalid-signature-length");
        int unsignedLength = wire.Length - lines[^1].Length - 1;
        using var key = ReadKey(pinnedKey);
        if (!key.VerifyData(wire[..unsignedLength], signature, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1))
            throw Reject("incorrect-signature");
        return new VerifiedWindowsManifest(version, build, size, digest);
    }

    public static byte[] CanonicalBase64(string encoded, int limit)
    {
        if (encoded is not { Length: > 0 } || encoded.Length > limit) throw Reject("invalid-base64");
        try
        {
            byte[] bytes = Convert.FromBase64String(encoded);
            if (Convert.ToBase64String(bytes) != encoded) throw Reject("noncanonical-base64");
            return bytes;
        }
        catch (FormatException) { throw Reject("invalid-base64"); }
    }

    public static RSA ReadKey(string encoded)
    {
        var key = RSA.Create();
        try
        {
            byte[] spki = CanonicalBase64(encoded, 1024);
            key.ImportSubjectPublicKeyInfo(spki, out int consumed);
            if (key.KeySize != 3072 || consumed != spki.Length ||
                !key.ExportParameters(false).Exponent!.AsSpan().SequenceEqual(new byte[] { 1, 0, 1 }) ||
                Convert.ToBase64String(key.ExportSubjectPublicKeyInfo()) != encoded)
                throw Reject("unsupported-key");
            return key;
        }
        catch (CryptographicException) { key.Dispose(); throw Reject("invalid-key"); }
        catch { key.Dispose(); throw; }
    }

    static int Positive(string value, int max) =>
        value.Length is > 0 and <= 10 && value[0] is >= '1' and <= '9' &&
        int.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out int number) &&
        number <= max ? number : throw Reject("invalid-number");

    public static bool IsDigest(string s) => s.Length == 64 && s.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f');
    internal static UpdateRejected Reject(string reason) => new(reason);
}