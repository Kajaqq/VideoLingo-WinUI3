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
    /// <summary>LLM cost of the current run in USD, when the server reports it (OpenRouter).</summary>
    [ObservableProperty] public partial double? LlmCost { get; private set; }
    [ObservableProperty] public partial IReadOnlyList<string> Files { get; private set; } = [];
    [ObservableProperty] public partial bool Connected { get; private set; }

    /// <summary>What the app last started: subtitles, transcribe, input or archive (null after an app restart).</summary>
    [ObservableProperty] public partial string? Operation { get; private set; }

    /// <summary>The prepared input in output/, from GET /input.</summary>
    [ObservableProperty] public partial InputInfo? Input { get; private set; }

    /// <summary>The steps of the current or last run, with their status.</summary>
    public System.Collections.ObjectModel.ObservableCollection<StepItem> Steps { get; } = new();

    // ------------
    // operations
    // ------------

    public async Task RunAsync(string stage)
    {
        var api = Api ?? throw new InvalidOperationException("The backend is not running.");
        var labels = await api.PlanAsync(stage);
        await api.RunAsync(new RunRequest(stage));
        Operation = stage;
        SetSteps(labels);
    }

    public async Task PrepareInputAsync(InputRequest request)
    {
        var api = Api ?? throw new InvalidOperationException("The backend is not running.");
        await api.PrepareInputAsync(request);
        Operation = "input";
        SetSteps(new[] { "Prepare input" });
    }

    public async Task ArchiveAsync()
    {
        var api = Api ?? throw new InvalidOperationException("The backend is not running.");
        await api.ArchiveAsync();
        Operation = "archive";
        SetSteps(new[] { "Archive output" });
    }

    public async Task RefreshInputAsync()
    {
        if (Api is not { } api)
            return;
        try
        {
            var input = await api.InputAsync();
            _post(() => Input = input);
        }
        catch (Exception)
        {
        }
    }

    private void SetSteps(IEnumerable<string> labels)
    {
        Steps.Clear();
        foreach (var label in labels)
            Steps.Add(new StepItem(label));
        UpdateSteps();
    }

    /// <summary>Mark the steps from the current state; unknown plans (app restarted mid-run) get generic rows.</summary>
    private void UpdateSteps()
    {
        if (TotalSteps > 0 && Steps.Count != TotalSteps)
        {
            Steps.Clear();
            for (var i = 0; i < TotalSteps; i++)
                Steps.Add(new StepItem(i == StepIndex && StepLabel is not null ? StepLabel : Loc.Format("StepNumber", i + 1)));
        }
        for (var i = 0; i < Steps.Count; i++)
        {
            var step = Steps[i];
            if (i == StepIndex && StepLabel is not null && step.Label != StepLabel && step.Label.StartsWith(Loc.Format("StepNumber", ""), StringComparison.Ordinal))
                Steps[i] = step = new StepItem(StepLabel);
            step.Status = State switch
            {
                TaskStates.Completed => StepStatus.Done,
                _ when i < StepIndex => StepStatus.Done,
                _ when i > StepIndex => StepStatus.Pending,
                TaskStates.Error => StepStatus.Failed,
                TaskStates.Stopped or TaskStates.Stopping => StepStatus.Stopped,
                TaskStates.Idle => StepStatus.Pending,
                _ => StepStatus.Current,
            };
        }
    }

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
            catch (Exception)
            {
                // the stream retries connection errors itself; anything else ends it
                _post(() => Connected = false);
            }
        });
    }

    public void StopListening()
    {
        _listen?.Cancel();
        _listen = null;
        Api = null;
        Connected = false;
        // No more events will say how a running task ended (the backend stopped or crashed)
        if (Active)
        {
            Active = false;
            State = TaskStates.Stopped;
            PauseMessage = null;
            RaiseDerived();
            UpdateSteps();
        }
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
                if (e.RunId is { Length: > 0 } && e.RunId != RunId)
                {
                    // A new run: nothing of the last run's position applies (its rows come from SetSteps)
                    StepIndex = -1;
                    StepLabel = null;
                    TotalSteps = 0;
                    Progress = 0;
                    Detail = null;
                    LlmCost = null;
                }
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
                UpdateSteps();
                QueueRefresh();
                return;
            case "step":
                RunId = e.RunId;
                StepIndex = e.GetInt("index");
                TotalSteps = e.GetInt("total");
                StepLabel = e.GetString("label");
                Progress = e.GetDouble("overall");
                Detail = null;
                UpdateSteps();
                QueueRefresh();
                return;
            case "progress":
                Progress = e.GetDouble("overall");
                Detail = e.GetString("detail");
                return;
            case "cost":
                LlmCost = e.GetDouble("cost");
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
        LlmCost = status.LlmCost;
        if (!Files.SequenceEqual(status.Files))
            Files = status.Files;
        RaiseDerived();
        UpdateSteps();
        _ = RefreshInputAsync();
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
