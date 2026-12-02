using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using VideoLingo.Client;
using VideoLingo.Desktop.Services;
using Windows.Storage.Pickers;

namespace VideoLingo.Desktop.Controls;

/// <summary>
/// The first-start setup wizard, shown over the blurred main window: checks the VideoLingo folder, uv (and
/// installs it on request) and the NVIDIA GPU, asks for the optional local features, then installs them
/// with `uv run start.py --install …` through BackendHost, which starts the backend afterwards.
/// </summary>
public sealed partial class SetupWizard : UserControl
{
    private enum Step { Environment, Features, Installing, Done }

    private Step _step;
    private bool _busy;
    private string? _repo;
    private string? _uv;
    private IReadOnlyList<GpuInfo> _gpus = [];
    private bool _detected;

    private static AppServices Services => App.Services;

    /// <summary>Raised when the wizard closes: true after a successful install or Skip.</summary>
    public event Action<bool>? Closed;

    public SetupWizard()
    {
        InitializeComponent();
        LogLines.ItemsSource = Services.Log.Lines;
        // The check boxes hold a title and a description; screen readers get the title
        AutomationProperties.SetName(LocalAsrBox, LocalAsrTitle.Text);
        AutomationProperties.SetName(WhisperXBox, WhisperXTitle.Text);
        AutomationProperties.SetName(DemucsBox, DemucsTitle.Text);
    }

    /// <summary>Start over at the first step and look at the computer again.</summary>
    public async Task OpenAsync()
    {
        Services.Log.Flushed += ScrollToEnd;
        Go(Step.Environment);
        await DetectAsync();
        NextButton.Focus(FocusState.Programmatic);
    }

    private void Close(bool completed)
    {
        Services.Log.Flushed -= ScrollToEnd;
        Closed?.Invoke(completed);
    }

    // ------------
    // detection
    // ------------

    private static bool UsesCustomPython
    {
        get
        {
            var python = Environment.GetEnvironmentVariable("VIDEOLINGO_PYTHON") is { Length: > 0 } fromEnv ? fromEnv : Services.Settings.PythonPath;
            return !string.IsNullOrWhiteSpace(python) && File.Exists(python);
        }
    }

    private bool CudaCapable => _gpus.Any(g => g.IsCudaCapable);

    /// <summary>The GPU the PyTorch build is chosen for: the first that CUDA supports, else the first.</summary>
    private GpuInfo? BestGpu => _gpus.FirstOrDefault(g => g.IsCudaCapable) ?? _gpus.FirstOrDefault();

    private async Task DetectAsync()
    {
        _detected = false;
        _busy = true;
        UpdateButtons();
        ShowRepo();
        UvDetail.Text = Loc.Get("SetupChecking");
        GpuDetail.Text = Loc.Get("SetupChecking");
        SetRing(UvIcon, UvRing, true);
        SetRing(GpuIcon, GpuRing, true);

        var gpus = SetupService.DetectGpusAsync();
        await RefreshUvAsync();
        _gpus = await gpus;
        SetRing(GpuIcon, GpuRing, false);
        ShowGpu();

        _busy = false;
        _detected = true;
        UpdateButtons();
    }

    private void ShowRepo()
    {
        _repo = Services.Settings.ResolveRepo();
        if (_repo is null)
        {
            SetIcon(RepoIcon, "", "SystemFillColorCriticalBrush");
            RepoDetail.Text = Loc.Get("SetupRepoMissing");
        }
        else
        {
            SetIcon(RepoIcon, "", "SystemFillColorSuccessBrush");
            RepoDetail.Text = _repo;
        }
    }

    private async Task RefreshUvAsync()
    {
        SetRing(UvIcon, UvRing, true);
        _uv = SetupService.FindUv();
        var version = _uv is null ? null : await SetupService.UvVersionAsync(_uv);
        SetRing(UvIcon, UvRing, false);
        if (_uv is not null && version is not null)
        {
            SetIcon(UvIcon, "", "SystemFillColorSuccessBrush");
            UvDetail.Text = Loc.Format("SetupUvFound", version, _uv);
            UvButton.Visibility = Visibility.Collapsed;
        }
        else
        {
            _uv = null;
            var optional = UsesCustomPython;
            SetIcon(UvIcon, optional ? "" : "", optional ? "SystemFillColorAttentionBrush" : "SystemFillColorCautionBrush");
            UvDetail.Text = Loc.Format("SetupUvMissing", SetupService.UvInstallCommand);
            UvButton.Visibility = Visibility.Visible;
        }
    }

