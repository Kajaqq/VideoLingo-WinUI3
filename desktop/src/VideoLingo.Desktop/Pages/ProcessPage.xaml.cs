using System.ComponentModel;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;
using VideoLingo.Client;
using VideoLingo.Desktop.Services;

namespace VideoLingo.Desktop.Pages;

/// <summary>Start the subtitle stage (or transcription only), follow its steps, pause, stop and retry.</summary>
public sealed partial class ProcessPage : Page
{
    private static AppServices Services => App.Services;
    private static TaskState Work => Services.TaskState;

    public ProcessPage()
    {
        InitializeComponent();
        // Icon-and-text buttons get no accessible name from their content
        foreach (var (button, key) in new[] { (SubtitlesButton, "ProcessSubtitles"), (TranscribeButton, "ProcessTranscribe"),
                     (PauseButton, "ProcessPause"), (ResumeButton, "ProcessResume"), (StopButton, "ProcessStop") })
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(button, Loc.Get(key + "/Text"));
        NavigationCacheMode = NavigationCacheMode.Required;
        StepsList.ItemsSource = Work.Steps;
        LogList.ItemsSource = Services.Log.Lines;
    }

    protected override void OnNavigatedTo(NavigationEventArgs e)
    {
        Work.PropertyChanged += Changed;
        Services.Backend.PropertyChanged += Changed;
        Services.Log.Flushed += ScrollLog;
        Update();
        ScrollLog();
    }

    protected override void OnNavigatedFrom(NavigationEventArgs e)
    {
        Work.PropertyChanged -= Changed;
        Services.Backend.PropertyChanged -= Changed;
        Services.Log.Flushed -= ScrollLog;
    }

    private void Changed(object? sender, PropertyChangedEventArgs e) => Update();

    private void ScrollLog()
    {
        var lines = Services.Log.Lines;
        if (lines.Count > 0)
            LogList.ScrollIntoView(lines[^1]);
    }

    private void Update()
    {
        var ready = Services.Backend.State == BackendState.Ready;
        var input = Work.Input;
        var hasInput = input?.Kind is not null;
        var state = Work.State;
        var active = Work.Active;

        InputText.Text = hasInput ? Path.GetFileName(input!.Media) ?? "" : "";
        NoInputBar.IsOpen = ready && !hasInput && !active;

        SubtitlesButton.IsEnabled = ready && hasInput && !active;
        TranscribeButton.IsEnabled = ready && hasInput && !active;
        TranscribeButton.Visibility = input?.Kind == "subtitle" || input?.Subtitles is not null ? Visibility.Collapsed : Visibility.Visible;
        PauseButton.Visibility = state == TaskStates.Paused ? Visibility.Collapsed : Visibility.Visible;
        PauseButton.IsEnabled = state == TaskStates.Running;
        ResumeButton.Visibility = state == TaskStates.Paused ? Visibility.Visible : Visibility.Collapsed;
        StopButton.IsEnabled = state is TaskStates.Running or TaskStates.Paused;

        // Paused: by the user, or at a review checkpoint
        PauseBar.IsOpen = state == TaskStates.Paused;
        PauseBar.Title = Work.Checkpoint == ReviewCheckpoint.None ? Loc.Get("ProcessPausedByUser") : Loc.Get("ProcessPausedForReview");
        PauseBar.Message = Work.Checkpoint switch
        {
            ReviewCheckpoint.Terminology => Loc.Get("ProcessReviewTerminology"),
            ReviewCheckpoint.Translation => Loc.Get("ProcessReviewTranslation"),
            _ => Work.PauseMessage ?? "",
        };
        ReviewButton.Visibility = Work.Checkpoint == ReviewCheckpoint.None ? Visibility.Collapsed : Visibility.Visible;

        ErrorBar.IsOpen = state == TaskStates.Error;
        ErrorBar.Title = Loc.Format("ProcessFailed", Work.StepLabel ?? "");
        ErrorBar.Message = Work.Error ?? "";

        var finishedRun = state == TaskStates.Completed && Work.Operation is "subtitles" or "transcribe" or null;
        DoneBar.IsOpen = finishedRun && (Work.Subtitled || Work.Transcribed);
        DoneBar.Title = Work.Subtitled ? Loc.Get("ProcessDoneSubtitles") : Loc.Get("ProcessDoneTranscribe");

        Progress.Value = Work.Progress;
        Progress.ShowPaused = state == TaskStates.Paused;
        Progress.ShowError = state == TaskStates.Error;
        Progress.IsIndeterminate = state == TaskStates.Running && Work.Progress <= 0;
        PercentText.Text = Work.TotalSteps > 0 ? $"{Work.Progress:P0}" : "";
        StepText.Text = Work.TotalSteps > 0 && Work.StepIndex >= 0
            ? Loc.Format("ProcessStep", Work.StepIndex + 1, Work.TotalSteps, Work.StepLabel)
            : state switch
            {
                TaskStates.Idle => Loc.Get("ProcessIdle"),
                _ => "",
            };
        DetailText.Text = Work.Detail ?? "";
        CostText.Text = Work.LlmCost is { } cost ? Loc.Format("ProcessCost", cost) : "";
    }

    // ------------
    // actions
    // ------------

    private async void Subtitles_Click(object sender, RoutedEventArgs e) => await RunAsync("subtitles");

    private async void Transcribe_Click(object sender, RoutedEventArgs e) => await RunAsync("transcribe");

    private async void Retry_Click(object sender, RoutedEventArgs e) =>
        await RunAsync(Work.Operation is "transcribe" ? "transcribe" : "subtitles");

    private async Task RunAsync(string stage)
    {
        ActionErrorBar.IsOpen = false;
        await Act(() => Work.RunAsync(stage));
    }

    private async void Pause_Click(object sender, RoutedEventArgs e) => await Act(() => Work.Api!.PauseAsync());

    private async void Resume_Click(object sender, RoutedEventArgs e) => await Act(() => Work.Api!.ResumeAsync());

    private async void Stop_Click(object sender, RoutedEventArgs e)
    {
        var answer = await Shell.ShowDialogAsync(XamlRoot, Loc.Get("ProcessStopTitle"), Loc.Get("ProcessStopMessage"),
            Loc.Get("Cancel"), Loc.Get("ProcessStopConfirm"));
        if (answer == ContentDialogResult.Primary)
            await Act(() => Work.Api!.StopAsync());
    }

    private void Review_Click(object sender, RoutedEventArgs e) => App.Window?.Navigate("Review");

    private void Results_Click(object sender, RoutedEventArgs e) => App.Window?.Navigate("Results");

    private void GoToProject_Click(object sender, RoutedEventArgs e) => App.Window?.Navigate("Project");

    private async Task Act(Func<Task> action)
    {
        try
        {
            await action();
        }
        catch (Exception ex)
        {
            ActionErrorBar.Title = Loc.Get("ProcessActionFailed");
            ActionErrorBar.Message = ex is ApiException api ? api.Detail : ex.Message;
            ActionErrorBar.IsOpen = true;
        }
    }
}
