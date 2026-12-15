using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using BuferTurn.Updates;

static partial class Program
{
    sealed class WindowsGithubFixture : HttpMessageHandler
    {
        public readonly List<string> Paths = [];
        public byte[] Manifest = [], Payload = [];
        public int PayloadId = 1022;
        public string Listing = "[]";
        public HttpStatusCode ListStatus = HttpStatusCode.OK;
        public string? Redirect;
        public int? PayloadLength;
        public bool Leak;
        public bool RedirectAgain;
        public bool DuplicateLocation;
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            var url = request.RequestUri!;
            Leak |= request.Headers.Authorization != null || request.Headers.Contains("Cookie") ||
                request.Method != HttpMethod.Get;
            if (url.Host != "api.github.com") Leak |= request.Headers.Contains("X-GitHub-Api-Version");
            Paths.Add(url.Host + url.AbsolutePath);
            HttpResponseMessage Response(HttpStatusCode code, byte[] bytes) => new(code) { Content = new ByteArrayContent(bytes) };
            HttpResponseMessage RedirectTo(string address)
            {
                var r = new HttpResponseMessage(HttpStatusCode.Redirect);
                _ = r.Headers.TryAddWithoutValidation("Location", address);
                if (DuplicateLocation) _ = r.Headers.TryAddWithoutValidation("Location", "https://release-assets.githubusercontent.com/second");
                return r;
            }
            if (url.AbsolutePath.EndsWith("/releases", StringComparison.Ordinal))
                return Task.FromResult(Response(ListStatus, Encoding.UTF8.GetBytes(Listing)));
            if (url.AbsolutePath.EndsWith("/assets/1021", StringComparison.Ordinal))
                return Task.FromResult(Response(HttpStatusCode.OK, Manifest));
            if (url.AbsolutePath.EndsWith("/assets/" + PayloadId.ToString(System.Globalization.CultureInfo.InvariantCulture), StringComparison.Ordinal) && Redirect != null)
                return Task.FromResult(RedirectTo(Redirect));
            if (url.Host == "release-assets.githubusercontent.com" && RedirectAgain)
                return Task.FromResult(RedirectTo("https://release-assets.githubusercontent.com/another"));
            if (url.AbsolutePath.EndsWith("/assets/" + PayloadId.ToString(System.Globalization.CultureInfo.InvariantCulture), StringComparison.Ordinal) || url.Host == "release-assets.githubusercontent.com")
            {
                var response = Response(HttpStatusCode.OK, Payload);
                if (PayloadLength is int length) response.Content.Headers.ContentLength = length;
                return Task.FromResult(response);
            }
            return Task.FromResult(Response(HttpStatusCode.NotFound, [1]));
        }
    }

    static async Task RejectUpdate(Func<Task> action, string reason)
    {
        try { await action(); }
        catch (UpdateRejected rejected) { Check(rejected.Reason == reason, "safe update error code"); return; }
        throw new InvalidOperationException("Expected update rejection: " + reason);
    }

    static async Task TestWindowsUpdates(string fixtureRoot)
    {
        byte[] wire = File.ReadAllBytes(Path.Combine(fixtureRoot, "windows", "manifest.txt"));
        byte[] payload = File.ReadAllBytes(Path.Combine(fixtureRoot, "windows", "payload.txt"));
        string listing = File.ReadAllText(Path.Combine(fixtureRoot, "windows", "releases.json"));
        string key = File.ReadAllText(Path.Combine(fixtureRoot, "fixture-key.spki.b64")).TrimEnd('\n');
        Check(Convert.ToHexStringLower(SHA256.HashData(wire)) == "c42ca5601df08776a37d3f02a3874cfebcbea56bfe1393d083f8969d0288f9ef",
            "pinned independent fixture");
        var manifest = WindowsManifest.Verify(wire, key, "v1.0.0-feed.qa.5");
        Check(manifest.Version.Value == "1.0.0-feed.qa.5" && manifest.Build == 5 && manifest.Size == payload.Length,
            "valid independent signed Windows manifest");
        Reject<UpdateRejected>(() => WindowsManifest.Verify(wire, key, "v1.0.0-feed.qa.6"), "manifest binds tag");
        byte[] corruptSignature = [.. wire];
        corruptSignature[^3] = corruptSignature[^3] == 'A' ? (byte)'B' : (byte)'A';
        Reject<UpdateRejected>(() => WindowsManifest.Verify(corruptSignature, key, "v1.0.0-feed.qa.5"), "signature rejected");
        Reject<UpdateRejected>(() => WindowsManifest.Verify(Encoding.ASCII.GetBytes(Encoding.ASCII.GetString(wire).Replace("\n", "\r\n")),
            key, "v1.0.0-feed.qa.5"), "CRLF rejected");
        Reject<UpdateRejected>(() => WindowsManifest.Verify([0xEF, 0xBB, 0xBF, .. wire], key, "v1.0.0-feed.qa.5"), "BOM rejected");
        foreach (var (before, after) in new[] { ("size=89", "size=089"), ("platform=windows", "platform=linux"),
            ("arch=x64","arch=arm64"), ("channel=qa","channel=rc"), ("repo=cveloy102/buferturn-app","repo=other/product") })
            Reject<UpdateRejected>(() => WindowsManifest.Verify(Encoding.ASCII.GetBytes(Encoding.ASCII.GetString(wire).Replace(before, after)),
                key, "v1.0.0-feed.qa.5"), "strict signed wire");
        using (var testKey = RSA.Create(3072))
        {
            var unsigned = Encoding.ASCII.GetString(wire).Split("signature=", 2)[0];
            var testPin = Convert.ToBase64String(testKey.ExportSubjectPublicKeyInfo());
            byte[] Sign(string body) => Encoding.ASCII.GetBytes(body + "signature=" +
                Convert.ToBase64String(testKey.SignData(Encoding.ASCII.GetBytes(body),
                    HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1)) + "\n");
            Check(WindowsManifest.Verify(Sign(unsigned), testPin, "v1.0.0-feed.qa.5").Build == 5,
                "new slug accepts a valid signed manifest");
            var retired = unsigned.Replace("repo=cveloy102/buferturn-app\n", "repo=cveloy102/buferturn\n");
            Reject<UpdateRejected>(() => WindowsManifest.Verify(Sign(retired), testPin, "v1.0.0-feed.qa.5"),
                "old private slug rejected even with an otherwise valid trusted signature");
        }
        using var wrong = RSA.Create(2048);
        Reject<UpdateRejected>(() => WindowsManifest.Verify(wire, Convert.ToBase64String(wrong.ExportSubjectPublicKeyInfo()),
            "v1.0.0-feed.qa.5"), "wrong RSA size rejected");
        var qa = ReleaseVersion.Parse("1.0.0-feed.qa.4");
        Check(qa.CanUpdateTo(manifest.Version, 4, 5), "allowed QA series");
        Check(!qa.CanUpdateTo(manifest.Version, 5, 5), "build no downgrade");
        Check(!manifest.Version.CanUpdateTo(qa, 4, 5), "version no downgrade");
        Check(!qa.Compatible(ReleaseVersion.Parse("1.0.0")) && !qa.Compatible(ReleaseVersion.Parse("1.0.0-qa.6")), "no QA channel switch");
        Check(ReleaseVersion.Parse("1.0.0-rc.1").CanUpdateTo(ReleaseVersion.Parse("1.0.0"), 1, 2), "RC to stable");
        Check(!ReleaseVersion.Parse("1.0.0-rc.1-feed.qa.1").Compatible(ReleaseVersion.Parse("1.0.0-rc.2-feed.qa.2")), "legacy train bound");
        foreach (string bad in new[] { "1.0.0+extra", "1.0.0-qa.01", "2147483648.0.0", "1.0.0-rc.2147483648", "1.0.0rc.2" })
            Check(!ReleaseVersion.TryParse(bad, out _), "reject noncanonical version");

        WindowsGithubFixture Source() => new() { Manifest = wire, Listing = listing, Payload = payload };
        string stageRoot = Path.Combine(Path.GetTempPath(), "BuferTURN-update-test-" + Guid.NewGuid().ToString("N"));
        using (var mock = Source())
        using (var client = new WindowsReleaseClient(qa, 4, key, mock))
        {
            var offer = await client.CheckAsync() ?? throw new InvalidOperationException("Missing valid test offer");
            Check(mock.Paths.Contains("api.github.com/repos/" + WindowsManifest.Repository + "/releases"),
                "anonymous release discovery targets only the approved repo");
            mock.Redirect = "https://release-assets.githubusercontent.com/test-fixture";
            var staged = await client.StageAsync(offer, stageRoot, internetZone: false);
            int launched = 0;
            Check(File.ReadAllBytes(staged.Path).SequenceEqual(payload), "known inert fixture integrity");
            Reject<UpdateRejected>(() => staged.WithVerifiedInstaller(file =>
            {
                Check(File.ReadAllBytes(file).SequenceEqual(payload), "only known inert fixture is handed off");
                launched++;
            }), "authentic fixture is not an executable");
            Check(launched == 0 && !mock.Leak && mock.Paths.Contains("release-assets.githubusercontent.com/test-fixture"),
                "single verified anonymous redirected staged handoff");
            File.WriteAllText(staged.Path, "tampered fixture");
            Reject<UpdateRejected>(() => staged.WithVerifiedInstaller(_ => launched++), "post-stage tamper");
            Check(launched == 0, "no callback on tamper");
            File.Delete(staged.Path);
            Directory.Delete(Path.GetDirectoryName(staged.Path)!);
        }
        using (var mock = Source())
        using (var client = new WindowsReleaseClient(qa, 4, key, mock))
        {
            var offer = (await client.CheckAsync())!;
            mock.Redirect = "https://example.org/not-an-allowed-cdn";
            await RejectUpdate(() => client.StageAsync(offer, stageRoot, internetZone: false), "unsafe-redirect");
            Check(mock.Paths.All(x => !x.StartsWith("example.org", StringComparison.Ordinal)), "no request to unsafe redirect");
            foreach (var wrongLocation in new[]
            {
                "https://release-assets.githubusercontent.com//double",
                "https://release-assets.githubusercontent.com/path\\other",
                "https://someone@release-assets.githubusercontent.com/path",
                "https://release-assets.githubusercontent.com/fragment#x",
                "https://release-assets.githubusercontent.com:444/path",
                "https://release-assets.githubusercontent.com/lookalike/" + new string('x', 9000)
            })
            {
                mock.Redirect = wrongLocation;
                await RejectUpdate(() => client.StageAsync(offer, stageRoot, internetZone: false), "unsafe-redirect");
            }
            mock.Redirect = "https://release-assets.githubusercontent.com/synthetic";
            mock.DuplicateLocation = true;
            await RejectUpdate(() => client.StageAsync(offer, stageRoot, internetZone: false), "unsafe-redirect");
            mock.DuplicateLocation = false;
            mock.RedirectAgain = true;
            await RejectUpdate(() => client.StageAsync(offer, stageRoot, internetZone: false), "asset-unavailable");
            mock.Redirect = null;
            mock.PayloadLength = payload.Length + 1;
            await RejectUpdate(() => client.StageAsync(offer, stageRoot, internetZone: false), "content-length");
            mock.PayloadLength = null;
            mock.Payload = Enumerable.Repeat((byte)'X', payload.Length).ToArray();
            await RejectUpdate(() => client.StageAsync(offer, stageRoot, internetZone: false), "payload-content");
            mock.Payload = payload;
            mock.Listing = "[]";
            await RejectUpdate(() => client.StageAsync(offer, stageRoot, internetZone: false), "offer-changed");
        }
        using (var mock = Source())
        using (var client = new WindowsReleaseClient(qa, 4, key, mock))
        {
            string release = listing.Trim()[1..^1].Trim();
            mock.Listing = "[" + release + "," + release + "]";
            await RejectUpdate(() => client.CheckAsync(), "duplicate-tag");
            mock.Listing = listing.Replace("BuferTURN-1.0.0-feed.qa.5-windows-x64-setup.exe", "not-the-installer.exe");
            await RejectUpdate(() => client.CheckAsync(), "incomplete-release");
            mock.Listing = listing.Replace("\"draft\": false", "\"draft\": true, \"draft\": false");
            await RejectUpdate(() => client.CheckAsync(), "invalid-listing");
            var incomplete = """{"id":1030,"tag_name":"v1.0.0-feed.qa.6","draft":false,"prerelease":true,"assets":[{"id":1032,"state":"uploaded","name":"BuferTURN-1.0.0-feed.qa.6-windows-x64-setup.exe","size":89}]}""";
            mock.Listing = "[" + release + "," + incomplete + "]";
            await RejectUpdate(() => client.CheckAsync(), "incomplete-release");
            mock.Listing = listing;
            mock.Manifest = corruptSignature;
            await RejectUpdate(() => client.CheckAsync(), "github-manifest-digest");
        }
        if (Directory.Exists(stageRoot)) Directory.Delete(stageRoot); // Exact generated empty test directory.
    }
}