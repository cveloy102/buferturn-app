using System.Globalization;
using System.Net;
using System.Text.Json;

namespace BuferTurn.Updates;

public enum WindowsUpdateVerification { SignedManifest, GitHubDigest }

public sealed class WindowsReleaseOffer
{
    public ReleaseVersion Version { get; }
    public int Size { get; }
    public string Sha256 { get; }
    public string InstallerName => WindowsManifest.InstallerName(Version);
    internal int? SignedBuild { get; }
    internal long ReleaseId { get; }
    internal long PayloadId { get; }
    internal long? ManifestId { get; }
    internal WindowsUpdateVerification Verification { get; }

    internal WindowsReleaseOffer(ReleaseVersion version, long releaseId, long payloadId, int size, string digest,
        WindowsUpdateVerification verification, long? manifestId = null, int? signedBuild = null)
    {
        Version = version;
        ReleaseId = releaseId;
        PayloadId = payloadId;
        Size = size;
        Sha256 = digest;
        Verification = verification;
        ManifestId = manifestId;
        SignedBuild = signedBuild;
    }

    internal bool SameAs(WindowsReleaseOffer? other) => other != null &&
        ReleaseId == other.ReleaseId && PayloadId == other.PayloadId && ManifestId == other.ManifestId &&
        Version.Value == other.Version.Value && SignedBuild == other.SignedBuild &&
        Size == other.Size && Sha256 == other.Sha256 && Verification == other.Verification;
}

public sealed partial class WindowsReleaseClient : IDisposable
{
    const string Api = "https://api.github.com/repos/" + WindowsManifest.Repository;
    const string Cdn = "release-assets.githubusercontent.com";
    const int ListLimit = 2 * 1024 * 1024;
    readonly ReleaseVersion installed;
    readonly int installedBuild;
    readonly string? pin;
    readonly WindowsUpdateVerification verification;
    readonly HttpClient http;
    sealed record ListedAsset(long Id, int Size, string? Digest);
    sealed record Candidate(ReleaseVersion Version, long Id, JsonElement Json, ListedAsset? Manifest = null,
        ListedAsset? Payload = null);

    public WindowsReleaseClient(ReleaseVersion current, int currentBuild, string pinnedSpki,
        HttpMessageHandler? testTransport = null)
        : this(current, currentBuild, WindowsUpdateVerification.SignedManifest, pinnedSpki, testTransport) { }

    public WindowsReleaseClient(ReleaseVersion current, int currentBuild, WindowsUpdateVerification verification,
        string? pinnedSpki = null, HttpMessageHandler? testTransport = null)
    {
        if (currentBuild <= 0) throw Reject("invalid-installed-build");
        switch (verification)
        {
            case WindowsUpdateVerification.SignedManifest:
                using (WindowsManifest.ReadKey(pinnedSpki ?? "")) { }
                break;
            case WindowsUpdateVerification.GitHubDigest when pinnedSpki == null:
                break;
            default: throw Reject("invalid-verification-mode");
        }
        installed = current;
        installedBuild = currentBuild;
        this.verification = verification;
        pin = pinnedSpki;
        http = new HttpClient(testTransport ?? new SocketsHttpHandler
        {
            AllowAutoRedirect = false,
            UseCookies = false,
            Credentials = null,
            AutomaticDecompression = DecompressionMethods.None,
            ConnectTimeout = TimeSpan.FromSeconds(12),
            MaxResponseHeadersLength = 32
        }) { Timeout = Timeout.InfiniteTimeSpan };
    }

