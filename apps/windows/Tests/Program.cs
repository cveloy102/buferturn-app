using System.Drawing;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using BuferTurn;

static partial class Program
{
    static int checks;
    static void Check(bool ok, string name)
    {
        if (!ok) throw new InvalidOperationException(name);
        ++checks;
    }

    static void Reject<T>(Action attempt, string name) where T : Exception
    {
        try { attempt(); }
        catch (T) { ++checks; return; }
        throw new InvalidOperationException(name);
    }

    static async Task<int> Main(string[] args)
    {
        if (args is ["--setup-legacy-cwd", var rc2Setup, var rc3Setup, var patchedSetup])
            return TestSetupLegacyWorkingDirectory(rc2Setup, rc3Setup, patchedSetup);
        if (args is [var mode, var oldSetup, var newSetup, var newPayload] && mode is "--setup-qa" or "--setup-qa-digest")
            return await TestSetup(oldSetup, newSetup, newPayload, githubDigest: mode == "--setup-qa-digest");
        if (args.Length != 1 && !(args.Length is 3 or 5 && args[1] == "--update-fixtures" &&
            (args.Length == 3 || args[3] == "--digest-fixtures")))
        {
            Console.Error.WriteLine("Expected path to protocol/vectors.json.");
            return 2;
        }
        using var doc = JsonDocument.Parse(await File.ReadAllBytesAsync(args[0]));
        var vectors = doc.RootElement;
        var code = vectors.GetProperty("pairingCode").GetString()!;
        var pairing = new Pairing("https://example.invalid/subpath/", code);
        Check(pairing.Bearer == vectors.GetProperty("token").GetString(), "auth token");
        var clips = new List<Clip>();
        foreach (var item in vectors.GetProperty("items").EnumerateArray())
        {
            var id = item.GetProperty("id").GetGuid();
            var encrypted = item.GetProperty("envelopeBase64").GetBytesFromBase64();
            var expected = new Clip((ClipType)item.GetProperty("kind").GetByte(),
                item.GetProperty("payloadBase64").GetBytesFromBase64());
            clips.Add(expected);
            Check(pairing.Decrypt(id, encrypted).SameContent(expected), "interop decrypt");
            Check(expected.Size == encrypted.Length, "wire size");
            var a = pairing.Encrypt(id, expected);
            var b = pairing.Encrypt(id, expected);
            Check(pairing.Decrypt(id, a).SameContent(expected), "round trip");
            Check(!a.SequenceEqual(b), "fresh nonce");
            Reject<CryptographicException>(() => pairing.Decrypt(Guid.NewGuid(), a), "AAD binds id");
            a[^1] ^= 128;
            Reject<CryptographicException>(() => pairing.Decrypt(id, a), "tamper");
        }
        foreach (var invalidUrl in new[] { "http://example.invalid", "https://a@b", "https://a?b", "https://a#b", "https://a/../b", "https://a/%2e/b", "", "/bad" })
            Reject<ArgumentException>(() => new Pairing(invalidUrl, code), "reject unsafe URL");
        Reject<ArgumentException>(() => new Pairing(pairing.Server, code + "="), "reject padded code");
        Reject<ArgumentException>(() => new Pairing(pairing.Server, code[..^1] + "9"), "reject noncanonical code");
        Reject<InvalidDataException>(() => Clip.FromText(""), "empty");
        Reject<InvalidDataException>(() => Clip.FromText("a\0b"), "NUL");
        Reject<DecoderFallbackException>(() => new Clip(ClipType.Text, [0xff]), "invalid UTF-8");
        Reject<InvalidDataException>(() => new Clip(ClipType.Png, [1]), "bad PNG");
        Reject<InvalidDataException>(() => Clip.CheckDimensions(16000, 16000), "pixel cap");
        Reject<InvalidDataException>(() => Clip.FromText(new string('f', Clip.Limit + 1)), "byte cap");
        foreach (var malformedServer in new[] { "https://a/%2E%2e/b", "https://a:0/", "https://a/%00", "https://a/\t", "https://a/" + code })
            Reject<ArgumentException>(() => Pairing.NormalizeServer(malformedServer), "reject unsafe server");
        Check(Pairing.NormalizeServer("https://[::1]:4321/bg/") == "https://[::1]:4321/bg", "IPv6 endpoint, prefix");
        Check(Pairing.ContainsCode("test " + code + "\n") && Pairing.ContainsCode("  ct1.") && !Pairing.ContainsCode("abc"), "detect embedded secret");
        TestWebLinks();
        TestPanel();
        TestContent(clips[1]);
        TestRetention();
        var v2Path = Path.Combine(Path.GetDirectoryName(Path.GetFullPath(args[0]))!, "pairing-v2.json");
        if (File.Exists(v2Path)) await TestV2Vectors(v2Path, vectors);
        var device = await TestActivation(pairing, clips[0]);
        await TestTransport(device, clips[0]);
        if (args.Length >= 3) { await TestWindowsUpdates(args[2]); await TestDigestUpdates(); }
        if (args.Length == 5) await TestDigestInterop(args[4]);
        Console.WriteLine($"BuferTURN .NET: {checks} offline checks passed.");
        var url = Environment.GetEnvironmentVariable("BUFERTEST_URL");
        var secret = Environment.GetEnvironmentVariable("BUFERTEST_CODE");
        if (url == null && secret == null) return 0;
        if (url == null || secret == null || !new Uri(url).IsLoopback)
            throw new InvalidOperationException("Integration tests require a local isolated relay.");
        await TestLive(new Pairing(url, secret), clips, Environment.GetEnvironmentVariable("BUFERTEST_BRIDGE") == "1");
        return 0;
    }

