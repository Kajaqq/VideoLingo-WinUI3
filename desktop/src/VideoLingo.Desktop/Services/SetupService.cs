using System.ComponentModel;
using System.Diagnostics;
using System.Text;
using VideoLingo.Client;

namespace VideoLingo.Desktop.Services;

/// <summary>
/// What the first-start wizard looks at and installs outside the repository: uv (found on PATH or in the
/// installer's usual folders, installed with Astral's script) and NVIDIA GPUs (nvidia-smi).
/// </summary>
public static class SetupService
{
    /// <summary>The command Astral documents for installing uv on Windows.</summary>
    public const string UvInstallCommand = "irm https://astral.sh/uv/install.ps1 | iex";

    /// <summary>
    /// Full path of uv.exe: the process PATH, then the user and machine PATH from the registry (they change
    /// when uv is installed while the app runs), then the folders the uv installer, winget and cargo use.
    /// </summary>
    public static string? FindUv()
    {
        var folders = new List<string>();
        foreach (var path in new[]
                 {
                     Environment.GetEnvironmentVariable("PATH"),
                     Environment.GetEnvironmentVariable("PATH", EnvironmentVariableTarget.User),
                     Environment.GetEnvironmentVariable("PATH", EnvironmentVariableTarget.Machine),
                 })
        {
            if (!string.IsNullOrEmpty(path))
                folders.AddRange(path.Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries));
        }
        var home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        var local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        if (Environment.GetEnvironmentVariable("XDG_BIN_HOME") is { Length: > 0 } xdg)
            folders.Add(xdg);
        folders.Add(Path.Combine(home, ".local", "bin"));
        folders.Add(Path.Combine(home, ".cargo", "bin"));
        folders.Add(Path.Combine(local, "Microsoft", "WinGet", "Links"));

        foreach (var folder in folders)
        {
            try
            {
                var candidate = Path.Combine(Environment.ExpandEnvironmentVariables(folder.Trim('"')), "uv.exe");
                if (File.Exists(candidate))
                    return candidate;
            }
            catch (ArgumentException)
            {
                // a malformed PATH entry
            }
        }
        return null;
    }

    /// <summary>The uv command for child processes: its full path when found, else plain "uv".</summary>
    public static string UvCommand => FindUv() ?? "uv";

    /// <summary>`uv --version` ("0.9.5"), or null when it does not run.</summary>
    public static async Task<string?> UvVersionAsync(string uv)
    {
        var result = await RunAsync(uv, "--version", TimeSpan.FromSeconds(20));
        return result is { Code: 0 } ? SetupChoices.ParseUvVersion(result.Output) : null;
    }

    /// <summary>NVIDIA GPUs from nvidia-smi (installed with the driver); empty when there is none or it fails.</summary>
    public static async Task<IReadOnlyList<GpuInfo>> DetectGpusAsync()
    {
        foreach (var smi in new[] { "nvidia-smi", Path.Combine(Environment.SystemDirectory, "nvidia-smi.exe") })
        {
            var result = await RunAsync(smi, GpuInfo.QueryArguments, TimeSpan.FromSeconds(20));
            if (result is { Code: 0 })
                return GpuInfo.ParseNvidiaSmi(result.Output);
        }
        return [];
    }

    /// <summary>
    /// Runs Astral's uv installer in a hidden PowerShell in a kill-on-close job, with its output on the
    /// Log page: null when it succeeded and uv is found afterwards, otherwise why not.
    /// </summary>
    public static async Task<string?> InstallUvAsync(LogBuffer log)
    {
        var start = new ProcessStartInfo("powershell.exe",
            $"-NoProfile -NonInteractive -ExecutionPolicy ByPass -Command \"{UvInstallCommand}\"")
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };
        log.Add($"[setup] Installing uv: powershell -ExecutionPolicy ByPass -c \"{UvInstallCommand}\"");
        using var job = new JobObject();
        try
        {
            using var process = new Process { StartInfo = start };
            process.OutputDataReceived += (_, e) => { if (e.Data is not null) log.Add(e.Data); };
            process.ErrorDataReceived += (_, e) => { if (e.Data is not null) log.Add(e.Data); };
            process.Start();
            job.Add(process);
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            await process.WaitForExitAsync();
            log.Add($"[setup] The uv installer exited with code {process.ExitCode}.");
            if (process.ExitCode != 0)
                return $"The uv installer failed with exit code {process.ExitCode}.\n{log.Tail(6)}";
        }
        catch (Win32Exception ex)
        {
            return $"powershell.exe: {ex.Message}";
        }
        return FindUv() is null ? "uv was installed, but uv.exe was not found. Restart the app or add it to PATH." : null;
    }

    // ------------
    // helpers
    // ------------

    private sealed record RunResult(int Code, string Output);

    private static async Task<RunResult?> RunAsync(string file, string arguments, TimeSpan timeout)
    {
        var start = new ProcessStartInfo(file, arguments)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
        };
        try
        {
            using var process = Process.Start(start)!;
            var output = process.StandardOutput.ReadToEndAsync();
            _ = process.StandardError.ReadToEndAsync();
            using var cts = new CancellationTokenSource(timeout);
            try
            {
                await process.WaitForExitAsync(cts.Token);
            }
            catch (OperationCanceledException)
            {
                process.Kill(entireProcessTree: true);
                return null;
            }
            return new RunResult(process.ExitCode, await output);
        }
        catch (Win32Exception)
        {
            return null; // not installed
        }
    }
}
