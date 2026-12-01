using System.ComponentModel;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Navigation;
using VideoLingo.Client;
using VideoLingo.Desktop.Services;
using Windows.Storage.Pickers;

namespace VideoLingo.Desktop.Pages;

public sealed record Choice(string Value, string Label);

/// <summary>
/// config.yaml settings for recognition, translation and subtitles (no dubbing in v1), saved together
/// with PATCH /settings, plus the desktop app's own backend settings.
/// </summary>
public sealed partial class SettingsPage : Page
{
    // Defaults of core/utils/subtitle_style.py for a config.yaml without `subtitle.style`
    private const int DefaultSourceSize = 15, DefaultTranslationSize = 17;
    private const string DefaultSourceColor = "&HFFFFFF", DefaultTranslationColor = "&H00FFFF";
    private const int DefaultMaxSplit = 20, DefaultMaxLength = 80;

    private readonly SettingsDocument _doc = new();
    private SettingOptions? _options;
    private bool _loading;
    private bool _loaded;

    private static AppServices Services => App.Services;

    public SettingsPage()
    {
        InitializeComponent();
        NavigationCacheMode = NavigationCacheMode.Required;
        RepoPath.Text = Services.Settings.RepoPath ?? "";
        RepoPath.PlaceholderText = Services.Settings.ResolveRepo() ?? "";
        PythonPath.Text = Services.Settings.PythonPath ?? "";
        PythonPath.PlaceholderText = Loc.Get("SettingsPythonPlaceholder");
        Services.Backend.PropertyChanged += Backend_PropertyChanged;
    }

    protected override async void OnNavigatedTo(NavigationEventArgs e)
    {
        if (!_doc.HasChanges)
            await LoadAsync();
    }

