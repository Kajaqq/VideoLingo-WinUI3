using System.ComponentModel;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using CommunityToolkit.Mvvm.ComponentModel;
using VideoLingo.Client;

namespace VideoLingo.Desktop.Services;

public enum BackendState { Stopped, Starting, Ready, RepoMissing, NotInstalled, Failed }

/// <summary>
/// Starts the Python API (uv run start.py --api --port 0) as a hidden child process in a kill-on-close
/// job, waits for its ready line and /health, and stops it again.
/// </summary>
public sealed partial class BackendHost(AppSettings settings, LogBuffer log) : ObservableObject
{
    public const int RequiredApiLevel = 2;
    private const string ReadyPrefix = "VIDEOLINGO_API_READY port=";

    private Process? _process;
    private JobObject? _job;
    private bool _stopping;
    private Action<Action> _post = action => action();

    [ObservableProperty] public partial BackendState State { get; private set; }
    [ObservableProperty] public partial string? Message { get; private set; }

    public VideoLingoApi? Api { get; private set; }
    public HealthInfo? Health { get; private set; }
    public string? Repo { get; private set; }

    /// <summary>Raised on the UI thread when the API answers.</summary>
    public event Action? Ready;

    /// <summary>Raised on the calling thread just before the API is asked to shut down.</summary>
    public event Action? Stopping;

    public void Attach(Action<Action> post) => _post = post;

    public async Task StartAsync()
    {
        await StopAsync();
        _stopping = false;
        Set(BackendState.Starting, null);

        Repo = settings.ResolveRepo();
        if (Repo is null)
        {
            Set(BackendState.RepoMissing, null);
            return;
        }

        ProcessStartInfo start;
        var python = Environment.GetEnvironmentVariable("VIDEOLINGO_PYTHON") is { Length: > 0 } fromEnv ? fromEnv : settings.PythonPath;
        if (!string.IsNullOrWhiteSpace(python) && File.Exists(python))
        {
            start = new ProcessStartInfo(python, "api.py --port 0");
        }
        else
        {
            var check = await CheckEnvironmentAsync(Repo);
            if (check is not null)
            {
                Set(BackendState.NotInstalled, check);
                return;
            }
            start = new ProcessStartInfo("uv", "run start.py --api --port 0");
        }

        var token = Convert.ToHexString(RandomNumberGenerator.GetBytes(24));
        Configure(start, Repo);
        start.Environment["VIDEOLINGO_API_TOKEN"] = token;

        var port = new TaskCompletionSource<int>(TaskCreationOptions.RunContinuationsAsynchronously);
        try
        {
            _job = new JobObject();
            _process = new Process { StartInfo = start, EnableRaisingEvents = true };
            _process.OutputDataReceived += (_, e) => OnLine(e.Data, port);
            _process.ErrorDataReceived += (_, e) => OnLine(e.Data, port);
            _process.Exited += (_, _) => OnExited(port);
            log.Add($"[app] Starting the backend in {Repo}: {start.FileName} {start.Arguments}");
            _process.Start();
            _job.Add(_process);
            _process.BeginOutputReadLine();
            _process.BeginErrorReadLine();
        }
        catch (Win32Exception ex)
        {
            // Not started, or started outside the job: nothing may be left for StopAsync to touch
            if (_process is { } failed)
            {
                try
                {
                    if (!failed.HasExited)
                        failed.Kill(entireProcessTree: true);
                }
                catch (InvalidOperationException)
                {
                    // never started
                }
                failed.Dispose();
                _process = null;
            }
            _job?.Dispose();
            _job = null;
            Set(BackendState.NotInstalled, $"{start.FileName}: {ex.Message}");
            return;
        }

        int chosen;
        try
        {
            chosen = await port.Task;
        }
        catch (Exception ex)
        {
            Set(BackendState.Failed, ex.Message);
            return;
        }

        var http = VideoLingoApi.CreateHttpClient(new Uri($"http://127.0.0.1:{chosen}/"), token);
        var api = new VideoLingoApi(http);
        for (var attempt = 0; ; attempt++)
        {
            try
            {
                using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(5));
                Health = await api.HealthAsync(cts.Token);
                break;
            }
            catch (Exception ex) when (attempt < 20 && _process is { HasExited: false })
            {
                log.Add($"[app] Waiting for /health: {ex.Message}");
                await Task.Delay(500);
            }
            catch (Exception ex)
            {
                Set(BackendState.Failed, $"The backend does not answer: {ex.Message}");
                return;
            }
        }