    private void ShowGpu()
    {
        var best = BestGpu;
        if (best is null)
        {
            SetIcon(GpuIcon, "", "SystemFillColorCautionBrush");
            GpuDetail.Text = Loc.Get("SetupGpuNone");
        }
        else if (!best.IsCudaCapable)
        {
            SetIcon(GpuIcon, "", "SystemFillColorCautionBrush");
            GpuDetail.Text = Loc.Format("SetupGpuTooOld", best.Name, best.ComputeCapability, GpuInfo.MinComputeCapability);
        }
        else
        {
            SetIcon(GpuIcon, "", "SystemFillColorSuccessBrush");
            GpuDetail.Text = Loc.Format("SetupGpuCuda", best.Name, best.CudaVersion, best.DriverVersion?.ToString() ?? "?");
        }

        // Features page: the slowness warning, or a driver update hint
        // Any NVIDIA GPU may try CUDA; it is the default only for one that passes the check
        CudaSwitch.IsEnabled = _gpus.Count > 0;
        CudaSwitch.IsOn = CudaCapable;
        CudaSwitch.OnContent = Loc.Format("SetupCudaOn", best?.CudaVersion ?? "12.8");
        if (!CudaCapable)
        {
            GpuBar.Severity = InfoBarSeverity.Warning;
            GpuBar.Title = Loc.Get("SetupNoCudaTitle");
            GpuBar.Message = Loc.Get("SetupNoCudaMessage");
        }
        else if (best!.DriverNeedsUpdate)
        {
            GpuBar.Severity = InfoBarSeverity.Warning;
            GpuBar.Title = Loc.Get("SetupDriverTitle");
            GpuBar.Message = Loc.Format("SetupDriverMessage", best.DriverVersion, best.CudaVersion, best.MinDriverVersion);
        }
        else
        {
            GpuBar.Severity = InfoBarSeverity.Success;
            GpuBar.Title = Loc.Get("SetupCudaTitle");
            GpuBar.Message = Loc.Format(best.TorchBuild == "cu126" ? "SetupCudaLegacyMessage" : "SetupCudaMessage", best.Name);
        }
        GpuBar.IsOpen = true;
    }

    private static void SetRing(FontIcon icon, ProgressRing ring, bool active)
    {
        ring.IsActive = active;
        ring.Visibility = active ? Visibility.Visible : Visibility.Collapsed;
        icon.Visibility = active ? Visibility.Collapsed : Visibility.Visible;
    }

    private static void SetIcon(FontIcon icon, string glyph, string brush)
    {
        icon.Glyph = glyph;
        icon.Foreground = (Brush)Application.Current.Resources[brush];
    }

    // ------------
    // environment actions
    // ------------

    private async void BrowseRepo_Click(object sender, RoutedEventArgs e)
    {
        var picker = Shell.WithWindow(new FolderPicker());
        picker.FileTypeFilter.Add("*");
        if (await picker.PickSingleFolderAsync() is not { } folder)
            return;
        if (!AppSettings.IsRepo(folder.Path))
        {
            ShowRepo();
            SetIcon(RepoIcon, "", "SystemFillColorCriticalBrush");
            RepoDetail.Text = Loc.Get("SettingsRepoInvalid");
            UpdateButtons();
            return;
        }
        Services.Settings.RepoPath = folder.Path;
        Services.Settings.Save();
        ShowRepo();
        UpdateButtons();
    }

    private async void InstallUv_Click(object sender, RoutedEventArgs e)
    {
        _busy = true;
        UpdateButtons();
        EnvironmentBar.IsOpen = false;
        SetRing(UvIcon, UvRing, true);
        UvDetail.Text = Loc.Get("SetupUvInstalling");
        var failed = await SetupService.InstallUvAsync(Services.Log);
        await RefreshUvAsync();
        if (failed is not null)
        {
            EnvironmentBar.Severity = InfoBarSeverity.Error;
            EnvironmentBar.Title = Loc.Get("SetupUvFailed");
            EnvironmentBar.Message = failed;
            EnvironmentBar.IsOpen = true;
        }
        _busy = false;
        UpdateButtons();
    }

    // ------------
    // features
    // ------------

    private void Feature_Changed(object sender, RoutedEventArgs e)
    {
        // WhisperX runs on top of local ASR
        if (WhisperXBox.IsChecked == true)
        {
            LocalAsrBox.IsChecked = true;
            LocalAsrBox.IsEnabled = false;
        }
        else
        {
            LocalAsrBox.IsEnabled = !UsesCustomPython;
        }
        // The PyTorch build only matters when a local feature is installed
        var extras = LocalAsrBox.IsChecked == true || WhisperXBox.IsChecked == true || DemucsBox.IsChecked == true;
        CudaSwitch.Visibility = extras && !UsesCustomPython ? Visibility.Visible : Visibility.Collapsed;
        UpdateButtons();
    }

    private SetupChoices Choices() => new(
        LocalAsrBox.IsChecked == true,
        WhisperXBox.IsChecked == true,
        DemucsBox.IsChecked == true,
        _gpus.Count > 0 && CudaSwitch.IsOn ? BestGpu?.TorchBuild ?? "cu128" : "cpu");