    static void TestWebLinks()
    {
        static string[] Extract(string text) => WebLinks.Extract(text).Select(x => x.Address).ToArray();
        var cases = new (string Text, string[] Expected)[]
        {
            ("Visit HTTPS://Example.COM/A?b=1&c=2#Mark", ["https://Example.COM/A?b=1&c=2#Mark"]),
            ("Ссылка: https://example.com/a?q=a%20b&x=2#mark.", ["https://example.com/a?q=a%20b&x=2#mark"]),
            ("(https://example.com/wiki/Foo_(bar)).", ["https://example.com/wiki/Foo_(bar)"]),
            ("<http://127.0.0.1:8080/x> [https://[2001:db8::1]:8080/a]!", ["http://127.0.0.1:8080/x", "https://[2001:db8::1]:8080/a"]),
            ("http://localhost:80/a\r\nhttps://xn--e1afmkfd.xn--p1ai/%D1%82", ["http://localhost:80/a", "https://xn--e1afmkfd.xn--p1ai/%D1%82"]),
            ("http://a.test/one http://a.test/one HTTP://a.test/two", ["http://a.test/one", "http://a.test/two"]),
            ("'HTTPS://a.test/one' \"https://b.test/two\"", ["https://a.test/one", "https://b.test/two"]),
            ("xhttps://a.test +https://b.test -https://c.test /https://d.test \\\\https://e.test %https://f.test", []),
            ("www.a.test ftp://a.test javascript:alert(1) file:///C:/Temp/a https:/a.test //a.test", []),
            ("https://a.test/\u0000evil", []),
            ("http://a.test/one\thttps://b.test/two", []),
            ("http://a.test/one\rhttps://b.test/two", []),
            ("http://a.test/one\u0085https://b.test/two", []),
            ("https://a.test/%0astuff http://a.test/%7F http://a.test/%5C http://a.test/%00 http://a.test/%f", []),
            ("https://evil@a.test/ https://user:pw@a.test http://u%40a.test https://@a.test/", []),
            ("https://a.test:0 https://a.test:65536 https://a.test: https://a.test:abc https://[::1]random", []),
            ("http://-a.test http://a-.test http://a..test https://a_b.invalid https://пример.рф http://0177.0.0.1", []),
            ("https://a.test/a\\b https://a.test/\u202Eexe https://a.test/\u00a0bad", []),
            ("https://a.test/"+new string('a', 2048), [])
        };
        for (int i = 0; i < cases.Length; i++)
            Check(Extract(cases[i].Text).SequenceEqual(cases[i].Expected), $"explicit web link fixture {i}");
        var nonCanonicalHosts = new[]
        {
            "0xc0.0.2.1", "0xc0000201", "0Xc0.0x0.0x2.1", "192.0.0X2.1",
            "192.0.2", "192.513", "3221225985", "0192.0.2.1", "192.00.2.1",
            "192.0.0.0255", "256.0.0.1", "0x100000000", "192.0.2.1.5", "0xc0.0.2.1."
        };
        foreach (var host in nonCanonicalHosts)
        {
            Check(Extract($"https://{host}/").Length == 0, $"noncanonical IPv4 not offered: {host}");
            Check(Extract($"HTTP://{host}:8080/a?b=1").Length == 0, $"noncanonical IPv4 with port not offered: {host}");
        }
        foreach (var (address, host) in new (string, string)[]
        {
            ("https://192.0.2.1/", "192.0.2.1"), ("http://0.0.0.0:65535/x", "0.0.0.0"),
            ("https://255.255.255.255/", "255.255.255.255"), ("https://[2001:db8::1]:9090/foo", "[2001:db8::1]"),
            ("https://192.0.2.1./", "192.0.2.1."),
            ("https://0xc0.0.2.1.example.org/", "0xc0.0.2.1.example.org"),
            ("https://0xz.example.org/", "0xz.example.org"), ("https://example.org", "example.org")
        })
        {
            var result = WebLinks.Extract(address);
            Check(result.Count == 1 && result[0].Address == address && result[0].Parsed.Host == host,
                $"canonical URI host preserved: {host}");
        }
        var many = string.Join(' ', Enumerable.Range(0, 12).Select(i => $"https://example.org/{i}"));
        var links = Extract(many);
        Check(links.Length == 8 && links.Last() == "https://example.org/7", "8 distinct ordered choices");
    }