    public async Task<WindowsReleaseOffer?> CheckAsync(CancellationToken cancellation = default)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        timeout.CancelAfter(TimeSpan.FromSeconds(30));
        var token = timeout.Token;
        using var response = await Send(new Uri(Api + "/releases?per_page=30"), json: true, token).ConfigureAwait(false);
        RequireOk(response);
        byte[] listing = await ReadCapped(response.Content, ListLimit, null, token).ConfigureAwait(false);
        try
        {
            using var parsed = JsonDocument.Parse(listing, new JsonDocumentOptions { MaxDepth = 16, AllowDuplicateProperties = false });
            if (parsed.RootElement.ValueKind != JsonValueKind.Array ||
                parsed.RootElement.GetArrayLength() > 30) throw Reject("invalid-listing");
            List<Candidate> candidates = [];
            var knownTags = new HashSet<string>(StringComparer.Ordinal);
            var knownReleaseIds = new HashSet<long>();
            foreach (var release in parsed.RootElement.EnumerateArray())
            {
                if (release.ValueKind != JsonValueKind.Object) throw Reject("invalid-listing");
                bool draft = Bool(release, "draft");
                string tag = Str(release, "tag_name", 128);
                if (draft || !tag.StartsWith('v') || !ReleaseVersion.TryParse(tag[1..], out var resolved) || resolved is not { } version ||
                    !installed.Compatible(version) || version.CompareTo(installed) <= 0) continue;
                if (!knownTags.Add(tag)) throw Reject("duplicate-tag");
                long id = Id(release);
                if (!knownReleaseIds.Add(id)) throw Reject("duplicate-release-id");
                if (Bool(release, "prerelease") != (version.Channel != "stable"))
                    throw Reject("prerelease-mismatch");
                if (verification == WindowsUpdateVerification.GitHubDigest)
                {
                    candidates.Add(new Candidate(version, id, release));
                    continue;
                }
                var platformManifest = Asset(release, WindowsManifest.ManifestName, WindowsManifest.MaxManifest);
                var installer = Asset(release, WindowsManifest.InstallerName(version), WindowsManifest.MaxPayload);
                if (platformManifest != null || installer != null)
                    candidates.Add(new Candidate(version, id, release, platformManifest, installer));
            }
            var newest = candidates.OrderByDescending(x => x.Version).FirstOrDefault();
            if (newest == null) return null;
            if (verification == WindowsUpdateVerification.GitHubDigest)
            {
                // Choose the newest eligible release first. An incomplete or malformed
                // newest Windows asset must never silently select an older release.
                var asset = Asset(newest.Json, WindowsManifest.InstallerName(newest.Version),
                    WindowsManifest.MaxPayload, requireDigest: true) ?? throw Reject("incomplete-release");
                return new WindowsReleaseOffer(newest.Version, newest.Id, asset.Id, asset.Size, asset.Digest!, verification);
            }
            var payload = newest.Payload ?? throw Reject("incomplete-release");
            var listedManifest = newest.Manifest ?? throw Reject("incomplete-release");
            if (payload.Id == listedManifest.Id) throw Reject("duplicate-asset-id");
            using var signed = await OpenAsset(listedManifest.Id, token).ConfigureAwait(false);
            byte[] wire = await ReadCapped(signed.Content, WindowsManifest.MaxManifest, listedManifest.Size, token).ConfigureAwait(false);
            if (listedManifest.Digest != null && listedManifest.Digest != Sha(wire)) throw Reject("github-manifest-digest");
            var manifest = WindowsManifest.Verify(wire, pin!, "v" + newest.Version.Value);
            if (!installed.CanUpdateTo(manifest.Version, installedBuild, manifest.Build)) throw Reject("not-an-upgrade");
            if (payload.Size != manifest.Size || (payload.Digest != null && payload.Digest != manifest.Sha256))
                throw Reject("github-payload-digest-or-size");
            return new WindowsReleaseOffer(manifest.Version, newest.Id, payload.Id, manifest.Size, manifest.Sha256,
                verification, listedManifest.Id, manifest.Build);
        }
        catch (JsonException) { throw Reject("invalid-listing"); }
    }

    static ListedAsset? Asset(JsonElement release, string expected, int sizeLimit, bool requireDigest = false)
    {
        if (!release.TryGetProperty("assets", out var assets) || assets.ValueKind != JsonValueKind.Array ||
            assets.GetArrayLength() > 256) throw Reject("invalid-assets");
        ListedAsset? result = null;
        var ids = new HashSet<long>();
        foreach (var a in assets.EnumerateArray())
        {
            if (a.ValueKind != JsonValueKind.Object) throw Reject("invalid-asset");
            if (requireDigest && !ids.Add(Id(a))) throw Reject("duplicate-asset-id");
            if (Str(a, "name", 255) != expected) continue;
            if (result != null) throw Reject("duplicate-asset");
            if (Str(a, "state", 24) != "uploaded" ||
                !a.TryGetProperty("size", out var bytes) || bytes.ValueKind != JsonValueKind.Number ||
                !bytes.TryGetInt32(out int size) || size <= 0 || size > sizeLimit) throw Reject("invalid-asset-size");
            string? digest = null;
            if (a.TryGetProperty("digest", out var info) && info.ValueKind != JsonValueKind.Null)
            {
                string label = Str(a, "digest", 72);
                if (!label.StartsWith("sha256:", StringComparison.Ordinal) || !WindowsManifest.IsDigest(label[7..]))
                    throw Reject("invalid-github-digest");
                digest = label[7..];
            }
            if (requireDigest && digest == null) throw Reject("missing-github-digest");
            result = new ListedAsset(Id(a), size, digest);
        }
        return result;
    }

    static long Id(JsonElement node) => node.TryGetProperty("id", out var n) && n.ValueKind == JsonValueKind.Number &&
        n.TryGetInt64(out long id) && id > 0 ? id : throw Reject("invalid-id");

    static string Str(JsonElement node, string name, int max) =>
        node.TryGetProperty(name, out var item) && item.ValueKind == JsonValueKind.String && item.GetString() is { } s &&
        s.Length is > 0 && s.Length <= max ? s : throw Reject("invalid-json-field");

    static bool Bool(JsonElement node, string name) =>
        node.TryGetProperty(name, out var item) && item.ValueKind is JsonValueKind.True or JsonValueKind.False
            ? item.GetBoolean() : throw Reject("invalid-json-field");

    async Task<HttpResponseMessage> Send(Uri url, bool json, CancellationToken token)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, url);
        request.Headers.UserAgent.ParseAdd("BuferTURN-Windows/1.0");
        request.Headers.Accept.ParseAdd(json ? "application/vnd.github+json" : "application/octet-stream");
        if (url.IdnHost == "api.github.com") request.Headers.Add("X-GitHub-Api-Version", "2026-03-10");
        return await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token).ConfigureAwait(false);
    }

    async Task<HttpResponseMessage> OpenAsset(long id, CancellationToken token)
    {
        var source = new Uri(Api + "/releases/assets/" + id.ToString(CultureInfo.InvariantCulture));
        var response = await Send(source, json: false, token).ConfigureAwait(false);
        if (response.StatusCode == HttpStatusCode.OK) return response;
        bool redirect = response.StatusCode == HttpStatusCode.Found;
        string[] locations = response.Headers.NonValidated.TryGetValues("Location", out var values) ? [.. values] : [];
        response.Dispose();
        if (!redirect) throw Reject("asset-unavailable");
        Uri destination = RedirectTarget(locations);
        response = await Send(destination, json: false, token).ConfigureAwait(false);
        if (response.StatusCode == HttpStatusCode.OK) return response;
        response.Dispose();
        throw Reject("asset-unavailable");
    }

    static Uri RedirectTarget(string[] locations)
    {
        if (locations.Length != 1) throw Reject("unsafe-redirect");
        string text = locations[0];
        if (text.Length > 8192 || !text.StartsWith("https://", StringComparison.OrdinalIgnoreCase) ||
            text.Contains('\\') || text.Contains('#') || text.Any(char.IsControl)) throw Reject("unsafe-redirect");
        int slash = text.IndexOf('/', 8);
        int question = text.IndexOf('?');
        if (slash < 0 || (question >= 0 && question < slash)) throw Reject("unsafe-redirect");
        var path = text.AsSpan(slash, (question < 0 ? text.Length : question) - slash);
        if (path.Contains("//", StringComparison.Ordinal) || !Uri.TryCreate(text, UriKind.Absolute, out var destination) ||
            destination.Scheme != "https" || destination.IdnHost != Cdn || !destination.IsDefaultPort ||
            destination.UserInfo.Length != 0 || destination.Fragment.Length != 0 || destination.AbsolutePath == "/" ||
            !destination.IsWellFormedOriginalString()) throw Reject("unsafe-redirect");
        return destination;
    }

    static void RequireOk(HttpResponseMessage response)
    {
        if (response.StatusCode != HttpStatusCode.OK) throw Reject(response.StatusCode is HttpStatusCode.Forbidden or
            HttpStatusCode.TooManyRequests ? "github-rate-limit" : "github-unavailable");
    }

    public void Dispose() => http.Dispose();
    static UpdateRejected Reject(string reason) => WindowsManifest.Reject(reason);
}