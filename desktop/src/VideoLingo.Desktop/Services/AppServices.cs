using Microsoft.UI.Dispatching;

namespace VideoLingo.Desktop.Services;

/// <summary>The app's long-lived services, created once in App.</summary>
public sealed class AppServices
{
    public AppSettings Settings { get; } = AppSettings.Load();
    public LogBuffer Log { get; } = new();
    public BackendHost Backend { get; }
    public TaskState TaskState { get; } = new();

    private DispatcherQueue? _dispatcher;

    public AppServices()
    {
        Backend = new BackendHost(Settings, Log);
        Backend.Ready += () =>
        {
            if (Backend.Api is { } api)
                TaskState.Listen(api);
        };
        Backend.Stopping += () => TaskState.StopListening();
        Backend.PropertyChanged += (_, e) =>
        {
            if (e.PropertyName == nameof(BackendHost.State) && Backend.State != BackendState.Ready)
                TaskState.StopListening();
        };
    }

    public void Attach(DispatcherQueue dispatcher)
    {
        _dispatcher = dispatcher;
        Log.Attach(dispatcher);
        Backend.Attach(Post);
        TaskState.Attach(Post);
    }

    /// <summary>Run on the UI thread (directly when already there).</summary>
    public void Post(Action action)
    {
        if (_dispatcher is null || _dispatcher.HasThreadAccess)
            action();
        else
            _dispatcher.TryEnqueue(() => action());
    }
}