    static void TestPanel()
    {
        var work = new Rectangle(-1920, -180, 1920, 1040);
        var size = new Size(400, 520);
        var first = PanelPlacement.At(new Point(-102, 863), work, size, 8);
        Check(first.Right == -8 && first.Bottom == 852, "secondary monitor bottom edge");
        Check(PanelPlacement.At(new Point(-950, -190), work, size, 8).Top == -172, "top taskbar");
        Check(PanelPlacement.At(new Point(-1921, 150), work, size, 8).Left == -1912, "left taskbar");
        Check(PanelPlacement.At(new Point(1, 150), work, size, 8).Right == -8, "right taskbar");
        foreach (int dpi in new[] { 96, 120, 144, 156, 192, 288 })
        {
            var preferred = new Size(400 * dpi / 96, 520 * dpi / 96);
            var areas = new[] { work, new(1600, 1400, 600, 450), new(-1280, -1420, 320, 480), new(-23, 45, 12, 8) };
            foreach (var area in areas)
            {
                var bounds = PanelPlacement.At(new Point(area.Right - 1, area.Bottom - 1), area, preferred, 8 * dpi / 96);
                Check(area.Contains(bounds) && bounds.Width > 0 && bounds.Height > 0, "clamp DPI or short screen");
            }
        }
    }

