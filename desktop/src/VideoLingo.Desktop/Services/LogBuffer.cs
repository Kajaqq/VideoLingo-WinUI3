using System.Collections.Concurrent;
using System.Collections.ObjectModel;
using Microsoft.UI.Dispatching;

namespace VideoLingo.Desktop.Services;

/// <summary>The backend's console output; lines arrive on any thread and are shown in batches on the UI thread.</summary>
public sealed class LogBuffer
{
    public const int MaxLines = 5000;

    private readonly ConcurrentQueue<string> _pending = new();
    private DispatcherQueueTimer? _timer;

    public ObservableCollection<string> Lines { get; } = new();

    /// <summary>Raised on the UI thread after new lines were added.</summary>
    public event Action? Flushed;

    public void Attach(DispatcherQueue dispatcher)
    {
        _timer = dispatcher.CreateTimer();
        _timer.Interval = TimeSpan.FromMilliseconds(200);
        _timer.Tick += (_, _) => Flush();
        _timer.Start();
    }

    private readonly Queue<string> _recent = new();

    public void Add(string line)
    {
        _pending.Enqueue(line);
        lock (_recent)
        {
            _recent.Enqueue(line);
            if (_recent.Count > 50)
                _recent.Dequeue();
        }
    }

    public void Clear()
    {
        _pending.Clear();
        Lines.Clear();
    }

    /// <summary>The last lines, for an error message; safe from any thread.</summary>
    public string Tail(int count)
    {
        lock (_recent)
            return string.Join(Environment.NewLine, _recent.TakeLast(count));
    }

    private void Flush()
    {
        if (_pending.IsEmpty)
            return;
        while (_pending.TryDequeue(out var line))
            Lines.Add(line);
        while (Lines.Count > MaxLines)
            Lines.RemoveAt(0);
        Flushed?.Invoke();
    }
}
