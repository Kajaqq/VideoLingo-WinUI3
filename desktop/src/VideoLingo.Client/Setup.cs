using System.Globalization;

namespace VideoLingo.Client;

/// <summary>One NVIDIA GPU as reported by `nvidia-smi --query-gpu=name,compute_cap,driver_version --format=csv,noheader`.</summary>
public sealed record GpuInfo(string Name, Version? ComputeCapability, Version? DriverVersion)
{
    /// <summary>PyTorch 2.8 cu128 wheels run on Volta (7.0) and newer.</summary>
    public static readonly Version Cu128MinComputeCapability = new(7, 0);

    /// <summary>PyTorch 2.8 cu126 wheels still cover Maxwell (5.0) and Pascal.</summary>
    public static readonly Version MinComputeCapability = new(5, 0);

    /// <summary>
    /// The start.py --torch build for this GPU: cu128 from Volta on (also when the compute capability is
    /// unknown, from an old nvidia-smi), cu126 for Maxwell and Pascal, null when it is too old for either.
    /// </summary>
    public string? TorchBuild =>
        ComputeCapability is null || ComputeCapability >= Cu128MinComputeCapability ? "cu128"
        : ComputeCapability >= MinComputeCapability ? "cu126"
        : null;

    public bool IsCudaCapable => TorchBuild is not null;

    /// <summary>"12.8" or "12.6": the CUDA version of <see cref="TorchBuild"/>.</summary>
    public string? CudaVersion => TorchBuild switch { "cu128" => "12.8", "cu126" => "12.6", _ => null };

    /// <summary>Oldest Windows driver for the CUDA version of <see cref="TorchBuild"/>.</summary>
    public Version MinDriverVersion => TorchBuild == "cu126" ? new(560, 76) : new(570, 65);

    public bool DriverNeedsUpdate => DriverVersion is not null && DriverVersion < MinDriverVersion;

    public const string QueryArguments = "--query-gpu=name,compute_cap,driver_version --format=csv,noheader";

    /// <summary>Parses the CSV lines of <see cref="QueryArguments"/>; skips lines it cannot read.</summary>
    public static IReadOnlyList<GpuInfo> ParseNvidiaSmi(string output)
    {
        var gpus = new List<GpuInfo>();
        foreach (var raw in output.Split('\n'))
        {
            var line = raw.Trim();
            if (line.Length == 0)
                continue;
            // The name may contain commas; the last two fields never do
            var parts = line.Split(',');
            if (parts.Length < 3)
                continue;
            var name = string.Join(",", parts[..^2]).Trim();
            if (name.Length == 0 || name.StartsWith("name", StringComparison.OrdinalIgnoreCase))
                continue;
            gpus.Add(new GpuInfo(name, ParseVersion(parts[^2]), ParseVersion(parts[^1])));
        }
        return gpus;
    }

    private static Version? ParseVersion(string text)
    {
        text = text.Trim();
        if (!text.Contains('.'))
            text += ".0";
        return Version.TryParse(text, out var version) ? version : null;
    }
}

/// <summary>
/// What the first-start wizard installs: the optional extras of start.py and the PyTorch build
/// (cu128, cu126 or cpu; see <see cref="GpuInfo.TorchBuild"/>).
/// </summary>
public sealed record SetupChoices(bool LocalAsr, bool WhisperX, bool Demucs, string Torch)
{
    /// <summary>WhisperX runs on top of local ASR, as `start.py --whisperx` does.</summary>
    public bool NeedsLocalAsr => LocalAsr || WhisperX;

    public bool HasExtras => NeedsLocalAsr || Demucs;

    /// <summary>Arguments for uv: `run start.py --install` with the extras and, when there are any, the PyTorch build.</summary>
    public string InstallArguments()
    {
        var args = new List<string> { "run", "start.py", "--install" };
        if (NeedsLocalAsr)
            args.Add("--local-asr");
        if (WhisperX)
            args.Add("--whisperx");
        if (Demucs)
            args.Add("--demucs");
        if (HasExtras)
            args.AddRange(["--torch", Torch]);
        return string.Join(" ", args);
    }

    /// <summary>`uv --version` prints "uv 0.9.5 (abc 2025-10-01)"; this returns "0.9.5".</summary>
    public static string? ParseUvVersion(string output)
    {
        var parts = output.Trim().Split(' ', StringSplitOptions.RemoveEmptyEntries);
        return parts.Length >= 2 && parts[0] == "uv" ? parts[1] : null;
    }
}