    static void TestContent(Clip png)
    {
        var text = Clip.FromText(new string('ш', 119) + "📋\tABc");
        Check(!text.Preview().Contains('�') && text.Matches("📋\tabC"), "valid UTF-8 preview");
        var many = Clip.FromText(new string('Q', 4094) + "Привет📋 Мир" + new string('я', 30_000));
        Check(many.Matches("еТ📋 ми") && many.Matches("QПРИВ") && !many.Matches("дом"), "streaming Cyrillic query");
        Check(Clip.FromText(new string('A', 4095) + "📋📋").Matches("A📋📋"), "split supplementary character");
        Check(png.Matches("png") && !png.Matches("текст"), "image filter");
        var malformed = png.Bytes.ToArray();
        malformed[33] = 127;
        Reject<InvalidDataException>(() => new Clip(ClipType.Png, malformed), "chunk bounds");
        var animation = png.Bytes.ToArray();
        "acTL"u8.CopyTo(animation.AsSpan(37));
        Reject<InvalidDataException>(() => new Clip(ClipType.Png, animation), "APNG");
        var truncated = png.Bytes[..^14].Concat(png.Bytes[^12..]).ToArray();
        Reject<InvalidDataException>(() => new Clip(ClipType.Png, truncated), "truncated data");
    }

    static void TestRetention()
    {
        var local = new History();
        var now = DateTimeOffset.UtcNow;
        for (int i = 0; i <= 50; ++i)
            local.Add(new(Guid.NewGuid(), now, Clip.FromText(i.ToString())), now);
        Check(local.Items.Count == 50 && local.Items[^1].Clip.ReadText() == "1", "count cap");
        local.Add(new(Guid.NewGuid(), now, Clip.FromText("1")), now);
        Check(local.Items.Count == 50 && local.Items[0].Clip.ReadText() == "1", "promote duplicate");
        Check(!local.Prune(now + TimeSpan.FromDays(6)), "not expired");
        Check(local.Prune(now + TimeSpan.FromDays(7)) && local.Items.Count == 0, "age cap");
        for (var i = 0; i < 5; ++i)
            local.Add(new(Guid.NewGuid(), now, Clip.FromText(new string((char)('a' + i), Clip.Limit))), now);
        Check(local.Items.Count == 4, "25 MiB includes envelope overhead");
        local.Remove(local.Items[0].Id);
        Check(local.Items.Count == 3, "local remove");
        local.Clear();
        Check(local.Items.Count == 0, "local clear");
    }

    static async Task TestV2Vectors(string path, JsonElement v1)
    {
        const string endpoint = "https://example.invalid/sync";
        using var v2 = JsonDocument.Parse(await File.ReadAllBytesAsync(path));
        string Get(string field) => v2.RootElement.GetProperty(field).GetString()!;
        var device = new Pairing(endpoint, Get("deviceCode"));
        Check(device.Bearer == Get("deviceBearer") && device.DeviceId == Get("deviceDigestHex")[..12],
            "v2 device vector");
        var invite = Get("invitationCode");
        var fingerprint = Convert.ToHexStringLower(SHA256.HashData(Encoding.ASCII.GetBytes(invite)));
        var activation = new Activation(endpoint, invite, new PendingDevice(device, fingerprint));
        using var relay = new Relay(device, new MockActivation(endpoint, Get("invitationBearer"), Get("deviceDigestHex")));
        await relay.ActivateAsync(activation, CancellationToken.None);
        foreach (var item in v1.GetProperty("items").EnumerateArray())
        {
            var clear = device.Decrypt(item.GetProperty("id").GetGuid(), item.GetProperty("envelopeBase64").GetBytesFromBase64());
            Check(clear.Bytes.SequenceEqual(item.GetProperty("payloadBase64").GetBytesFromBase64()), "v2 E opens v1 envelope");
        }
    }

