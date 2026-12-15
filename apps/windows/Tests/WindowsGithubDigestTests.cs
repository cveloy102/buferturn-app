using System.Buffers.Binary;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using BuferTurn.Updates;

static partial class Program
{
    static string FixtureAsset(string version, byte[] payload, long id = 1022,
        string state = "uploaded", string? digest = "", string? name = null, int? size = null) =>
        JsonSerializer.Serialize(new
        {
            id,
            name = name ?? WindowsManifest.InstallerName(ReleaseVersion.Parse(version)),
            state,
            size = size ?? payload.Length,
            digest = digest == "" ? "sha256:" + Convert.ToHexStringLower(SHA256.HashData(payload)) : digest,
            url = "https://example.invalid/untrusted-origin",
            browser_download_url = "https://example.invalid/untrusted-browser-origin"
        });

    static string FixtureRelease(string version, long id, string assets = "", bool draft = false,
        bool? prerelease = null) =>
        JsonSerializer.Serialize(new
        {
            id,
            tag_name = "v" + version,
            draft,
            prerelease = prerelease ?? (ReleaseVersion.Parse(version).Channel != "stable"),
            assets = JsonSerializer.Deserialize<JsonElement>("[" + assets + "]")
        });

    static async Task TestDigestUpdates()
    {
        const string previous = "1.0.0-rc.2", next = "1.0.0-rc.3", newest = "1.0.0-rc.4";
        const long releaseId = 1020;
        byte[] stub = Encoding.ASCII.GetBytes("Inert Windows GitHub digest fixture; not executable.\n");
        string validAsset = FixtureAsset(next, stub);
        string good = "[" + FixtureRelease(next, releaseId, validAsset) + "]";
        byte[] arm64 = new byte[256];
        "MZ"u8.CopyTo(arm64);
        BinaryPrimitives.WriteInt32LittleEndian(arm64.AsSpan(60), 128);
        "PE\0\0"u8.CopyTo(arm64.AsSpan(128));
        BinaryPrimitives.WriteUInt16LittleEndian(arm64.AsSpan(132), 0xAA64);

        using var transport = new WindowsGithubFixture { Payload = stub, Listing = good };
        ReleaseVersion installed = ReleaseVersion.Parse(previous);
        using var client = new WindowsReleaseClient(installed, 9902, WindowsUpdateVerification.GitHubDigest,
            testTransport: transport);
        Reject<UpdateRejected>(() => new WindowsReleaseClient(installed, 9902, WindowsUpdateVerification.GitHubDigest,
            pinnedSpki: "should-not-be-consumed"), "digest cannot take an RSA fallback pin");
        var offer = await client.CheckAsync() ?? throw new InvalidOperationException("Digest-only offer missing.");
        Check(offer.Version.Value == next && offer.Size == stub.Length && offer.InstallerName.EndsWith("-windows-x64-setup.exe"),
            "digest-only selected valid installer metadata");
        Check(transport.Paths.SequenceEqual(["api.github.com/repos/cveloy102/buferturn-app/releases"]) && !transport.Leak,
            "before confirmation, no asset/manifest download and no credential or metadata URL");

        string root = Path.Combine(Path.GetTempPath(), "BuferTURN-digest-fixture-" + Guid.NewGuid().ToString("N"));
        async Task Bad(string listing, string reason)
        {
            transport.Listing = listing;
            await RejectUpdate(() => client.CheckAsync(), reason);
        }
        string Offer(string asset) => "[" + FixtureRelease(next, releaseId, asset) + "]";
        await Bad(Offer(FixtureAsset(next, stub, digest: null)), "missing-github-digest");
        await Bad(Offer(FixtureAsset(next, stub, digest: "sha256:" + new string('F', 64))), "invalid-github-digest");
        await Bad(Offer(FixtureAsset(next, stub, digest: "sha512:" + new string('a', 64))), "invalid-github-digest");
        await Bad(Offer(FixtureAsset(next, stub, state: "new")), "invalid-asset-size");
        await Bad(Offer(FixtureAsset(next, stub, id: 0)), "invalid-id");
        await Bad(Offer(FixtureAsset(next, stub, size: 0)), "invalid-asset-size");
        await Bad(Offer(FixtureAsset(next, stub, size: WindowsManifest.MaxPayload + 1)), "invalid-asset-size");
        await Bad(Offer(validAsset + "," + FixtureAsset(next, stub, id: 1010)), "duplicate-asset");
        await Bad(Offer(validAsset + "," + FixtureAsset(next, stub, name: "notes.txt")), "duplicate-asset-id");
        await Bad(Offer(validAsset.Replace("\"state\":", "\"state\":\"uploaded\",\"state\":")), "invalid-listing");
        await Bad("[" + FixtureRelease(next, releaseId, validAsset) + "," + FixtureRelease(next, releaseId + 1, validAsset) + "]",
            "duplicate-tag");
        await Bad("[" + FixtureRelease(next, releaseId, validAsset) + "," + FixtureRelease(newest, releaseId) + "]",
            "duplicate-release-id");
        await Bad("[" + FixtureRelease(next, releaseId, validAsset, prerelease: false) + "]", "prerelease-mismatch");
        await Bad("[" + FixtureRelease(next, releaseId, validAsset) + "," + FixtureRelease(newest, 1030,
            FixtureAsset(newest, stub, name: "BuferTURN-1.0.0-rc.4-linux-amd64.deb")) + "]", "incomplete-release");
        await Bad(Offer(FixtureAsset(next, stub, name: WindowsManifest.ManifestName)), "incomplete-release");
        transport.Listing = "[" + FixtureRelease(next, releaseId, validAsset) + "," +
            FixtureRelease(newest, 1030, draft: true) + "," + FixtureRelease("2.0.0-qa.1", 1031) + "]";
        Check((await client.CheckAsync())?.Version.Value == next, "ignore drafts and unrelated channels");
        transport.Listing = "[" + FixtureRelease(previous, 1010, FixtureAsset(previous, stub)) + "]";
        Check(await client.CheckAsync() == null, "same version is not an update");
        transport.Listing = good;
        transport.ListStatus = HttpStatusCode.Redirect;
        await RejectUpdate(() => client.CheckAsync(), "github-unavailable");
        transport.ListStatus = HttpStatusCode.OK;
        using (var rsa = RSA.Create(3072))
        using (var signedOnly = new WindowsReleaseClient(installed, 9902, Convert.ToBase64String(rsa.ExportSubjectPublicKeyInfo()),
            new WindowsGithubFixture { Listing = good }))
            await RejectUpdate(() => signedOnly.CheckAsync(), "incomplete-release");

        transport.Listing = Offer(FixtureAsset(next, stub, id: 1023));
        await RejectUpdate(() => client.StageAsync(offer, root), "offer-changed");
        transport.Listing = "[" + FixtureRelease(next, 1029, validAsset) + "]";
        await RejectUpdate(() => client.StageAsync(offer, root), "offer-changed");
        transport.Listing = Offer(FixtureAsset(next, stub, size: stub.Length + 1));
        await RejectUpdate(() => client.StageAsync(offer, root), "offer-changed");
        Check(transport.Paths.All(path => !path.Contains("/assets/", StringComparison.Ordinal)),
            "metadata changes rejected before downloading any asset");

        transport.Listing = good;
        transport.Redirect = "http://release-assets.githubusercontent.com/unsafe";
        await RejectUpdate(() => client.StageAsync(offer, root), "unsafe-redirect");
        transport.Redirect = "https://release-assets.githubusercontent.com.attacker.invalid/unsafe";
        await RejectUpdate(() => client.StageAsync(offer, root), "unsafe-redirect");
        transport.Redirect = "https://release-assets.githubusercontent.com/release/v3";
        transport.RedirectAgain = true;
        await RejectUpdate(() => client.StageAsync(offer, root), "asset-unavailable");
        transport.RedirectAgain = false;
        transport.Payload = [.. stub];
        transport.Payload[0] ^= 1;
        await RejectUpdate(() => client.StageAsync(offer, root), "payload-content");
        transport.Payload = stub[..^1];
        transport.PayloadLength = stub.Length;
        await RejectUpdate(() => client.StageAsync(offer, root), "payload-content");
        transport.PayloadLength = null;
        transport.Payload = stub;
        using (var cancel = new CancellationTokenSource())
        {
            try
            {
                await client.StageAsync(offer, root, new SyncProgress(_ => cancel.Cancel()), cancel.Token);
                throw new InvalidOperationException("Expected cancelled digest download.");
            }
            catch (OperationCanceledException) { Check(true, "user cancellation during download"); }
        }
        await RejectUpdate(() => client.StageAsync(offer, root), "invalid-program-format");
        transport.Listing = Offer(FixtureAsset(next, arm64));
        transport.Payload = arm64;
        var wrongMachine = (await client.CheckAsync())!;
        await RejectUpdate(() => client.StageAsync(wrongMachine, root), "wrong-program-architecture");
        Check(!transport.Leak && transport.Paths.All(p => p.StartsWith("api.github.com/", StringComparison.Ordinal) ||
            p.StartsWith("release-assets.githubusercontent.com/", StringComparison.Ordinal)),
            "anonymous requests only to built-in GitHub origins");
        Check(Directory.Exists(root) && !Directory.EnumerateFileSystemEntries(root).Any(),
            "partial, cancelled and invalid files leave no exe");
        Directory.Delete(root);

    }

