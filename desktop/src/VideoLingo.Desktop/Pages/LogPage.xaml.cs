using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;
using Windows.ApplicationModel.DataTransfer;

namespace VideoLingo.Desktop.Pages;

/// <summary>The backend's console output.</summary>
public sealed partial class LogPage : Page
{
    public LogPage()
    {
        InitializeComponent();
        Lines.ItemsSource = App.Services.Log.Lines;
    }

    protected override void OnNavigatedTo(NavigationEventArgs e)
    {
        App.Services.Log.Flushed += ScrollToEnd;
        ScrollToEnd();
    }

    protected override void OnNavigatedFrom(NavigationEventArgs e) => App.Services.Log.Flushed -= ScrollToEnd;

    private void ScrollToEnd()
    {
        var lines = App.Services.Log.Lines;
        if (FollowSwitch.IsOn && lines.Count > 0)
            Lines.ScrollIntoView(lines[^1]);
    }

    private void Copy_Click(object sender, RoutedEventArgs e)
    {
        var selected = Lines.SelectedItems.Cast<string>().ToList();
        var text = string.Join(Environment.NewLine, selected.Count > 0 ? selected : App.Services.Log.Lines);
        var package = new DataPackage();
        package.SetText(text);
        Clipboard.SetContent(package);
    }

    private void Clear_Click(object sender, RoutedEventArgs e) => App.Services.Log.Clear();

    private void OpenRepo_Click(object sender, RoutedEventArgs e)
    {
        var repo = App.Services.Backend.Repo ?? App.Services.Settings.ResolveRepo();
        if (repo is not null)
            Shell.OpenFolder(repo);
    }
}