    private async void Backend_PropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName == nameof(BackendHost.State) && Services.Backend.State == BackendState.Ready && !_doc.HasChanges)
            await LoadAsync();
        else
            UpdateEnabled();
    }

    // ------------
    // loading
    // ------------

    private async Task LoadAsync()
    {
        UpdateEnabled();
        if (Services.Backend.Api is not { } api)
            return;
        try
        {
            var settings = api.SettingsAsync();
            var options = api.OptionsAsync();
            _doc.Load(await settings);
            _options = await options;
            _loaded = true;
            Populate();
        }
        catch (Exception ex)
        {
            ShowStatus(InfoBarSeverity.Error, Loc.Get("SettingsLoadFailed"), ex);
        }
        UpdateEnabled();
    }

    private void Populate()
    {
        _loading = true;
        try
        {
            SetSecret(ApiKey);
            BaseUrl.Text = _doc.GetString("api.base_url");
            Model.Text = _doc.GetString("api.model");
            LlmJson.IsOn = _doc.GetBool("api.llm_support_json");

            var languages = _options!.RecognitionLanguages.Select(l => new Choice(l.Code, WithoutFlag(l.Label))).ToList();
            LanguageBox.ItemsSource = languages;
            LanguageBox.SelectedItem = languages.FirstOrDefault(c => c.Value == _doc.GetString("whisper.language"));

            SetChoices(Runtime, "whisper.runtime", "local", v => Loc.Get($"Runtime_{v}"));
            SetChoices(LocalBackend, "whisper.backend", "qwen", v => Loc.Get($"Backend_{v}"));
            SetChoices(MaiProvider, "whisper.mai_provider", "azure", v => Loc.Get($"MaiProvider_{v}"));
            SetChoices(BurnMode, "subtitle.sub_video_subtitles", "bilingual", v => Loc.Get($"BurnMode_{v}"));
            SetSecret(ElevenLabsKey);
            SetSecret(OpenRouterKey);
            SetSecret(AzureKey);
            AzureRegion.Text = _doc.GetString("whisper.mai_region");
            Demucs.IsOn = _doc.GetBool("demucs");
            Demucs.IsEnabled = _options.DemucsAvailable;
            DemucsCard.Description = _options.DemucsAvailable ? Loc.Get("SettingsDemucs/Description") : Loc.Get("SettingsDemucsMissing");

            TargetLanguage.Text = _doc.GetString("target_language");
            TranslationStyle.Text = _doc.GetString("translation_style");
            PauseBefore.IsOn = _doc.GetBool("pause_before_translate");
            PauseAfter.IsOn = _doc.GetBool("pause_after_translate");

            MaxSplit.Value = _doc.GetDouble("max_split_length", DefaultMaxSplit);
            MaxLength.Value = _doc.GetDouble("subtitle.max_length", DefaultMaxLength);
            Burn.IsOn = _doc.GetBool("burn_subtitles", true);
            SourceFont.Text = _doc.GetString("subtitle.style.source.font_name");
            SourceSize.Value = _doc.GetDouble("subtitle.style.source.font_size", DefaultSourceSize);
            TranslationFont.Text = _doc.GetString("subtitle.style.translation.font_name");
            TranslationSize.Value = _doc.GetDouble("subtitle.style.translation.font_size", DefaultTranslationSize);
            SetColor(SourceColor, SourceSwatch, _doc.GetString("subtitle.style.source.font_color", DefaultSourceColor));
            SetColor(TranslationColor, TranslationSwatch, _doc.GetString("subtitle.style.translation.font_color", DefaultTranslationColor));
        }
        finally
        {
            _loading = false;
        }
        UpdateVisibility();
        UpdateSaveBar();
    }

    /// <summary>Windows draws flag emoji as two letters ("us English"), so they are left out.</summary>
    private static string WithoutFlag(string label)
    {
        var runes = label.EnumerateRunes().Where(r => r.Value is < 0x1F1E6 or > 0x1F1FF);
        return string.Concat(runes.Select(r => r.ToString())).Trim();
    }

    private void SetChoices(ComboBox box, string key, string fallback, Func<string, string> label)
    {
        var values = _options!.Enums.TryGetValue(key, out var list) ? list : [];
        var choices = values.Select(v => new Choice(v, label(v))).ToList();
        box.ItemsSource = choices;
        var current = _doc.GetString(key, fallback);
        box.SelectedItem = choices.FirstOrDefault(c => c.Value == current);
    }

    private void SetSecret(PasswordBox box)
    {
        var key = (string)box.Tag;
        box.Password = "";
        box.PlaceholderText = _doc.IsSecretSet(key) ? Loc.Get("SettingsSecretSaved") : Loc.Get("SettingsSecretEmpty");
    }

    private static void SetColor(ColorPicker picker, Border swatch, string value)
    {
        var color = AssColor.ToColor(value) ?? Microsoft.UI.Colors.White;
        picker.Color = color;
        swatch.Background = new SolidColorBrush(color);
    }

    private void UpdateVisibility()
    {
        var runtime = _doc.GetString("whisper.runtime", "local");
        var provider = _doc.GetString("whisper.mai_provider", "azure");
        var local = runtime == "local";
        var mai = runtime == "mai";
        BackendCard.Visibility = Show(local);
        WhisperxBar.IsOpen = local && _doc.GetString("whisper.backend", "qwen") == "whisperx" && _options?.WhisperxInstalled == false;
        ElevenLabsCard.Visibility = Show(runtime == "elevenlabs");
        MaiProviderCard.Visibility = Show(mai);
        OpenRouterCard.Visibility = Show(mai && provider == "openrouter");
        AzureKeyCard.Visibility = Show(mai && provider == "azure");
        AzureRegionCard.Visibility = Show(mai && provider == "azure");
        BurnOptions.Visibility = Show(_doc.GetBool("burn_subtitles", true));
    }

    private static Visibility Show(bool visible) => visible ? Visibility.Visible : Visibility.Collapsed;

    private void UpdateEnabled()
    {
        var ready = Services.Backend.State == BackendState.Ready && _loaded;
        ConfigPanel.IsEnabled = ready;
        if (!ready && Services.Backend.State != BackendState.Ready)
            ShowStatus(InfoBarSeverity.Informational, Loc.Get("SettingsWaitingForBackend"), null);
        UpdateSaveBar();
    }

    private void UpdateSaveBar()
    {
        var count = _doc.Changes.Count;
        ChangesText.Text = count == 0 ? "" : Loc.Format("SettingsUnsaved", count);
        SaveButton.IsEnabled = count > 0 && Services.Backend.State == BackendState.Ready;
        RevertButton.IsEnabled = count > 0;
    }

    // ------------
    // edits
    // ------------

    private void Change(string key, System.Text.Json.Nodes.JsonNode? value)
    {
        if (_loading)
            return;
        _doc.Set(key, value);
        UpdateVisibility();
        UpdateSaveBar();
    }

    private void Text_Changed(object sender, TextChangedEventArgs e)
    {
        var box = (TextBox)sender;
        var value = (string)box.Tag == "whisper.mai_region" ? box.Text.Trim() : box.Text;
        Change((string)box.Tag, value);
    }

    private void Secret_Changed(object sender, RoutedEventArgs e)
    {
        var box = (PasswordBox)sender;
        // Empty keeps the saved value: the server never sends secrets back
        Change((string)box.Tag, box.Password.Length > 0 ? box.Password : null);
    }

    private void Toggle_Changed(object sender, RoutedEventArgs e)
    {
        var toggle = (ToggleSwitch)sender;
        Change((string)toggle.Tag, toggle.IsOn);
    }

    private void Number_Changed(NumberBox sender, NumberBoxValueChangedEventArgs args)
    {
        if (!double.IsNaN(args.NewValue))
            Change((string)sender.Tag, (int)Math.Round(args.NewValue));
    }

    private void Choice_Changed(object sender, SelectionChangedEventArgs e)
    {
        var box = (ComboBox)sender;
        if (box.SelectedItem is Choice choice)
            Change((string)box.Tag, choice.Value);
    }

    private void Language_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (LanguageBox.SelectedItem is Choice choice)
            Change("whisper.language", choice.Value);
    }

    private List<string> _models = [];

    private void Model_TextChanged(AutoSuggestBox sender, AutoSuggestBoxTextChangedEventArgs args)
    {
        if (args.Reason == AutoSuggestionBoxTextChangeReason.ProgrammaticChange)
            return;
        if (args.Reason == AutoSuggestionBoxTextChangeReason.UserInput)
            sender.ItemsSource = _models.Where(m => m.Contains(sender.Text, StringComparison.OrdinalIgnoreCase)).Take(50).ToList();
        Change("api.model", sender.Text.Trim());
    }

    private void Color_Changed(ColorPicker sender, ColorChangedEventArgs args)
    {
        var swatch = sender == SourceColor ? SourceSwatch : TranslationSwatch;
        swatch.Background = new SolidColorBrush(args.NewColor);
        Change((string)sender.Tag, AssColor.FromColor(args.NewColor));
    }

    private void RestoreLengths_Click(object sender, RoutedEventArgs e)
    {
        MaxSplit.Value = DefaultMaxSplit;
        MaxLength.Value = DefaultMaxLength;
        Change("subtitle.target_multiplier", 1.0);
    }

    // ------------
    // saving
    // ------------

    private async void Save_Click(object sender, RoutedEventArgs e) => await SaveAsync();

    private void Revert_Click(object sender, RoutedEventArgs e)
    {
        _doc.Revert();
        Populate();
    }

    /// <summary>Save pending changes; true when nothing is left unsaved.</summary>
    private async Task<bool> SaveAsync()
    {
        if (!_doc.HasChanges)
            return true;
        if (Services.Backend.Api is not { } api)
            return false;
        if (Services.TaskState.Active)
        {
            ShowStatus(InfoBarSeverity.Warning, Loc.Get("SettingsBusy"), null);
            return false;
        }
        SaveButton.IsEnabled = false;
        try
        {
            _doc.Load(await api.PatchSettingsAsync(_doc.Version, _doc.Changes));
            Populate();
            ShowStatus(InfoBarSeverity.Success, Loc.Get("SettingsSaved"), null);
            return true;
        }
        catch (ApiException ex) when (ex.IsConflict && !Services.TaskState.Active)
        {
            var answer = await Shell.ShowDialogAsync(XamlRoot, Loc.Get("SettingsConflictTitle"),
                Loc.Get("SettingsConflictMessage"), Loc.Get("SettingsConflictKeep"), Loc.Get("SettingsConflictReload"));
            if (answer == ContentDialogResult.Primary)
            {
                _doc.Revert();
                await LoadAsync();
            }
        }
        catch (Exception ex)
        {
            ShowStatus(InfoBarSeverity.Error, Loc.Get("SettingsSaveFailed"), ex);
        }
        UpdateSaveBar();
        return false;
    }

    private void ShowStatus(InfoBarSeverity severity, string title, Exception? error)
    {
        StatusBar.Severity = severity;
        StatusBar.Title = title;
        StatusBar.Message = error is ApiException api ? api.Detail : error?.Message ?? "";
        StatusBar.IsOpen = true;
    }

    // ------------
    // helpers that call the LLM or Azure
    // ------------

    private async void CheckLlm_Click(object sender, RoutedEventArgs e)
    {
        if (!await SaveAsync() || Services.Backend.Api is not { } api)
            return;
        CheckLlm.IsEnabled = false;
        CheckRing.IsActive = true;
        try
        {
            var result = await api.CheckLlmAsync();
            StatusBar.Severity = result.Ok ? InfoBarSeverity.Success : InfoBarSeverity.Error;
            StatusBar.Title = result.Ok ? Loc.Get("SettingsCheckOk") : Loc.Get("SettingsCheckFailed");
            StatusBar.Message = result.Error ?? "";
            StatusBar.IsOpen = true;
        }
        catch (Exception ex)
        {
            ShowStatus(InfoBarSeverity.Error, Loc.Get("SettingsCheckFailed"), ex);
        }
        finally
        {
            CheckLlm.IsEnabled = true;
            CheckRing.IsActive = false;
        }
    }

    private async void FetchModels_Click(object sender, RoutedEventArgs e)
    {
        if (!await SaveAsync() || Services.Backend.Api is not { } api)
            return;
        FetchModels.IsEnabled = false;
        try
        {
            _models = (await api.LlmModelsAsync()).ToList();
            if (_models.Count == 0)
            {
                ShowStatus(InfoBarSeverity.Warning, Loc.Get("SettingsNoModels"), null);
                return;
            }
            Model.ItemsSource = _models;
            Model.Focus(FocusState.Programmatic);
            Model.IsSuggestionListOpen = true;
        }
        catch (Exception ex)
        {
            ShowStatus(InfoBarSeverity.Error, Loc.Get("SettingsNoModels"), ex);
        }
        finally
        {
            FetchModels.IsEnabled = true;
        }
    }

    private async void DetectRegion_Click(object sender, RoutedEventArgs e)
    {
        if (!await SaveAsync() || Services.Backend.Api is not { } api)
            return;
        DetectRegion.IsEnabled = false;
        try
        {
            var region = await api.DetectAzureRegionAsync();
            if (region is null)
                ShowStatus(InfoBarSeverity.Warning, Loc.Get("SettingsRegionNotFound"), null);
            else
                await LoadAsync();
        }
        catch (Exception ex)
        {
            ShowStatus(InfoBarSeverity.Error, Loc.Get("SettingsRegionNotFound"), ex);
        }
        finally
        {
            DetectRegion.IsEnabled = true;
        }
    }

    // ------------
    // the desktop app's backend
    // ------------

    private async void BrowseRepo_Click(object sender, RoutedEventArgs e)
    {
        var picker = Shell.WithWindow(new FolderPicker());
        picker.FileTypeFilter.Add("*");
        if (await picker.PickSingleFolderAsync() is { } folder)
            RepoPath.Text = folder.Path;
    }

    private async void BrowsePython_Click(object sender, RoutedEventArgs e)
    {
        var picker = Shell.WithWindow(new FileOpenPicker());
        picker.FileTypeFilter.Add(".exe");
        if (await picker.PickSingleFileAsync() is { } file)
            PythonPath.Text = file.Path;
    }

    private async void RestartBackend_Click(object sender, RoutedEventArgs e)
    {
        var repo = RepoPath.Text.Trim();
        if (repo.Length > 0 && !AppSettings.IsRepo(repo))
        {
            ShowStatus(InfoBarSeverity.Error, Loc.Get("SettingsRepoInvalid"), null);
            return;
        }
        Services.Settings.RepoPath = repo.Length > 0 ? repo : null;
        Services.Settings.PythonPath = PythonPath.Text.Trim() is { Length: > 0 } python ? python : null;
        Services.Settings.Save();
        _loaded = false;
        _doc.Revert();
        await Services.Backend.StartAsync();
    }
}