        if (Health.Api < RequiredApiLevel)
        {
            Set(BackendState.Failed, $"The backend in {Repo} is too old (API level {Health.Api}, {RequiredApiLevel} needed). Update the repository.");
            return;
        }
        Api = api;
        Set(BackendState.Ready, null);
        _post(() => Ready?.Invoke());
    }

    public async Task StopAsync()
    {
        _stopping = true;
        var process = _process;
        if (process is not null && IsRunning(process) && Api is not null)
        {
            // The open /events stream would keep the server waiting for it
            Stopping?.Invoke();
            try
            {
                using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(3));
                await Api.ShutdownAsync(cts.Token);
                using var exit = new CancellationTokenSource(TimeSpan.FromSeconds(5));
                await process.WaitForExitAsync(exit.Token);
            }
            catch (Exception ex)
            {
                log.Add($"[app] Graceful shutdown failed, ending the backend: {ex.Message}");
            }
        }
        _job?.Dispose(); // kills whatever is left of the process tree
        _job = null;
        process?.Dispose();
        _process = null;
        Api = null;
        Health = null;
        if (State is BackendState.Ready or BackendState.Starting)
            Set(BackendState.Stopped, null);
    }

    private static bool IsRunning(Process process)
    {
        try
        {
            return !process.HasExited;
        }
        catch (InvalidOperationException)
        {
            return false; // never started
        }
    }

    /// <summary>Synchronous last resort for app exit: closing the job ends the whole tree.</summary>
    public void Kill()
    {
        _stopping = true;
        _job?.Dispose();
        _job = null;
    }

    // ------------
    // helpers
    // ------------

    private static void Configure(ProcessStartInfo start, string repo)
    {
        start.WorkingDirectory = repo;
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.RedirectStandardOutput = true;
        start.RedirectStandardError = true;
        start.StandardOutputEncoding = Encoding.UTF8;
        start.StandardErrorEncoding = Encoding.UTF8;
        start.Environment["PYTHONUNBUFFERED"] = "1";
        start.Environment["PYTHONIOENCODING"] = "utf-8";
    }

    /// <summary>`uv run start.py --check`: null when the environment is installed, otherwise why not.</summary>
    private async Task<string?> CheckEnvironmentAsync(string repo)
    {
        var start = new ProcessStartInfo("uv", "run start.py --check");
        Configure(start, repo);
        try
        {
            using var process = Process.Start(start)!;
            var output = process.StandardOutput.ReadToEndAsync();
            var errors = process.StandardError.ReadToEndAsync();
            using var cts = new CancellationTokenSource(TimeSpan.FromMinutes(3));
            await process.WaitForExitAsync(cts.Token);
            var text = (await output + await errors).Trim();
            foreach (var line in text.Split('\n'))
                log.Add($"[check] {line.TrimEnd()}");
            return process.ExitCode == 0 ? null : LastLines(text, 6);
        }
        catch (Win32Exception)
        {
            return "uv was not found. Install uv (https://docs.astral.sh/uv/) and make sure it is on PATH.";
        }
        catch (OperationCanceledException)
        {
            return "The environment check did not finish within 3 minutes.";
        }
    }

    private void OnLine(string? line, TaskCompletionSource<int> port)
    {
        if (line is null)
            return;
        log.Add(line);
        if (line.StartsWith(ReadyPrefix, StringComparison.Ordinal) && int.TryParse(line[ReadyPrefix.Length..], out var number))
            port.TrySetResult(number);
    }

    private void OnExited(TaskCompletionSource<int> port)
    {
        var code = SafeExitCode();
        port.TrySetException(new InvalidOperationException($"The backend exited with code {code} before it was ready.\n{log.Tail(8)}"));
        if (!_stopping)
        {
            Api = null;
            Set(BackendState.Failed, $"The backend exited with code {code}.\n{log.Tail(8)}");
        }
    }

    private int? SafeExitCode()
    {
        try { return _process?.ExitCode; }
        catch (InvalidOperationException) { return null; }
    }

    private static string LastLines(string text, int count) =>
        string.Join("\n", text.Split('\n').Select(l => l.TrimEnd()).Where(l => l.Length > 0).TakeLast(count));

    private void Set(BackendState state, string? message) => _post(() =>
    {
        State = state;
        Message = message;
    });
}