    // ------------
    // install
    // ------------

    private async Task InstallAsync()
    {
        var choices = Choices();
        Go(Step.Installing);
        InstallBar.IsOpen = false;
        InstallProgress.Visibility = Visibility.Visible;
        InstallText.Text = Loc.Get(choices.HasExtras ? "SetupInstallingExtras" : "SetupInstallingBase");
        _busy = true;
        UpdateButtons();

        Services.Log.Add($"[setup] {(UsesCustomPython ? "Starting the backend with the configured Python" : "uv " + choices.InstallArguments())}");
        await Services.Backend.StartAsync(installArguments: UsesCustomPython ? null : choices.InstallArguments());

        _busy = false;
        InstallProgress.Visibility = Visibility.Collapsed;
        if (Services.Backend.State == BackendState.Ready)
        {
            DoneHint.Text = DoneHintText(choices);
            Go(Step.Done);
            return;
        }
        InstallText.Text = Loc.Get("SetupInstallFailedText");
        InstallBar.Title = Loc.Get("SetupInstallFailed");
        InstallBar.Message = Services.Backend.Message ?? "";
        InstallBar.IsOpen = true;
        UpdateButtons();
    }

    private static string DoneHintText(SetupChoices choices)
    {
        var hints = new List<string>();
        if (choices.WhisperX)
            hints.Add(Loc.Get("SetupDoneWhisperX"));
        else if (choices.NeedsLocalAsr)
            hints.Add(Loc.Get("SetupDoneLocalAsr"));
        if (choices.Demucs)
            hints.Add(Loc.Get("SetupDoneDemucs"));
        hints.Add(Loc.Get("SetupDoneRerun"));
        return string.Join("\n\n", hints);
    }

    // ------------
    // navigation
    // ------------

    private void Go(Step step)
    {
        _step = step;
        EnvironmentPanel.Visibility = step == Step.Environment ? Visibility.Visible : Visibility.Collapsed;
        FeaturesPanel.Visibility = step == Step.Features ? Visibility.Visible : Visibility.Collapsed;
        InstallPanel.Visibility = step == Step.Installing ? Visibility.Visible : Visibility.Collapsed;
        DonePanel.Visibility = step == Step.Done ? Visibility.Visible : Visibility.Collapsed;
        StepTitle.Text = Loc.Get(step switch
        {
            Step.Environment => "SetupEnvironmentTitle",
            Step.Features => "SetupFeaturesTitle",
            Step.Installing => "SetupInstallTitle",
            _ => "SetupDoneTitle",
        });
        StepCounter.Text = Loc.Format("SetupStepCounter", (int)step + 1, 4);

        if (step == Step.Features)
        {
            var custom = UsesCustomPython;
            PythonBar.Title = Loc.Get("SetupCustomPythonTitle");
            PythonBar.Message = Loc.Get("SetupCustomPythonMessage");
            PythonBar.IsOpen = custom;
            WhisperXBox.IsEnabled = DemucsBox.IsEnabled = !custom;
            Feature_Changed(this, new RoutedEventArgs());
        }
        UpdateButtons();
    }

    private void UpdateButtons()
    {
        var failed = _step == Step.Installing && !_busy;
        SkipButton.Visibility = _step is Step.Environment or Step.Features || failed ? Visibility.Visible : Visibility.Collapsed;
        BackButton.Visibility = _step == Step.Features || failed ? Visibility.Visible : Visibility.Collapsed;
        NextButton.Visibility = _step == Step.Installing && _busy ? Visibility.Collapsed : Visibility.Visible;
        NextButton.Content = Loc.Get(_step switch
        {
            Step.Environment => "SetupNext",
            Step.Features => "SetupInstall",
            Step.Installing => "SetupRetry",
            _ => "SetupGetStarted",
        });
        NextButton.IsEnabled = !_busy && _step switch
        {
            Step.Environment => _detected && _repo is not null && (_uv is not null || UsesCustomPython),
            _ => true,
        };
        SkipButton.IsEnabled = BackButton.IsEnabled = !_busy;
        RepoButton.IsEnabled = UvButton.IsEnabled = !_busy;
    }

    private async void Next_Click(object sender, RoutedEventArgs e)
    {
        switch (_step)
        {
            case Step.Environment:
                Go(Step.Features);
                break;
            case Step.Features:
            case Step.Installing:
                await InstallAsync();
                break;
            case Step.Done:
                Close(true);
                break;
        }
    }

    private void Back_Click(object sender, RoutedEventArgs e) =>
        Go(_step == Step.Features ? Step.Environment : Step.Features);

    private void Skip_Click(object sender, RoutedEventArgs e) => Close(true);

    private void ScrollToEnd()
    {
        var lines = Services.Log.Lines;
        if (_step == Step.Installing && lines.Count > 0)
            LogLines.ScrollIntoView(lines[^1]);
    }
}
