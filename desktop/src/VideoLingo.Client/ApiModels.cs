using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;

namespace VideoLingo.Client;

// ------------
// Shapes of the local API (api.py); JSON names are snake_case
// ------------

public static class ApiJson
{
    public static readonly JsonSerializerOptions Options = new(JsonSerializerDefaults.Web)
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull,
        TypeInfoResolver = ApiJsonContext.Default,
    };
}

// Source-generated (reflection-free) serialization of every API shape, so the app works with Native AOT
[JsonSourceGenerationOptions(JsonSerializerDefaults.Web,
    PropertyNamingPolicy = JsonKnownNamingPolicy.SnakeCaseLower,
    DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull)]
[JsonSerializable(typeof(HealthInfo))]
[JsonSerializable(typeof(StatusInfo))]
[JsonSerializable(typeof(InputInfo))]
[JsonSerializable(typeof(InputRequest))]
[JsonSerializable(typeof(RunRequest))]
[JsonSerializable(typeof(SettingsResponse))]
[JsonSerializable(typeof(SettingsPatch))]
[JsonSerializable(typeof(SettingOptions))]
[JsonSerializable(typeof(CheckLlmResult))]
[JsonSerializable(typeof(ModelList))]
[JsonSerializable(typeof(Terminology))]
[JsonSerializable(typeof(TranslationRows))]
[JsonSerializable(typeof(VideoLingoApi.StepList))]
[JsonSerializable(typeof(VideoLingoApi.RegionResult))]
internal sealed partial class ApiJsonContext : JsonSerializerContext;

public sealed record SettingsPatch(string Version, IReadOnlyDictionary<string, JsonNode?> Changes);

public static class TaskStates
{
    public const string Idle = "idle";
    public const string Running = "running";
    public const string Paused = "paused";
    public const string Stopping = "stopping";
    public const string Stopped = "stopped";
    public const string Completed = "completed";
    public const string Error = "error";
}

public sealed record HealthInfo(bool Ok, string? Version, int Api, string Root);

public sealed record StatusInfo(
    long Seq,
    string? RunId,
    string State,
    bool Active,
    string? Step,
    int StepIndex,
    int TotalSteps,
    double Progress,
    string? Detail,
    string? Error,
    string? PauseMessage,
    IReadOnlyList<string> Files,
    bool Transcribed,
    bool Subtitled,
    double? LlmCost = null);

public sealed record InputInfo(string? Kind, string? Media, string? Subtitles, string? Error);

public sealed record InputRequest(string Source, string? Subtitles = null, string Existing = "reject");

public sealed record RunRequest(string Stage, bool Dubbing = false, string? TargetLanguage = null, string? SourceLanguage = null);

public sealed record SettingsResponse(string Version, JsonObject Settings, Dictionary<string, bool> Secrets);

public sealed record LanguageOption(string Code, string Label);

public sealed record SettingOptions(
    IReadOnlyList<LanguageOption> RecognitionLanguages,
    Dictionary<string, List<string>> Enums,
    bool WhisperxInstalled,
    bool DemucsAvailable,
    IReadOnlyList<string> VideoFormats,
    IReadOnlyList<string> AudioFormats);

public sealed record CheckLlmResult(bool Ok, string? Error, OpenRouterCredits? Credits = null);

/// <summary>Usage and limit of an OpenRouter key, in USD; Limit is null for a key without a limit.</summary>
public sealed record OpenRouterCredits(double? Usage, double? Limit, double? LimitRemaining, bool? IsFreeTier);

/// <summary>An OpenRouter model: prices in USD per million tokens (null when unknown).</summary>
public sealed record ModelDetail(string Id, string Name, int? ContextLength, double? PromptPrice,
    double? CompletionPrice, bool Json, bool Reasoning);

public sealed record ModelList(List<string> Models, List<ModelDetail>? Details = null);

public sealed record Term(string Src, string Tgt, string Note);

public sealed record Terminology(string? Theme, List<Term> Terms);

public sealed record TranslationRow(string Source, string Translation);

public sealed record TranslationRows(List<TranslationRow> Rows);
