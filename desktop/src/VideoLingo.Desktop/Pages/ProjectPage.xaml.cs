using System.ComponentModel;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;
using VideoLingo.Client;
using VideoLingo.Desktop.Services;
using Windows.Media.Core;
using Windows.Storage.Pickers;

namespace VideoLingo.Desktop.Pages;

/// <summary>The input in output/ and the ways to start a new one (file, URL, SRT).</summary>
public sealed partial class ProjectPage : Page
{
    private static readonly string[] DefaultVideo = ["mp4", "mov", "avi", "mkv", "flv", "wmv", "webm"];
    private static readonly string[] DefaultAudio = ["wav", "mp3", "flac", "m4a"];

    private string? _ownSubtitles;
    private string? _previewPath;
    private bool _holdPreview; // output/ is about to be replaced or archived: keep the old file closed

    private static AppServices Services => App.Services;
    private static TaskState Work => Services.TaskState;

    public ProjectPage()
    {
        InitializeComponent();
        NavigationCacheMode = NavigationCacheMode.Required;
    }

    protected override async void OnNavigatedTo(NavigationEventArgs e)
    {
        Work.PropertyChanged += Task_PropertyChanged;
        Services.Backend.PropertyChanged += Task_PropertyChanged;
        Update();
        await Work.RefreshInputAsync();
    }

    protected override void OnNavigatedFrom(NavigationEventArgs e)
    {
        Work.PropertyChanged -= Task_PropertyChanged;
        Services.Backend.PropertyChanged -= Task_PropertyChanged;
        SetPreview(null); // other pages may archive or replace output/, which needs the file closed
    }

