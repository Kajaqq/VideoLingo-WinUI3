using System.Net;
using System.Text.Json;

namespace VideoLingo.Client;

/// <summary>An error answer of the local API, with the server's explanation (`detail`).</summary>
public sealed class ApiException(HttpStatusCode status, string detail)
    : Exception($"{(int)status}: {detail}")
{
    public HttpStatusCode Status { get; } = status;
    public string Detail { get; } = detail;

    public bool IsConflict => Status == HttpStatusCode.Conflict;

    public static async Task<ApiException> FromResponseAsync(HttpResponseMessage response, CancellationToken ct)
    {
        var body = await response.Content.ReadAsStringAsync(ct);
        return new ApiException(response.StatusCode, ReadDetail(body) ?? response.ReasonPhrase ?? "Request failed");
    }

    /// <summary>FastAPI sends {"detail": "text"}, or a list of validation errors with `msg` and `loc`.</summary>
    public static string? ReadDetail(string body)
    {
        try
        {
            using var doc = JsonDocument.Parse(body);
            if (!doc.RootElement.TryGetProperty("detail", out var detail))
                return null;
            if (detail.ValueKind == JsonValueKind.String)
                return detail.GetString();
            if (detail.ValueKind == JsonValueKind.Array)
            {
                var parts = detail.EnumerateArray().Select(item =>
                {
                    var msg = item.TryGetProperty("msg", out var m) ? m.GetString() : item.ToString();
                    if (item.TryGetProperty("loc", out var loc) && loc.ValueKind == JsonValueKind.Array)
                        return $"{string.Join(".", loc.EnumerateArray().Select(l => l.ToString()))}: {msg}";
                    return msg;
                });
                return string.Join("; ", parts);
            }
            return detail.ToString();
        }
        catch (JsonException)
        {
            return string.IsNullOrWhiteSpace(body) ? null : body;
        }
    }
}