    static async Task TestDigestInterop(string fixtureRoot)
    {
        using var mock = new WindowsGithubFixture
        {
            PayloadId = 14902,
            Listing = File.ReadAllText(Path.Combine(fixtureRoot, "releases.json")),
            Payload = File.ReadAllBytes(Path.Combine(fixtureRoot, "windows.txt"))
        };
        using var client = new WindowsReleaseClient(ReleaseVersion.Parse("1.0.0-rc.2"), 9902,
            WindowsUpdateVerification.GitHubDigest, testTransport: mock);
        var offered = (await client.CheckAsync()) ?? throw new InvalidOperationException("Interop offer missing.");
        Check(offered.Version.Value == "1.0.0-rc.3" && offered.Size == 77 &&
            offered.Sha256 == "63758560c5062423730d39818ffcba3d41206897439424ade2fa45565a3a1c2e",
            "independent Windows digest selection vector");
        string root = Path.Combine(Path.GetTempPath(), "BuferTURN-digest-interop-" + Guid.NewGuid().ToString("N"));
        await RejectUpdate(() => client.StageAsync(offered, root), "invalid-program-format");
        Check(mock.Paths.Contains("api.github.com/repos/cveloy102/buferturn-app/releases/assets/14902") &&
            !mock.Leak && !Directory.EnumerateFileSystemEntries(root).Any(),
            "independent fixture bytes match the selected digest but remain inert");
        Directory.Delete(root);
    }
}
