using System.Net;
using System.Net.Http.Headers;
using System.Text.Json;
using System.Text;

namespace BuferTurn;

public sealed class Relay : IDisposable
{
    readonly HttpClient http;
    readonly Pairing pairing;

    public Relay(Pairing pairing, HttpMessageHandler? testHandler = null)
    {
        this.pairing = pairing;
        http = new HttpClient(testHandler ?? new HttpClientHandler
        {
            AllowAutoRedirect = false,
            UseCookies = false
        })
        {
            BaseAddress = new Uri(pairing.Server + "/v1/clips/"),
            Timeout = Timeout.InfiniteTimeSpan
        };
    }

    public async Task ActivateAsync(Activation activation, CancellationToken cancel)
    {
        if (activation.Device.Server != pairing.Server || activation.Device.Code != pairing.Code)
            throw new InvalidOperationException("Устройство и приглашение не совпадают.");
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancel);
        timeout.CancelAfter(TimeSpan.FromSeconds(25));
        using var request = new HttpRequestMessage(HttpMethod.Put, pairing.Server + "/v1/device");
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", activation.InviteBearer);
        request.Content = new ByteArrayContent(Encoding.ASCII.GetBytes(Pairing.Digest(pairing.Bearer)));
        request.Content.Headers.ContentType = new MediaTypeHeaderValue("application/octet-stream");
        using var reply = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, timeout.Token)
            .ConfigureAwait(false);
        if (reply.StatusCode is not (HttpStatusCode.Created or HttpStatusCode.NoContent))
            throw new HttpRequestException("Ошибка подключения.", null, reply.StatusCode);
        cancel.ThrowIfCancellationRequested();
    }

    async Task<byte[]> Request(HttpMethod method, Guid? id, byte[]? body, int max,
        CancellationToken cancel)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancel);
        timeout.CancelAfter(TimeSpan.FromSeconds(25));
        var ct = timeout.Token;
        var path = id?.ToString("D") ?? pairing.Server + "/v1/clips";
        using var request = new HttpRequestMessage(method, path);
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", pairing.Bearer);
        if (body != null)
        {
            request.Content = new ByteArrayContent(body);
            request.Content.Headers.ContentType = new MediaTypeHeaderValue("application/octet-stream");
        }
        using var reply = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, ct)
            .ConfigureAwait(false);
        var valid = method == HttpMethod.Get ? reply.StatusCode == HttpStatusCode.OK
            : method == HttpMethod.Put ? reply.StatusCode is HttpStatusCode.Created or HttpStatusCode.NoContent
            : reply.StatusCode == HttpStatusCode.NoContent;
        if (!valid)
            throw new HttpRequestException("Ошибка сервера.", null, reply.StatusCode);
        if (max == 0) return [];
        if (reply.Content.Headers.ContentLength > max || reply.Content.Headers.ContentEncoding.Count > 0)
            throw new InvalidDataException();
        if (id != null && !string.Equals(reply.Content.Headers.ContentType?.MediaType,
            "application/octet-stream", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException();
        await reply.Content.LoadIntoBufferAsync(max, ct).ConfigureAwait(false);
        var result = await reply.Content.ReadAsByteArrayAsync(ct).ConfigureAwait(false);
        if (result.Length > max) throw new InvalidDataException();
        return result;
    }

    public async Task<Guid> SendAsync(Clip clip, CancellationToken ct)
    {
        // A new explicit action creates a new entry. No listener or automatic republishing.
        if (clip.ContainsCredential)
            throw new InvalidDataException("Запись с кодом подключения не отправлена.");
        var id = Guid.NewGuid();
        await Request(HttpMethod.Put, id, pairing.Encrypt(id, clip), 0, ct).ConfigureAwait(false);
        return id;
    }

    public Task DeleteAsync(Guid id, CancellationToken ct) => Request(HttpMethod.Delete, id, null, 0, ct);

    sealed record Descriptor(Guid Id, DateTimeOffset Created, int Size);

    static List<Descriptor> ReadIndex(byte[] data)
    {
        try
        {
            using var doc = JsonDocument.Parse(data, new JsonDocumentOptions { MaxDepth = 4, AllowDuplicateProperties = false });
            return ParseItems(doc.RootElement.GetProperty("items"));
        }
        catch (Exception ex) when (ex is JsonException or InvalidOperationException or KeyNotFoundException
            or FormatException or ArgumentOutOfRangeException)
        {
            // Do not expose server-provided JSON or errors to the UI.
            throw new InvalidDataException("Некорректный список записей.");
        }
    }

    static List<Descriptor> ParseItems(JsonElement items)
    {
        if (items.GetArrayLength() > History.CountLimit) throw new InvalidDataException();
        var ids = new HashSet<Guid>();
        var output = new List<Descriptor>();
        var total = 0;
        var now = DateTimeOffset.UtcNow;
        foreach (var item in items.EnumerateArray())
        {
            var idText = item.GetProperty("id").GetString();
            if (!Guid.TryParseExact(idText, "D", out var id) || idText != id.ToString("D")
                || idText[14] != '4' || !"89ab".Contains(idText[19]) || !ids.Add(id))
                throw new InvalidDataException();
            var size = item.GetProperty("size").GetInt32();
            if (size is <= Clip.Overhead or > Clip.Limit + Clip.Overhead
                || (total += size) > History.BytesLimit)
                throw new InvalidDataException();
            var created = DateTimeOffset.FromUnixTimeMilliseconds(item.GetProperty("createdAt").GetInt64());
            if (created > now + TimeSpan.FromMinutes(5)) throw new InvalidDataException();
            if (created > now - History.AgeLimit) output.Add(new(id, created, size));
        }
        return output;
    }

    // Check access and schema before replacing a working connection. No content is fetched.
    public async Task ProbeAsync(CancellationToken ct)
    {
        _ = ReadIndex(await Request(HttpMethod.Get, null, null, 32 * 1024, ct).ConfigureAwait(false));
        ct.ThrowIfCancellationRequested();
    }

    public async Task<Entry[]> RefreshAsync(IReadOnlyCollection<Entry> previous, CancellationToken ct)
    {
        var index = ReadIndex(await Request(HttpMethod.Get, null, null, 32 * 1024, ct).ConfigureAwait(false));
        using var slots = new SemaphoreSlim(4);
        var cache = previous.ToDictionary(item => item.Id);

        async Task<Entry?> GetAsync(Descriptor info)
        {
            if (cache.TryGetValue(info.Id, out var item) &&
                item.Created == info.Created && item.Clip.Size == info.Size)
                return item; // UUIDs are immutable on this relay.
            await slots.WaitAsync(ct).ConfigureAwait(false);
            try
            {
                var bytes = await Request(HttpMethod.Get, info.Id, null, info.Size, ct).ConfigureAwait(false);
                if (bytes.Length != info.Size) throw new InvalidDataException();
                var clip = pairing.Decrypt(info.Id, bytes);
                return clip.ContainsCredential ? null : new Entry(info.Id, info.Created, clip);
            }
            catch (HttpRequestException e) when (e.StatusCode == HttpStatusCode.NotFound)
            {
                return null; // Deleted by another client while refreshing.
            }
            finally { slots.Release(); }
        }

        var rows = await Task.WhenAll(index.Select(GetAsync)).ConfigureAwait(false);
        ct.ThrowIfCancellationRequested();
        return rows.OfType<Entry>().ToArray();
    }

    public void Dispose() => http.Dispose();
}