    static async Task<Pairing> TestActivation(Pairing legacy, Clip clip)
    {
        static string B64(byte[] value) => Convert.ToBase64String(value).TrimEnd('=').Replace('+', '-').Replace('/', '_');
        var secret = Enumerable.Range(0, 32).Select(x => (byte)(255 - x)).ToArray();
        var invitation = $"ct2.{legacy.Code[4..]}.{B64(secret)}";
        var first = new Activation(legacy.Server, invitation);
        var retry = new Activation(legacy.Server, invitation, first.Pending);
        var fresh = new Activation(legacy.Server, invitation);
        var other = new Activation("https://other.invalid", invitation, first.Pending);
        var changed = new Activation(legacy.Server, invitation[..48] + B64(Enumerable.Repeat((byte)42, 32).ToArray()), first.Pending);
        Check(first.Device.Code == retry.Device.Code, "resume same invite with same D");
        Check(first.Device.Code != fresh.Device.Code && first.Device.Code != other.Device.Code &&
            first.Device.Code != changed.Device.Code, "fresh random D per device, server and invitation");
        Check(first.Device.IsDevice && first.Device.Code.StartsWith("dt2." + legacy.Code[4..] + "."), "device wire form");
        Check(first.Device.Bearer != fresh.Device.Bearer && first.Device.Bearer != legacy.Bearer, "separate auth");
        var id = Guid.NewGuid();
        var encrypted = first.Device.Encrypt(id, clip);
        Check(fresh.Device.Decrypt(id, encrypted).SameContent(clip) &&
            legacy.Decrypt(id, encrypted).SameContent(clip), "E remains compatible; device secrets differ");
        var rotated = new Activation(legacy.Server, $"ct2.{B64(secret)}.{legacy.Code[4..]}");
        Reject<AuthenticationTagMismatchException>(() => rotated.Device.Decrypt(id, encrypted), "new E cannot read old payload");
        foreach (var invalid in new[] { first.Device.Code, legacy.Code, invitation + "=", invitation[..^1] + "9",
            invitation[..46] + "9" + invitation[47..], invitation[..48] + legacy.Code[4..],
            invitation.Replace('.', '/'), "ct2.", "" })
            Reject<ArgumentException>(() => new Activation(legacy.Server, invalid), "invalid invitation");
        Reject<ArgumentException>(() => new Pairing(legacy.Server, invitation), "invite is not a device");
        var token = B64(SHA256.HashData([.. "clipturn/pair/v2:"u8, .. secret]));
        var deviceSecret = Convert.FromBase64String(first.Device.Code[48..].Replace('-', '+').Replace('_', '/') + "=");
        var auth = B64(SHA256.HashData([.. "clipturn/auth/v1:"u8, .. deviceSecret]));
        var digest = Convert.ToHexStringLower(SHA256.HashData(Encoding.ASCII.GetBytes(auth)));
        Check(first.Device.Bearer == auth && first.Device.DeviceId == digest[..12], "auth D and ID prefix");
        var handler = new MockActivation(legacy.Server, token, digest);
        using var relay = new Relay(first.Device, handler);
        await relay.ActivateAsync(first, CancellationToken.None);
        await relay.ActivateAsync(retry, CancellationToken.None);
        Check(handler.Calls == 2, "201 then idempotent 204");
        try { await relay.ActivateAsync(fresh, CancellationToken.None); throw new Exception("mismatch"); }
        catch (InvalidOperationException) { Check(handler.Calls == 2, "mismatched D never sent"); }
        foreach (var sensitive in new[] { first.Device.Code, invitation, legacy.Code })
        {
            var protectedClip = Clip.FromText("prefix " + sensitive + "\n");
            Check(protectedClip.ContainsCredential, "credential recognized");
            Reject<InvalidDataException>(() => new History().Add(Entry.New(protectedClip), DateTimeOffset.UtcNow),
                "credential not stored");
            try { await relay.SendAsync(protectedClip, CancellationToken.None); throw new Exception("secret sent"); }
            catch (InvalidDataException) { Check(handler.Calls == 2, "credential not sent"); }
        }
        return first.Device;
    }

