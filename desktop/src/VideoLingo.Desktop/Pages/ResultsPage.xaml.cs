using System.ComponentModel;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;
using VideoLingo.Client;
using VideoLingo.Desktop.Services;
using Windows.Foundation.Collections;
using Windows.Media.Core;
using Windows.Media.Playback;
using Windows.Storage.Pickers;

namespace VideoLingo.Desktop.Pages;

/// <summary>
/// The input played with the chosen subtitle file on top, the cues of that file beside it, and the
/// file actions. The player lets go of output/ while the page is not shown, so archiving works.
/// </summary>
public sealed partial class ResultsPage : Page
{
    /// <summary>Subtitle files written by core/_6_gen_sub.py, in the order offered.</summary>
    private static readonly string[] TrackFiles = ["src_trans.srt", "trans_src.srt", "trans.srt", "src.srt"];
    // Burned or soft subtitles in an MP4, soft subtitles in an MKV (subtitle.video_output)
    private static readonly string[] SubtitleVideos = ["output_sub.mp4", "output_sub.mkv"];

    private readonly MediaPlayer _player = new();
    private MediaSource? _source;
    private List<SubtitleCue> _cues = [];
    private SubtitleCue? _currentCue;
    private string? _media;
    private string? _track;
    private TimeSpan _resumeAt;
    private bool _burned;
    private bool _loading;
    private bool _reloadQueued; // a change arrived during a load: load again afterwards
    private bool _shown; // false while another page is shown: the player keeps output/ closed
    private Windows.Foundation.TypedEventHandler<MediaPlayer, object>? _resumeHandler;

    private static AppServices Services => App.Services;
    private static TaskState Work => Services.TaskState;

    private static string? OutputDir => Services.Backend.Health?.Root is { } root ? Path.Combine(root, "output") : null;

    public ResultsPage()
    {
        InitializeComponent();
        NavigationCacheMode = NavigationCacheMode.Required;
        Player.SetMediaPlayer(_player);
        _player.PlaybackSession.PositionChanged += (session, _) =>
        {
            var position = session.Position;
            Services.Post(() => Follow(position));
        };
    }

    protected override async void OnNavigatedTo(NavigationEventArgs e)
    {
        _shown = true;
        Work.PropertyChanged += Work_PropertyChanged;
        await Work.RefreshInputAsync();
        await LoadAsync();
    }

    protected override void OnNavigatedFrom(NavigationEventArgs e)
    {
        _shown = false;
        _reloadQueued = false;
        Work.PropertyChanged -= Work_PropertyChanged;
        Release();
    }

