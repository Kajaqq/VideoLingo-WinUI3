using VideoLingo.Client;

namespace VideoLingo.Client.Tests;

public class SetupTests
{
    [Fact]
    public void ParsesNvidiaSmiLines()
    {
        var gpus = GpuInfo.ParseNvidiaSmi("NVIDIA GeForce RTX 5060 Ti, 12.0, 610.88\r\nQuadro P1000, 6.1, 552.22\r\n\r\n");

        Assert.Equal(2, gpus.Count);
        Assert.Equal("NVIDIA GeForce RTX 5060 Ti", gpus[0].Name);
        Assert.Equal(new Version(12, 0), gpus[0].ComputeCapability);
        Assert.Equal("cu128", gpus[0].TorchBuild);
        Assert.False(gpus[0].DriverNeedsUpdate);
        Assert.Equal("cu126", gpus[1].TorchBuild);
        Assert.Equal("12.6", gpus[1].CudaVersion);
        Assert.True(gpus[1].DriverNeedsUpdate);
    }

    [Theory]
    [InlineData("12.0", "cu128")]
    [InlineData("7.0", "cu128")]
    [InlineData("6.1", "cu126")]
    [InlineData("5.0", "cu126")]
    [InlineData("3.5", null)]
    public void PicksTorchBuildByComputeCapability(string capability, string? expected)
    {
        var gpu = Assert.Single(GpuInfo.ParseNvidiaSmi($"Some GPU, {capability}, 580.10"));
        Assert.Equal(expected, gpu.TorchBuild);
        Assert.Equal(expected is not null, gpu.IsCudaCapable);
    }

    [Fact]
    public void Cu126DriverMinimumIsLower()
    {
        var gpu = Assert.Single(GpuInfo.ParseNvidiaSmi("GeForce GTX 1080, 6.1, 566.36"));
        Assert.False(gpu.DriverNeedsUpdate);
    }

    [Fact]
    public void UnknownComputeCapabilityCountsAsCapable()
    {
        var gpu = Assert.Single(GpuInfo.ParseNvidiaSmi("Tesla T4, [N/A], 580.10"));
        Assert.Null(gpu.ComputeCapability);
        Assert.Equal("cu128", gpu.TorchBuild);
    }

    [Fact]
    public void SkipsUnreadableLines()
    {
        Assert.Empty(GpuInfo.ParseNvidiaSmi("NVIDIA-SMI has failed because it couldn't communicate with the driver."));
        Assert.Empty(GpuInfo.ParseNvidiaSmi(""));
    }

    [Theory]
    [InlineData(false, false, false, "cu128", "run start.py --install")]
    [InlineData(true, false, false, "cu128", "run start.py --install --local-asr --torch cu128")]
    [InlineData(true, false, false, "cu126", "run start.py --install --local-asr --torch cu126")]
    [InlineData(false, true, false, "cpu", "run start.py --install --local-asr --whisperx --torch cpu")]
    [InlineData(false, false, true, "cpu", "run start.py --install --demucs --torch cpu")]
    [InlineData(true, true, true, "cu128", "run start.py --install --local-asr --whisperx --demucs --torch cu128")]
    public void BuildsInstallArguments(bool localAsr, bool whisperX, bool demucs, string torch, string expected) =>
        Assert.Equal(expected, new SetupChoices(localAsr, whisperX, demucs, torch).InstallArguments());

    [Theory]
    [InlineData("uv 0.9.5 (d5f39331a 2025-10-21)\n", "0.9.5")]
    [InlineData("uv 0.4.0", "0.4.0")]
    [InlineData("something else", null)]
    public void ParsesUvVersion(string output, string? expected) =>
        Assert.Equal(expected, SetupChoices.ParseUvVersion(output));
}
