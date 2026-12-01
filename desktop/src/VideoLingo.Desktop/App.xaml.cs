using Microsoft.UI.Xaml;
using VideoLingo.Desktop.Services;

namespace VideoLingo.Desktop;

public partial class App : Application
{
    public static AppServices Services { get; } = new();
    public static MainWindow? Window { get; private set; }

    public App()
    {
        InitializeComponent();
        UnhandledException += (_, e) =>
        {
            Services.Log.Add($"[app] {e.Exception}");
            e.Handled = true;
        };
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        Window = new MainWindow();
        Services.Attach(Window.DispatcherQueue);
        Window.Activate();
        _ = Services.Backend.StartAsync();
    }
}
