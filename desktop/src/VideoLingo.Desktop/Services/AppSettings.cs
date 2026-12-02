using System.Text.Json;
using System.Text.Json.Serialization;

namespace VideoLingo.Desktop.Services;

/// <summary>Settings of the desktop app itself (not config.yaml), kept in %LOCALAPPDATA%\VideoLingo.Desktop.</summary>
public sealed class AppSettings
{
    /// <summary>The VideoLingo repository with start.py and api.py; found next to or above the app when empty.</summary>
    public string? RepoPath { get; set; }

    /// <summary>Optional: a Python 3.14 (or 3.12/3.13) with VideoLingo installed; runs api.py directly instead of uv run start.py.</summary>
    public string? PythonPath { get; set; }

    /// <summary>The first-start setup wizard finished or was skipped; until then it opens on every start.</summary>
    public bool SetupCompleted { get; set; }

    private static string Folder => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VideoLingo.Desktop");
    private static string FilePath => Path.Combine(Folder, "settings.json");

    public static AppSettings Load()
    {
        try
        {
            return File.Exists(FilePath)
                ? JsonSerializer.Deserialize(File.ReadAllText(FilePath), AppSettingsJson.Default.AppSettings) ?? new()
                : new();
        }
        catch (Exception)
        {
            return new();
        }
    }

    public void Save()
    {
        Directory.CreateDirectory(Folder);
        File.WriteAllText(FilePath, JsonSerializer.Serialize(this, AppSettingsJson.Default.AppSettings));
    }

    /// <summary>Name of the backend folder next to VideoLingo.exe in the release zip (scripts/build_desktop_zip.ps1).</summary>
    public const string BundledBackendFolder = "videolingo";

    /// <summary>
    /// The configured repository, else the bundled backend folder next to the app, else the first folder
    /// above the app that has start.py and api.py.
    /// </summary>
    public string? ResolveRepo()
    {
        if (IsRepo(RepoPath))
            return Path.GetFullPath(RepoPath!);
        var bundled = Path.Combine(AppContext.BaseDirectory, BundledBackendFolder);
        if (IsRepo(bundled))
            return Path.GetFullPath(bundled);
        for (var dir = new DirectoryInfo(AppContext.BaseDirectory); dir is not null; dir = dir.Parent)
        {
            if (IsRepo(dir.FullName))
                return dir.FullName;
        }
        return null;
    }

    public static bool IsRepo(string? path) =>
        !string.IsNullOrWhiteSpace(path) && File.Exists(Path.Combine(path, "start.py")) && File.Exists(Path.Combine(path, "api.py"));
}

[JsonSourceGenerationOptions(WriteIndented = true)]
[JsonSerializable(typeof(AppSettings))]
internal sealed partial class AppSettingsJson : JsonSerializerContext;
