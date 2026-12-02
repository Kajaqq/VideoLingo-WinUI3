using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using VideoLingo.Desktop.Pages;
using VideoLingo.Desktop.Services;

namespace VideoLingo.Desktop;

public sealed partial class MainWindow : Window
{
    private static readonly Dictionary<string, Type> Pages = new()
    {
        ["Project"] = typeof(ProjectPage),
        ["Process"] = typeof(ProcessPage),
        ["Review"] = typeof(ReviewPage),
        ["Results"] = typeof(ResultsPage),
        ["Log"] = typeof(LogPage),
        ["Settings"] = typeof(SettingsPage),
    };

    private bool _closing;
    private BackendState _shownState = (BackendState)(-1);

    private static AppServices Services => App.Services;

    public MainWindow()
    {
        InitializeComponent();
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(TitleBar);
        SystemBackdrop = new MicaBackdrop();
        AppWindow.SetIcon(Path.Combine(AppContext.BaseDirectory, "Assets", "VideoLingo.ico"));
        AppWindow.Resize(new Windows.Graphics.SizeInt32(1320, 860));
        AppWindow.Closing += OnClosing;

        Services.Backend.PropertyChanged += (_, _) => UpdateBackendBar();
        UpdateBackendBar();
        Nav.SelectedItem = Nav.MenuItems[0];
    }

    /// <summary>Show a page by its tag (Project, Process, Review, Results, Log, Settings).</summary>
    public void Navigate(string tag)
    {
        var item = Nav.MenuItems.Concat(Nav.FooterMenuItems).OfType<NavigationViewItem>()
            .FirstOrDefault(i => (string?)i.Tag == tag);
        if (tag == "Settings")
            Nav.SelectedItem = Nav.SettingsItem;
        else if (item is not null)
            Nav.SelectedItem = item;
    }

    // ------------
    // setup wizard
    // ------------

    /// <summary>Open the setup wizard over the blurred window; the backend is started when it closes.</summary>
    public async void ShowSetup()
    {
        if (Wizard.Visibility == Visibility.Visible)
            return;
        Nav.IsEnabled = false;
        Wizard.Visibility = Visibility.Visible;
        UpdateBackendBar();
        await Wizard.OpenAsync();
    }

    private void Wizard_Closed(bool completed)
    {
        Wizard.Visibility = Visibility.Collapsed;
        Nav.IsEnabled = true;
        if (completed)
        {
            Services.Settings.SetupCompleted = true;
            Services.Settings.Save();
        }
        Navigate("Project");
        UpdateBackendBar();
        if (Services.Backend.State is BackendState.Stopped)
            _ = Services.Backend.StartAsync();
    }

    private void Nav_SelectionChanged(NavigationView sender, NavigationViewSelectionChangedEventArgs args)
    {
        var tag = args.IsSettingsSelected ? "Settings" : (args.SelectedItem as NavigationViewItem)?.Tag as string;
        if (tag is not null && Pages.TryGetValue(tag, out var page) && ContentFrame.CurrentSourcePageType != page)
            ContentFrame.Navigate(page);
    }

    // ------------
    // backend status
    // ------------

    private void UpdateBackendBar()
    {
        var backend = Services.Backend;
        var entered = backend.State != _shownState;
        _shownState = backend.State;
        // The wizard shows the install itself; the banner comes back when it closes
        if (Wizard.Visibility == Visibility.Visible)
        {
            BackendBar.IsOpen = false;
            return;
        }
        BackendAction.Visibility = Visibility.Visible;
        switch (backend.State)
        {
            case BackendState.Installing:
                Show(InfoBarSeverity.Informational, Loc.Get("BackendInstalling"), Loc.Get("BackendInstallingMessage"), null);
                if (entered)
                    Navigate("Log");
                break;
            case BackendState.Ready:
                BackendBar.IsOpen = false;
                return;
            case BackendState.Starting:
                Show(InfoBarSeverity.Informational, Loc.Get("BackendStarting"), Loc.Get("BackendStartingMessage"), null);
                break;
            case BackendState.Stopped:
                Show(InfoBarSeverity.Warning, Loc.Get("BackendStopped"), "", Loc.Get("BackendStart"));
                break;
            case BackendState.RepoMissing:
                Show(InfoBarSeverity.Error, Loc.Get("BackendRepoMissing"), Loc.Get("BackendRepoMissingMessage"), Loc.Get("OpenSettings"));
                break;
            case BackendState.NotInstalled:
                Show(InfoBarSeverity.Error, Loc.Get("BackendNotInstalled"),
                     Loc.Format("BackendNotInstalledMessage", backend.Message), Loc.Get("BackendInstall"));
                break;
            case BackendState.Failed:
                Show(InfoBarSeverity.Error, Loc.Get("BackendFailed"), backend.Message ?? "", Loc.Get("BackendRestart"));
                break;
        }
    }

    private void Show(InfoBarSeverity severity, string title, string message, string? action)
    {
        BackendBar.Severity = severity;
        BackendBar.Title = title;
        BackendBar.Message = message;
        BackendAction.Content = action;
        BackendAction.Visibility = action is null ? Visibility.Collapsed : Visibility.Visible;
        BackendBar.IsOpen = true;
    }

    private async void BackendAction_Click(object sender, RoutedEventArgs e)
    {
        switch (Services.Backend.State)
        {
            case BackendState.RepoMissing:
                Navigate("Settings");
                break;
            case BackendState.NotInstalled:
                await Services.Backend.StartAsync(install: true);
                break;
            default:
                await Services.Backend.StartAsync();
                break;
        }
    }

    // ------------
    // closing: stop the backend first
    // ------------

    private async void OnClosing(AppWindow sender, AppWindowClosingEventArgs args)
    {
        if (_closing)
            return;
        args.Cancel = true;
        _closing = true;
        try
        {
            var stop = Services.Backend.StopAsync();
            await Task.WhenAny(stop, Task.Delay(TimeSpan.FromSeconds(10)));
        }
        finally
        {
            Services.Backend.Kill();
            Close();
        }
    }
}