    sealed class MockActivation(string server, string token, string digest) : HttpMessageHandler
    {
        public int Calls;
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken ct)
        {
            Check(req.Method == HttpMethod.Put && req.RequestUri!.AbsoluteUri == server + "/v1/device", "pair endpoint");
            Check(req.Headers.Authorization?.ToString() == "Bearer " + token, "pair auth");
            Check(req.Content?.Headers.ContentType?.MediaType == "application/octet-stream", "pair type");
            Check(await req.Content!.ReadAsStringAsync(ct) == digest, "pair body contains only digest");
            return new(++Calls == 1 ? HttpStatusCode.Created : HttpStatusCode.NoContent);
        }
    }

    static async Task TestTransport(Pairing pairing, Clip clip)
    {
        var handler = new MockRelay(pairing, clip);
        using var relay = new Relay(pairing, handler);
        var ct = CancellationToken.None;
        var id = await relay.SendAsync(clip, ct);
        await relay.ProbeAsync(ct);
        Check(handler.GetCount == 0, "connection validation uses metadata only");
        var current = await relay.RefreshAsync([], ct);
        Check(current.Length == 1 && current[0].Id == id && current[0].Clip.SameContent(clip), "HTTP round trip");
        _ = await relay.RefreshAsync(current, ct);
        Check(handler.GetCount == 1, "cache immutable records");
        await relay.DeleteAsync(id, ct);
        Check(handler.Deleted, "HTTP delete");
        handler.Redirect = true;
        try { await relay.RefreshAsync([], ct); throw new InvalidOperationException("redirect"); }
        catch (HttpRequestException e) when (e.StatusCode == HttpStatusCode.Redirect) { ++checks; }
        handler.Redirect = false;
        handler.Huge = true;
        try { await relay.RefreshAsync([], ct); throw new InvalidOperationException("oversized index"); }
        catch (InvalidDataException) { ++checks; }
        handler.Huge = false;
        try { await relay.SendAsync(Clip.FromText("secret " + pairing.Code), ct); throw new InvalidOperationException("code sent"); }
        catch (InvalidDataException) { ++checks; }

        var row = new { id, createdAt = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds(), size = clip.Size };
        var duplicate = JsonSerializer.Serialize(new { items = new[] { row, row } });
        var future = JsonSerializer.Serialize(new { items = new[] { new { id, createdAt = row.createdAt + 600000, size = 51 } } });
        var tooMany = JsonSerializer.Serialize(new { items = Enumerable.Repeat(row, 51) });
        foreach (var bad in new[] { "not JSON", "{}", "[]", "{\"items\":[]," + "\"items\":[]}",
            "{\"items\":[{\"id\":\"bad\"}]}", "{\"items\":null}", duplicate, future, tooMany })
        {
            handler.IndexOverride = bad;
            try { await relay.ProbeAsync(ct); throw new InvalidOperationException("invalid index accepted"); }
            catch (InvalidDataException e) { Check(!e.Message.Contains(bad), "reject malformed index, do not echo it"); }
        }
        handler.IndexOverride = null;
        handler.Status = HttpStatusCode.Unauthorized;
        try { await relay.ProbeAsync(ct); throw new InvalidOperationException("invalid code accepted"); }
        catch (HttpRequestException e) when (e.StatusCode == HttpStatusCode.Unauthorized) { ++checks; }
        handler.Status = HttpStatusCode.NotFound;
        Check((await relay.RefreshAsync([], ct)).Length == 0, "removed while refreshing");
        handler.Status = null;
        handler.Corrupt = true;
        try { await relay.RefreshAsync([], ct); throw new InvalidOperationException("tamper accepted"); }
        catch (AuthenticationTagMismatchException) { ++checks; }
        Check(current[0].Clip.SameContent(clip), "bad replacement leaves previous cache intact");
        try { await relay.ProbeAsync(new CancellationToken(true)); throw new InvalidOperationException("ignored cancellation"); }
        catch (OperationCanceledException) { ++checks; }
    }

    sealed class MockRelay(Pairing pair, Clip expected) : HttpMessageHandler
    {
        Guid id;
        byte[] bytes = [];
        readonly long createdAt = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
        public int GetCount;
        public bool Deleted;
        public bool Redirect;
        public bool Huge;
        public bool Corrupt;
        public string? IndexOverride;
        public HttpStatusCode? Status;

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken ct)
        {
            Check(req.Headers.Authorization?.ToString() == "Bearer " + pair.Bearer, "auth header");
            if (Redirect) return new(HttpStatusCode.Redirect);
            if (Huge) return new(HttpStatusCode.OK) { Content = new ByteArrayContent(new byte[32769]) };
            var path = req.RequestUri!.AbsoluteUri;
            var index = pair.Server + "/v1/clips";
            if (req.Method == HttpMethod.Put)
            {
                id = Guid.Parse(req.RequestUri.Segments[^1]);
                Check(id.ToString()[14] == '4' && path == $"{index}/{id:D}", "PUT path");
                Check(req.Content?.Headers.ContentType?.MediaType == "application/octet-stream", "PUT content type");
                bytes = await req.Content!.ReadAsByteArrayAsync(ct);
                Check(pair.Decrypt(id, bytes).SameContent(expected), "PUT encrypted");
                return new(HttpStatusCode.Created);
            }
            if (Status is { } status && (status != HttpStatusCode.NotFound || path != index)) return new(status);
            if (path == index)
            {
                if (IndexOverride != null) return new(HttpStatusCode.OK) { Content = new StringContent(IndexOverride) };
                var response = new { items = new[] { new { id, createdAt, size = bytes.Length } } };
                return new(HttpStatusCode.OK) { Content = new StringContent(JsonSerializer.Serialize(response)) };
            }
            Check(path == $"{index}/{id:D}", "GET/DELETE path");
            if (req.Method == HttpMethod.Delete)
            {
                Deleted = true;
                return new(HttpStatusCode.NoContent);
            }
            ++GetCount;
            var copy = bytes.ToArray();
            if (Corrupt) copy[^1] ^= 1;
            var binary = new ByteArrayContent(copy);
            binary.Headers.ContentType = new("application/octet-stream");
            return new(HttpStatusCode.OK) { Content = binary };
        }
    }

    static async Task TestLive(Pairing pairing, List<Clip> clips, bool bridge)
    {
        using var a = new Relay(pairing);
        var ct = CancellationToken.None;
        var invitation = Environment.GetEnvironmentVariable("BUFERTEST_INVITE")
            ?? throw new InvalidOperationException("Integration test requires a fresh localhost device invitation.");
        Check(pairing.IsDevice, "published relay fixture uses device credentials");
        var activation = new Activation(pairing.Server, invitation);
        using var b = new Relay(activation.Device);
        await b.ActivateAsync(activation, ct);
        await b.ActivateAsync(new Activation(pairing.Server, invitation, activation.Pending), ct);
        var reuse = new Activation(pairing.Server, invitation);
        using var other = new Relay(reuse.Device);
        try { await other.ActivateAsync(reuse, ct); throw new Exception("invite reused"); }
        catch (HttpRequestException e) when (e.StatusCode == HttpStatusCode.Unauthorized) { ++checks; }
        await b.ProbeAsync(ct);
        Console.WriteLine("BuferTURN .NET: HTTPS activation, retry with same D and one-time invite rejection passed.");
        await a.ProbeAsync(ct);
        var initial = await a.RefreshAsync([], ct);
        Check(initial.Length == (bridge ? clips.Count : 0), "initial snapshot");
        if (bridge)
            foreach (var clip in clips)
                Check(initial.Any(x => x.Clip.SameContent(clip)), "Linux to Windows payload");
        var ids = new List<Guid>();
        foreach (var clip in clips) ids.Add(await a.SendAsync(clip, ct));
        var all = await b.RefreshAsync([], ct);
        Check(all.Length == initial.Length + clips.Count, "live relay count");
        for (int i = 0; i < ids.Count; ++i)
            Check(all.Single(x => x.Id == ids[i]).Clip.SameContent(clips[i]), "live relay decrypt");
        if (bridge)
        {
            Console.WriteLine("BuferTURN .NET bridge: verified both peer clips, left two fresh .NET clips.");
            return;
        }
        foreach (var id in ids) await b.DeleteAsync(id, ct);
        Check((await a.RefreshAsync(all, ct)).Length == 0, "live relay cleared");
        Console.WriteLine("BuferTURN .NET: HTTPS text + PNG upload, read, decrypt and delete passed.");
    }
}