    private void Task_PropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName is nameof(TaskState.Input) or nameof(TaskState.Active) or nameof(BackendHost.State) or nameof(TaskState.Files))
            Update();
    }

    private void Update()
    {
        var ready = Services.Backend.State == BackendState.Ready;
        var busy = Work.Active;
        BusyBar.IsOpen = busy;
        NewInputPanel.IsHitTestVisible = ready && !busy;
        NewInputPanel.Opacity = ready && !busy ? 1 : 0.5;
        StartOverButton.IsEnabled = ready && !busy;

        var input = Work.Input;
        var has = input?.Kind is not null;
        CurrentCard.Visibility = has ? Visibility.Visible : Visibility.Collapsed;
        NoInputText.Visibility = has ? Visibility.Collapsed : Visibility.Visible;
        if (input?.Error is { } error)
        {
            ErrorBar.Title = Loc.Get("ProjectInputError");
            ErrorBar.Message = error;
            ErrorBar.IsOpen = true;
        }
        if (!has)
        {
            SetPreview(null);
            return;
        }

        InputName.Text = Path.GetFileName(input!.Media);
        InputKind.Text = Loc.Get($"InputKind_{input.Kind}");
        InputSubtitles.Text = input.Subtitles is { } srt ? Loc.Format("ProjectUsesSubtitles", Path.GetFileName(srt)) : "";
        PreviewFrame.Visibility = input.Kind == "subtitle" ? Visibility.Collapsed : Visibility.Visible;
        if (busy)
            _holdPreview = false; // the operation is running; busy keeps the preview closed from here
        SetPreview(busy || _holdPreview || input.Kind == "subtitle" ? null : input.Media);
    }

    private void ReleasePreview()
    {
        _holdPreview = true;
        SetPreview(null);
    }

    private void SetPreview(string? path)
    {
        if (path == _previewPath)
            return;
        _previewPath = path;
        var old = Preview.Source as MediaSource;
        Preview.Source = path is not null && File.Exists(path) ? MediaSource.CreateFromUri(new Uri(path)) : null;
        old?.Dispose(); // the file stays open until its source is disposed
    }

    // ------------
    // new input
    // ------------

    private async void OpenFile_Click(object sender, RoutedEventArgs e)
    {
        var picker = Shell.WithWindow(new FileOpenPicker());
        var options = await OptionsAsync();
        foreach (var ext in (options?.VideoFormats ?? DefaultVideo).Concat(options?.AudioFormats ?? DefaultAudio))
            picker.FileTypeFilter.Add("." + ext);
        if (await picker.PickSingleFileAsync() is { } file)
            await PrepareAsync(file.Path, _ownSubtitles);
    }

    private async void OpenSrt_Click(object sender, RoutedEventArgs e)
    {
        var picker = Shell.WithWindow(new FileOpenPicker());
        picker.FileTypeFilter.Add(".srt");
        if (await picker.PickSingleFileAsync() is { } file)
            await PrepareAsync(file.Path, null);
    }

    private async void Download_Click(object sender, RoutedEventArgs e)
    {
        var url = UrlBox.Text.Trim();
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) || (uri.Scheme != "http" && uri.Scheme != "https"))
        {
            ShowError(Loc.Get("ProjectInvalidUrl"), null);
            return;
        }
        // The resolution is a config.yaml setting that /input reads
        if (Services.Backend.Api is { } api && Resolution.SelectedItem is string resolution)
        {
            try
            {
                var settings = await api.SettingsAsync();
                if (new SettingsDocument(settings).GetString("ytb_resolution") != resolution)
                    await api.PatchSettingsAsync(settings.Version, new Dictionary<string, System.Text.Json.Nodes.JsonNode?> { ["ytb_resolution"] = resolution });
            }
            catch (Exception ex)
            {
                ShowError(Loc.Get("ProjectPrepareFailed"), ex);
                return;
            }
        }
        await PrepareAsync(url, _ownSubtitles);
    }

    private async void ChooseOwnSubtitles_Click(object sender, RoutedEventArgs e)
    {
        var picker = Shell.WithWindow(new FileOpenPicker());
        picker.FileTypeFilter.Add(".srt");
        if (await picker.PickSingleFileAsync() is { } file)
        {
            _ownSubtitles = file.Path;
            OwnSubtitlesText.Text = file.Name;
            ClearOwnSubtitles.Visibility = Visibility.Visible;
        }
    }

    private void ClearOwnSubtitles_Click(object sender, RoutedEventArgs e)
    {
        _ownSubtitles = null;
        OwnSubtitlesText.Text = "";
        ClearOwnSubtitles.Visibility = Visibility.Collapsed;
    }

    private async Task PrepareAsync(string source, string? subtitles)
    {
        var existing = await ChooseExistingAsync();
        if (existing is null)
            return;
        ReleasePreview(); // the player must let go of the old file before output/ is cleared
        try
        {
            try
            {
                await Work.PrepareInputAsync(new InputRequest(source, subtitles, existing));
            }
            catch (ApiException ex) when (ex.Status == System.Net.HttpStatusCode.Conflict && existing == "reject" && !Work.Active)
            {
                // output/ holds files the app does not list (logs, caches): let the user choose too
                existing = await AskExistingAsync();
                if (existing is null)
                {
                    _holdPreview = false;
                    Update();
                    return;
                }
                await Work.PrepareInputAsync(new InputRequest(source, subtitles, existing));
            }
            App.Window?.Navigate("Process");
        }
        catch (Exception ex)
        {
            _holdPreview = false;
            ShowError(Loc.Get("ProjectPrepareFailed"), ex);
        }
    }

    /// <summary>"reject" when output/ is empty, otherwise the user's choice (archive or replace), null to cancel.</summary>
    private async Task<string?> ChooseExistingAsync()
    {
        if (Work.Input?.Kind is null && Work.Files.Count == 0)
            return "reject";
        return await AskExistingAsync();
    }

    private async Task<string?> AskExistingAsync()
    {
        var answer = await Shell.ShowDialogAsync(XamlRoot, Loc.Get("ProjectExistingTitle"), Loc.Get("ProjectExistingMessage"),
            Loc.Get("Cancel"), Loc.Get("ProjectArchive"), Loc.Get("ProjectReplace"));
        return answer switch
        {
            ContentDialogResult.Primary => "archive",
            ContentDialogResult.Secondary => "replace",
            _ => null,
        };
    }

    // ------------
    // current input
    // ------------

    private void Continue_Click(object sender, RoutedEventArgs e) => App.Window?.Navigate("Process");

    private void ShowFolder_Click(object sender, RoutedEventArgs e)
    {
        if (Work.Input?.Media is { } media && File.Exists(media))
            Shell.ShowInFolder(media);
    }

    private async void StartOver_Click(object sender, RoutedEventArgs e)
    {
        var answer = await Shell.ShowDialogAsync(XamlRoot, Loc.Get("ProjectStartOverTitle"), Loc.Get("ProjectStartOverMessage"),
            Loc.Get("Cancel"), Loc.Get("ProjectArchive"));
        if (answer != ContentDialogResult.Primary)
            return;
        ReleasePreview();
        try
        {
            await Work.ArchiveAsync();
        }
        catch (Exception ex)
        {
            _holdPreview = false;
            ShowError(Loc.Get("ProjectArchiveFailed"), ex);
        }
    }

    private static async Task<SettingOptions?> OptionsAsync()
    {
        try
        {
            return Services.Backend.Api is { } api ? await api.OptionsAsync() : null;
        }
        catch (Exception)
        {
            return null;
        }
    }

    private void ShowError(string title, Exception? error)
    {
        ErrorBar.Title = title;
        ErrorBar.Message = error is ApiException api ? api.Detail : error?.Message ?? "";
        ErrorBar.IsOpen = true;
    }
}
