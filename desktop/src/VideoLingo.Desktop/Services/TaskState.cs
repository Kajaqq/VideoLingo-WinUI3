using CommunityToolkit.Mvvm.ComponentModel;
using VideoLingo.Client;

namespace VideoLingo.Desktop.Services;

/// <summary>
/// The backend's task state as the pages see it, fed by GET /events and refreshed from /status.
/// All changes happen on the UI thread.
/// </summary>
public sealed partial class TaskState : ObservableObject
{
    private CancellationTokenSource? _listen;
    private Action<Action> _post = action => action();
    private int _refreshQueued;

    [ObservableProperty] public partial string State { get; private set; } = TaskStates.Idle;
    [ObservableProperty] public partial bool Active { get; private set; }
    [ObservableProperty] public partial string? RunId { get; private set; }
    [ObservableProperty] public partial string? StepLabel { get; private set; }
    [ObservableProperty] public partial int StepIndex { get; private set; } = -1;
    [ObservableProperty] public partial int TotalSteps { get; private set; }
    [ObservableProperty] public partial double Progress { get; private set; }
    [ObservableProperty] public partial string? Detail { get; private set; }
    [ObservableProperty] public partial string? PauseMessage { get; private set; }
    [ObservableProperty] public partial string? Error { get; private set; }
    [ObservableProperty] public partial bool Transcribed { get; private set; }
    [ObservableProperty] public partial bool Subtitled { get; private set; }
    [ObservableProperty] public partial IReadOnlyList<string> Files { get; private set; } = [];
    [ObservableProperty] public partial bool Connected { get; private set; }

    /// <summary>The review checkpoint the task is paused at, from its pause message.</summary>
    public ReviewCheckpoint Checkpoint =>
        State != TaskStates.Paused || PauseMessage is null ? ReviewCheckpoint.None
        : PauseMessage.Contains("terminology.json", StringComparison.Ordinal) ? ReviewCheckpoint.Terminology
        : PauseMessage.Contains("translation_results.xlsx", StringComparison.Ordinal) ? ReviewCheckpoint.Translation
        : ReviewCheckpoint.None;

    public bool IsRunning => State == TaskStates.Running;
    public bool IsPaused => State == TaskStates.Paused;

    /// <summary>Raised after a step ended or the state changed, once the file list was refreshed.</summary>
    public event Action? Changed;

    public VideoLingoApi? Api { get; private set; }

    public void Attach(Action<Action> post) => _post = post;

    public void Listen(VideoLingoApi api)
    {
        StopListening();
        Api = api;
        var cts = _listen = new CancellationTokenSource();
        var stream = new EventStream(api.Http);
        stream.ConnectionFailed += _ => _post(() => Connected = false);
        _ = Task.Run(async () =>
        {
            try
            {
                await foreach (var e in stream.ReadAsync(cts.Token))
                    _post(() => Apply(e));
            }
            catch (OperationCanceledException)
            {
            }
        });
    }

    public void StopListening()
    {
        _listen?.Cancel();
        _listen = null;
        Api = null;
        Connected = false;
    }

    /// <summary>Re-read /status, e.g. after an operation was started.</summary>
    public async Task RefreshAsync()
    {
        if (Api is null)
            return;
        try
        {
            var status = await Api.StatusAsync();
            _post(() => ApplyStatus(status));
        }
        catch (Exception)
        {
            // the event stream reports connection problems
        }
    }

    private void Apply(ApiEvent e)
    {
        Connected = true;
        switch (e.Kind)
        {
            case "snapshot":
                if (e.AsSnapshot() is { } status)
                    ApplyStatus(status);
                return;
            case "state":
                State = e.GetString("state") ?? State;
                PauseMessage = e.GetString("pause_message");
                Error = e.GetString("error");
                RunId = e.RunId;
                Active = State is TaskStates.Running or TaskStates.Paused or TaskStates.Stopping;
                if (State == TaskStates.Running && StepIndex < 0)
                    Progress = 0;
                if (State == TaskStates.Completed)
                    Progress = 1;
                RaiseDerived();
                QueueRefresh();
                return;
            case "step":
                RunId = e.RunId;
                StepIndex = e.GetInt("index");
                TotalSteps = e.GetInt("total");
                StepLabel = e.GetString("label");
                Progress = e.GetDouble("overall");
                Detail = null;
                QueueRefresh();
                return;
            case "progress":
                Progress = e.GetDouble("overall");
                Detail = e.GetString("detail");
                return;
        }
    }

    private void ApplyStatus(StatusInfo status)
    {
        Connected = true;
        State = status.State;
        Active = status.Active;
        RunId = status.RunId;
        StepLabel = status.Step;
        StepIndex = status.StepIndex;
        TotalSteps = status.TotalSteps;
        Progress = status.Progress;
        Detail = status.Detail;
        PauseMessage = status.PauseMessage;
        Error = status.Error;
        Transcribed = status.Transcribed;
        Subtitled = status.Subtitled;
        if (!Files.SequenceEqual(status.Files))
            Files = status.Files;
        RaiseDerived();
        Changed?.Invoke();
    }

    private void RaiseDerived()
    {
        OnPropertyChanged(nameof(Checkpoint));
        OnPropertyChanged(nameof(IsRunning));
        OnPropertyChanged(nameof(IsPaused));
    }

    /// <summary>One /status call for a burst of events.</summary>
    private void QueueRefresh()
    {
        if (Interlocked.Exchange(ref _refreshQueued, 1) == 1)
            return;
        _ = Task.Run(async () =>
        {
            await Task.Delay(150);
            Interlocked.Exchange(ref _refreshQueued, 0);
            await RefreshAsync();
        });
    }
}

public enum ReviewCheckpoint { None, Terminology, Translation }