    private async void Work_PropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName is nameof(TaskState.Files) or nameof(TaskState.Input) or nameof(TaskState.Active))
            await LoadAsync();
    }

    // ------------
    // loading
    // ------------

    private async Task LoadAsync()
    {
        if (_loading)
        {
            _reloadQueued = true;
            return;
        }
        if (!_shown)
            return;
        _loading = true;
        try
        {
            var files = Work.Files;
            var tracks = TrackFiles.Where(files.Contains).ToList();
            var has = tracks.Count > 0 && OutputDir is not null;

            EmptyBar.IsOpen = !has;
            TrackPanel.Visibility = has ? Visibility.Visible : Visibility.Collapsed;
            ContentGrid.Visibility = has ? Visibility.Visible : Visibility.Collapsed;
            OpenFolderButton.IsEnabled = OutputDir is not null;
            ArchiveButton.IsEnabled = !Work.Active && (files.Count > 0 || Work.Input?.Kind is not null);

            _burned = await BurnedAsync();
            if (!_shown)
                return; // left the page while waiting
            OpenVideoButton.Visibility = _burned && SubtitleVideos.Any(files.Contains) ? Visibility.Visible : Visibility.Collapsed;

            if (!has)
            {
                Release();
                TrackBox.ItemsSource = null;
                _cues = [];
                CueList.ItemsSource = null;
                return;
            }

            var media = Work.Input is { Kind: "video" or "audio", Media: { } path } && File.Exists(path) ? path : null;
            PlayerFrame.Visibility = media is null ? Visibility.Collapsed : Visibility.Visible;
            PlayerColumn.Width = media is null ? new GridLength(0) : new GridLength(3, GridUnitType.Star);

            var keep = TrackBox.SelectedItem is TrackItem selected && tracks.Contains(selected.File) ? selected.File : tracks[0];
            var items = tracks.Select(t => new TrackItem(t, Loc.Get("Track_" + Path.GetFileNameWithoutExtension(t)))).ToList();
            if (media != _media)
                _resumeAt = TimeSpan.Zero;
            _media = media;
            _track = null; // forces a reload of the cues and the player
            TrackBox.ItemsSource = items;
            TrackBox.SelectedItem = items.First(i => i.File == keep);
            await ShowTrackAsync(keep);
        }
        finally
        {
            _loading = false;
            if (_reloadQueued && _shown)
            {
                _reloadQueued = false;
                await LoadAsync();
            }
        }
    }

    private async Task<bool> BurnedAsync()
    {
        try
        {
            return Services.Backend.Api is { } api && new SettingsDocument(await api.SettingsAsync()).GetBool("burn_subtitles");
        }
        catch (Exception)
        {
            return false;
        }
    }

    private async void Track_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (!_loading && TrackBox.SelectedItem is TrackItem item)
            await ShowTrackAsync(item.File);
    }

    private async Task ShowTrackAsync(string track)
    {
        if (track == _track || OutputDir is not { } output)
            return;
        var srt = Path.Combine(output, track);
        try
        {
            _cues = SrtParser.Parse(await File.ReadAllTextAsync(srt));
        }
        catch (Exception ex)
        {
            ShowError(Loc.Get("ResultsReadFailed"), ex);
            _cues = [];
        }
        _currentCue = null;
        CueList.ItemsSource = _cues;
        CueCountText.Text = Loc.Format("ResultsCueCount", _cues.Count);

        if (_track is not null)
            _resumeAt = _player.PlaybackSession.Position;
        _track = track;
        Play(srt);
    }

    /// <summary>A new playback item per track: switching rebuilds it and keeps the position.</summary>
    private void Play(string srt)
    {
        CloseSource();
        if (_media is null || !_shown)
            return;
        var source = _source = MediaSource.CreateFromUri(new Uri(_media));
        source.ExternalTimedTextSources.Add(TimedTextSource.CreateFromUri(new Uri(srt)));
        var item = new MediaPlaybackItem(source);
        item.TimedMetadataTracksChanged += (sender, args) =>
        {
            if (args.CollectionChange == CollectionChange.ItemInserted)
                sender.TimedMetadataTracks.SetPresentationMode(args.Index, TimedMetadataTrackPresentationMode.PlatformPresented);
        };
        var resumeAt = _resumeAt;
        if (resumeAt > TimeSpan.Zero)
        {
            void Opened(MediaPlayer player, object _)
            {
                player.MediaOpened -= Opened;
                if (_resumeHandler == Opened)
                    _resumeHandler = null;
                player.PlaybackSession.Position = resumeAt;
            }
            _resumeHandler = Opened;
            _player.MediaOpened += Opened;
        }
        _player.Source = item;
    }

    /// <summary>Stop playing and close the files, keeping the position for later.</summary>
    private void Release()
    {
        if (_player.Source is not null)
            _resumeAt = _player.PlaybackSession.Position;
        CloseSource();
        _track = null;
    }

    /// <summary>Clearing the player is not enough: the media file stays open until its source is disposed.</summary>
    private void CloseSource()
    {
        if (_resumeHandler is not null)
        {
            _player.MediaOpened -= _resumeHandler; // a source that never opened must not seek the next one
            _resumeHandler = null;
        }
        _player.Pause();
        _player.Source = null;
        _source?.Dispose();
        _source = null;
    }

    // ------------
    // cue list
    // ------------

    private void Cue_Click(object sender, ItemClickEventArgs e)
    {
        if (e.ClickedItem is SubtitleCue cue && _player.Source is not null)
            _player.PlaybackSession.Position = cue.Start;
    }

    private void Follow(TimeSpan position)
    {
        if (FollowBox.IsChecked != true || _cues.Count == 0 || _player.Source is null)
            return;
        var cue = _cues.LastOrDefault(c => c.Start <= position);
        if (cue is null || cue == _currentCue)
            return;
        _currentCue = cue;
        CueList.SelectedItem = cue;
        CueList.ScrollIntoView(cue, ScrollIntoViewAlignment.Default);
    }

    // ------------
    // actions
    // ------------

    private void GoToProcess_Click(object sender, RoutedEventArgs e) => App.Window?.Navigate("Process");

    private void OpenFolder_Click(object sender, RoutedEventArgs e)
    {
        if (OutputDir is { } output && Directory.Exists(output))
            Shell.OpenFolder(output);
    }

    private void OpenVideo_Click(object sender, RoutedEventArgs e)
    {
        if (OutputDir is { } output
            && SubtitleVideos.Select(name => Path.Combine(output, name)).FirstOrDefault(File.Exists) is { } video)
        {
            _player.Pause();
            Shell.OpenFile(video);
        }
    }

    private async void SaveAs_Click(object sender, RoutedEventArgs e)
    {
        if (OutputDir is not { } output || TrackBox.SelectedItem is not TrackItem track)
            return;
        var name = Path.GetFileNameWithoutExtension(Work.Input?.Media ?? "subtitles");
        var picker = Shell.WithWindow(new FileSavePicker { SuggestedFileName = $"{name}.{Path.GetFileNameWithoutExtension(track.File)}" });
        picker.FileTypeChoices.Add(Loc.Get("ResultsSrtFiles"), new List<string> { ".srt" });
        if (await picker.PickSaveFileAsync() is not { } file)
            return;
        try
        {
            File.Copy(Path.Combine(output, track.File), file.Path, true);
        }
        catch (Exception ex)
        {
            ShowError(Loc.Get("ResultsSaveFailed"), ex);
        }
    }

    private async void Archive_Click(object sender, RoutedEventArgs e)
    {
        var answer = await Shell.ShowDialogAsync(XamlRoot, Loc.Get("ResultsArchiveTitle"), Loc.Get("ResultsArchiveMessage"),
            Loc.Get("Cancel"), Loc.Get("ProjectArchive"));
        if (answer != ContentDialogResult.Primary)
            return;
        Release();
        _resumeAt = TimeSpan.Zero;
        try
        {
            await Work.ArchiveAsync();
            App.Window?.Navigate("Project");
        }
        catch (Exception ex)
        {
            ShowError(Loc.Get("ProjectArchiveFailed"), ex);
            await LoadAsync();
        }
    }

    private void ShowError(string title, Exception error)
    {
        ErrorBar.Title = title;
        ErrorBar.Message = error is ApiException api ? api.Detail : error.Message;
        ErrorBar.IsOpen = true;
    }

    private sealed record TrackItem(string File, string Label)
    {
        public override string ToString() => Label;
    }
}
