using System.Net.ServerSentEvents;
using System.Runtime.CompilerServices;
using System.Text.Json;

namespace VideoLingo.Client;

/// <summary>One event of GET /events: snapshot, state, step, progress or log.</summary>
public sealed record ApiEvent(long Id, string Kind, JsonElement Data)
{
    public string? RunId => Data.TryGetProperty("run_id", out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;

    public string? GetString(string name) =>
        Data.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;

    public double GetDouble(string name) =>
        Data.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetDouble() : 0;

    public int GetInt(string name) =>
        Data.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : 0;

    public StatusInfo? AsSnapshot() => Kind == "snapshot" ? Data.Deserialize(ApiJsonContext.Default.StatusInfo) : null;
}

/// <summary>
/// Reads GET /events and reconnects with Last-Event-ID after a dropped connection, so no event
/// is lost (the server sends a snapshot when it no longer has them).
/// </summary>
public sealed class EventStream(HttpClient http)
{
    public long? LastId { get; private set; }

    public TimeSpan MaxRetryDelay { get; init; } = TimeSpan.FromSeconds(5);

    /// <summary>Raised with the error each time the connection fails; the stream retries by itself.</summary>
    public event Action<Exception>? ConnectionFailed;

    /// <summary>Forget the position, e.g. after the server was restarted: the next connection starts with a snapshot.</summary>
    public void Reset() => LastId = null;

    public async IAsyncEnumerable<ApiEvent> ReadAsync([EnumeratorCancellation] CancellationToken ct = default)
    {
        var delay = TimeSpan.FromMilliseconds(250);
        while (!ct.IsCancellationRequested)
        {
            HttpResponseMessage? response = null;
            Stream body;
            try
            {
                using var request = new HttpRequestMessage(HttpMethod.Get, "events");
                if (LastId is { } last)
                    request.Headers.Add("Last-Event-ID", last.ToString());
                response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, ct);
                if (!response.IsSuccessStatusCode)
                    throw await ApiException.FromResponseAsync(response, ct);
                body = await response.Content.ReadAsStreamAsync(ct);
            }
            catch (Exception ex) when (!ct.IsCancellationRequested)
            {
                response?.Dispose();
                ConnectionFailed?.Invoke(ex);
                await Task.Delay(delay, ct);
                delay = TimeSpan.FromTicks(Math.Min(delay.Ticks * 2, MaxRetryDelay.Ticks));
                continue;
            }

            using (response)
            {
                var parser = SseParser.Create(body, (_, data) => JsonDocument.Parse(data.ToArray()).RootElement.Clone());
                await using var items = parser.EnumerateAsync(ct).GetAsyncEnumerator(ct);
                while (true)
                {
                    bool more;
                    try
                    {
                        more = await items.MoveNextAsync();
                    }
                    catch (Exception ex) when (!ct.IsCancellationRequested)
                    {
                        ConnectionFailed?.Invoke(ex);
                        more = false;
                    }
                    if (!more)
                        break;
                    delay = TimeSpan.FromMilliseconds(250);
                    var item = items.Current;
                    var id = long.TryParse(parser.LastEventId, out var parsed) ? parsed : LastId ?? 0;
                    LastId = id;
                    yield return new ApiEvent(id, item.EventType, item.Data);
                }
            }
            if (!ct.IsCancellationRequested)
                await Task.Delay(delay, ct);
        }
    }
}
