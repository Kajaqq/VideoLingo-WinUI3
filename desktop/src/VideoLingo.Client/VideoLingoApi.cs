using System.Net.Http.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization.Metadata;

namespace VideoLingo.Client;

/// <summary>
/// Typed calls of the local VideoLingo API. The HttpClient must have the server as BaseAddress
/// and, when the server was started with a token, the Authorization header set.
/// </summary>
public sealed class VideoLingoApi(HttpClient http)
{
    public HttpClient Http { get; } = http;

    public static HttpClient CreateHttpClient(Uri baseAddress, string? token, HttpMessageHandler? handler = null)
    {
        var client = handler is null ? new HttpClient() : new HttpClient(handler);
        client.BaseAddress = baseAddress;
        client.Timeout = Timeout.InfiniteTimeSpan; // the event stream stays open; calls pass their own tokens
        if (!string.IsNullOrEmpty(token))
            client.DefaultRequestHeaders.Authorization = new("Bearer", token);
        return client;
    }

    // ------------
    // lifecycle and state
    // ------------

    public Task<HealthInfo> HealthAsync(CancellationToken ct = default) => GetAsync<HealthInfo>("health", ct);
    public Task ShutdownAsync(CancellationToken ct = default) => SendAsync(HttpMethod.Post, "shutdown", null, ct);
    public Task<StatusInfo> StatusAsync(CancellationToken ct = default) => GetAsync<StatusInfo>("status", ct);
    public Task<InputInfo> InputAsync(CancellationToken ct = default) => GetAsync<InputInfo>("input", ct);

    // ------------
    // operations
    // ------------

    public Task PrepareInputAsync(InputRequest request, CancellationToken ct = default) =>
        SendAsync(HttpMethod.Post, "input", request, ct);

    public Task RunAsync(RunRequest request, CancellationToken ct = default) =>
        SendAsync(HttpMethod.Post, "run", request, ct);

    /// <summary>The step labels a run of this stage would go through.</summary>
    public async Task<IReadOnlyList<string>> PlanAsync(string stage, bool dubbing = false, CancellationToken ct = default) =>
        (await GetAsync<StepList>($"plan?stage={Uri.EscapeDataString(stage)}&dubbing={(dubbing ? "true" : "false")}", ct)).Steps;

    public Task PauseAsync(CancellationToken ct = default) => SendAsync(HttpMethod.Post, "pause", null, ct);
    public Task ResumeAsync(CancellationToken ct = default) => SendAsync(HttpMethod.Post, "resume", null, ct);
    public Task StopAsync(CancellationToken ct = default) => SendAsync(HttpMethod.Post, "stop", null, ct);
    public Task ArchiveAsync(CancellationToken ct = default) => SendAsync(HttpMethod.Post, "archive", null, ct);

    public async Task<Stream> FileAsync(string name, CancellationToken ct = default)
    {
        var response = await Http.GetAsync($"files/{Uri.EscapeDataString(name)}", HttpCompletionOption.ResponseHeadersRead, ct);
        await EnsureSuccessAsync(response, ct);
        return await response.Content.ReadAsStreamAsync(ct);
    }

    // ------------
    // settings
    // ------------

    public Task<SettingsResponse> SettingsAsync(CancellationToken ct = default) => GetAsync<SettingsResponse>("settings", ct);

    public Task<SettingsResponse> PatchSettingsAsync(string version, IReadOnlyDictionary<string, JsonNode?> changes, CancellationToken ct = default) =>
        SendAsync<SettingsResponse>(HttpMethod.Patch, "settings", new SettingsPatch(version, changes), ct);

    public Task<SettingOptions> OptionsAsync(CancellationToken ct = default) => GetAsync<SettingOptions>("settings/options", ct);

    public Task<CheckLlmResult> CheckLlmAsync(CancellationToken ct = default) =>
        SendAsync<CheckLlmResult>(HttpMethod.Post, "settings/check-llm", null, ct);

    public async Task<IReadOnlyList<string>> LlmModelsAsync(CancellationToken ct = default) =>
        (await ModelListAsync(ct)).Models;

    /// <summary>Model names, plus price, context and JSON support for OpenRouter.</summary>
    public Task<ModelList> ModelListAsync(CancellationToken ct = default) => GetAsync<ModelList>("settings/llm-models", ct);

    public async Task<string?> DetectAzureRegionAsync(CancellationToken ct = default) =>
        (await SendAsync<RegionResult>(HttpMethod.Post, "settings/detect-azure-region", null, ct)).Region;

    // ------------
    // review checkpoints
    // ------------

    public Task<Terminology> TerminologyAsync(CancellationToken ct = default) => GetAsync<Terminology>("review/terminology", ct);

    public Task<Terminology> SaveTerminologyAsync(Terminology terminology, CancellationToken ct = default) =>
        SendAsync<Terminology>(HttpMethod.Put, "review/terminology", terminology, ct);

    public Task<TranslationRows> TranslationAsync(CancellationToken ct = default) => GetAsync<TranslationRows>("review/translation", ct);

    public Task<TranslationRows> SaveTranslationAsync(TranslationRows rows, CancellationToken ct = default) =>
        SendAsync<TranslationRows>(HttpMethod.Put, "review/translation", rows, ct);

    // ------------
    // plumbing
    // ------------

    internal sealed record StepList(List<string> Steps);
    internal sealed record RegionResult(string? Region);

    private static JsonTypeInfo<T> TypeInfo<T>() => (JsonTypeInfo<T>)ApiJsonContext.Default.GetTypeInfo(typeof(T))!;

    private async Task<T> GetAsync<T>(string path, CancellationToken ct)
    {
        using var response = await Http.GetAsync(path, ct);
        return await ReadAsync<T>(response, ct);
    }

    private async Task SendAsync(HttpMethod method, string path, object? body, CancellationToken ct)
    {
        using var response = await Http.SendAsync(Request(method, path, body), ct);
        await EnsureSuccessAsync(response, ct);
    }

    private async Task<T> SendAsync<T>(HttpMethod method, string path, object? body, CancellationToken ct)
    {
        using var response = await Http.SendAsync(Request(method, path, body), ct);
        return await ReadAsync<T>(response, ct);
    }

    private static HttpRequestMessage Request(HttpMethod method, string path, object? body)
    {
        var request = new HttpRequestMessage(method, path);
        if (body is not null)
            request.Content = JsonContent.Create(body, ApiJsonContext.Default.GetTypeInfo(body.GetType())!);
        return request;
    }

    private static async Task<T> ReadAsync<T>(HttpResponseMessage response, CancellationToken ct)
    {
        await EnsureSuccessAsync(response, ct);
        return await response.Content.ReadFromJsonAsync(TypeInfo<T>(), ct)
               ?? throw new ApiException(response.StatusCode, "Empty answer");
    }

    private static async Task EnsureSuccessAsync(HttpResponseMessage response, CancellationToken ct)
    {
        if (!response.IsSuccessStatusCode)
            throw await ApiException.FromResponseAsync(response, ct);
    }
}
