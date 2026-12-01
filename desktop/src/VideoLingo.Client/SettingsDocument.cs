using System.Text.Json.Nodes;

namespace VideoLingo.Client;

/// <summary>
/// The settings of GET /settings with change tracking by dotted key, so that a save sends only
/// what the user changed, together with the version it was read at.
/// </summary>
public sealed class SettingsDocument
{
    private JsonObject _settings = new();
    private readonly Dictionary<string, JsonNode?> _changes = new();

    public string Version { get; private set; } = "";
    public IReadOnlyDictionary<string, bool> Secrets { get; private set; } = new Dictionary<string, bool>();
    public IReadOnlyDictionary<string, JsonNode?> Changes => _changes;
    public bool HasChanges => _changes.Count > 0;

    public SettingsDocument() { }

    public SettingsDocument(SettingsResponse response) => Load(response);

    /// <summary>Take a fresh copy from the server; pending changes are dropped.</summary>
    public void Load(SettingsResponse response)
    {
        _settings = response.Settings;
        Version = response.Version;
        Secrets = response.Secrets;
        _changes.Clear();
    }

    public bool IsSecretSet(string key) => Secrets.TryGetValue(key, out var set) && set;

    /// <summary>The value with pending changes applied; null when the key does not exist.</summary>
    public JsonNode? Get(string key) => _changes.TryGetValue(key, out var changed) ? changed : Original(key);

    public string GetString(string key, string fallback = "") => Get(key) is JsonValue v && v.TryGetValue(out string? s) ? s : fallback;

    public bool GetBool(string key, bool fallback = false) => Get(key) is JsonValue v && v.TryGetValue(out bool b) ? b : fallback;

    public double GetDouble(string key, double fallback = 0) => Get(key) is JsonValue v
        ? v.TryGetValue(out double d) ? d : v.TryGetValue(out int i) ? i : v.TryGetValue(out long l) ? l : fallback
        : fallback;

    public void Set(string key, JsonNode? value)
    {
        if (JsonNode.DeepEquals(value, Original(key)))
            _changes.Remove(key);
        else
            _changes[key] = value?.DeepClone();
    }

    public void Set(string key, string value) => Set(key, JsonValue.Create(value));
    public void Set(string key, bool value) => Set(key, JsonValue.Create(value));
    public void Set(string key, double value) => Set(key, JsonValue.Create(value));
    public void Set(string key, int value) => Set(key, JsonValue.Create(value));

    public void Revert() => _changes.Clear();

    private JsonNode? Original(string key)
    {
        JsonNode? node = _settings;
        foreach (var part in key.Split('.'))
        {
            if (node is not JsonObject obj || !obj.TryGetPropertyValue(part, out node))
                return null;
        }
        return node;
    }
}
