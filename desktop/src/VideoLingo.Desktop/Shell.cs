using System.Diagnostics;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace VideoLingo.Desktop;

/// <summary>Small helpers for Explorer, dialogs and pickers.</summary>
public static class Shell
{
    public static void OpenFolder(string path) =>
        Process.Start(new ProcessStartInfo { FileName = "explorer.exe", Arguments = $"\"{path}\"", UseShellExecute = true });

    public static void ShowInFolder(string file) =>
        Process.Start(new ProcessStartInfo { FileName = "explorer.exe", Arguments = $"/select,\"{file}\"", UseShellExecute = true });

    public static void OpenFile(string file) =>
        Process.Start(new ProcessStartInfo { FileName = file, UseShellExecute = true });

    public static nint WindowHandle => WinRT.Interop.WindowNative.GetWindowHandle(App.Window!);

    public static T WithWindow<T>(T picker)
    {
        WinRT.Interop.InitializeWithWindow.Initialize(picker!, WindowHandle);
        return picker;
    }

    public static async Task<ContentDialogResult> ShowDialogAsync(XamlRoot root, string title, object content,
        string closeText, string? primaryText = null, string? secondaryText = null)
    {
        var dialog = new ContentDialog
        {
            XamlRoot = root,
            Title = title,
            Content = content,
            CloseButtonText = closeText,
            PrimaryButtonText = primaryText ?? "",
            SecondaryButtonText = secondaryText ?? "",
            DefaultButton = primaryText is null ? ContentDialogButton.Close : ContentDialogButton.Primary,
        };
        return await dialog.ShowAsync();
    }

    public static Task ShowErrorAsync(XamlRoot root, string title, Exception error) =>
        ShowDialogAsync(root, title, new TextBlock
        {
            Text = error is Client.ApiException api ? api.Detail : error.Message,
            TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true,
        }, Loc.Get("Ok"));
}
