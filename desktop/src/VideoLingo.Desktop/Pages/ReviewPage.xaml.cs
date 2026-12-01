using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Net;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;
using VideoLingo.Client;
using VideoLingo.Desktop.Services;

namespace VideoLingo.Desktop.Pages;

/// <summary>
/// Editors for the two pause checkpoints: the terminology before translating and the translated
/// lines before the subtitles are cut. Saved with PUT /review/*, then the task is resumed.
/// </summary>
public sealed partial class ReviewPage : Page
{
    private readonly ObservableCollection<TermRow> _terms = new();
    private List<Term> _savedTerms = [];
    private string? _savedTheme;
    private bool _termsLoaded;

    private List<TranslationRowItem> _rows = [];
    private readonly ObservableCollection<TranslationRowItem> _visibleRows = new();
    private bool _rowsLoaded;

    private static AppServices Services => App.Services;
    private static TaskState Work => Services.TaskState;

    private bool OnTranslationTab => Tabs.SelectedItem == TranslationTab;

    public ReviewPage()
    {
        InitializeComponent();
        NavigationCacheMode = NavigationCacheMode.Required;
        TermsList.ItemsSource = _terms;
        RowsList.ItemsSource = _visibleRows;
    }

    protected override async void OnNavigatedTo(NavigationEventArgs e)
    {
        Work.PropertyChanged += Work_PropertyChanged;
        if (Work.Checkpoint == ReviewCheckpoint.Translation)
            Tabs.SelectedItem = TranslationTab;
        else if (Work.Checkpoint == ReviewCheckpoint.Terminology)
            Tabs.SelectedItem = TermsTab;
        if (!HasChanges())
            await LoadAsync();
        UpdateState();
    }

    protected override void OnNavigatedFrom(NavigationEventArgs e) => Work.PropertyChanged -= Work_PropertyChanged;

    private async void Work_PropertyChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName != nameof(TaskState.Checkpoint))
            return;
        // A new checkpoint means new files: show them unless the user has unsaved edits
        if (Work.Checkpoint != ReviewCheckpoint.None && !HasChanges())
        {
            Tabs.SelectedItem = Work.Checkpoint == ReviewCheckpoint.Translation ? TranslationTab : TermsTab;
            await LoadAsync();
        }
        UpdateState();
    }

    // ------------
    // loading
    // ------------

    private async Task LoadAsync()
    {
        ErrorBar.IsOpen = false;
        if (Services.Backend.Api is not { } api)
            return;
        try
        {
            ShowTerms(await api.TerminologyAsync());
        }
        catch (ApiException ex) when (ex.Status == HttpStatusCode.NotFound)
        {
            _termsLoaded = false;
            _terms.Clear();
        }
        catch (Exception ex)
        {
            ShowError(ex);
        }
        try
        {
            ShowRows(await api.TranslationAsync());
        }
        catch (ApiException ex) when (ex.Status == HttpStatusCode.NotFound)
        {
            _rowsLoaded = false;
            _rows = [];
            Filter();
        }
        catch (Exception ex)
        {
            ShowError(ex);
        }
        UpdateState();
    }

    private void ShowTerms(Terminology terminology)
    {
        _savedTerms = terminology.Terms;
        _savedTheme = terminology.Theme;
        _terms.Clear();
        foreach (var term in terminology.Terms)
            _terms.Add(new TermRow { Src = term.Src, Tgt = term.Tgt, Note = term.Note });
        ThemeBox.Text = terminology.Theme ?? "";
        _termsLoaded = true;
    }

    private void ShowRows(TranslationRows rows)
    {
        _rows = rows.Rows.Select((r, i) => new TranslationRowItem(i + 1, r.Source, r.Translation)).ToList();
        foreach (var row in _rows)
            row.PropertyChanged += (_, _) => UpdateState();
        _rowsLoaded = true;
        Filter();
    }

    // ------------
    // state
    // ------------

    private List<Term> CurrentTerms() => _terms.Select(t => new Term(t.Src.Trim(), t.Tgt.Trim(), t.Note.Trim())).ToList();

    private bool TermsChanged() =>
        _termsLoaded && (!CurrentTerms().SequenceEqual(_savedTerms) || (ThemeBox.Text != (_savedTheme ?? "")));

    private int RowsChanged() => _rows.Count(r => r.IsChanged);

    private bool HasChanges() => TermsChanged() || RowsChanged() > 0;

    /// <summary>The server accepts edits at the matching pause, or while nothing runs.</summary>
    private static bool CanSave(ReviewCheckpoint checkpoint) => !Work.Active || Work.Checkpoint == checkpoint;

    private void UpdateState()
    {
        var checkpoint = OnTranslationTab ? ReviewCheckpoint.Translation : ReviewCheckpoint.Terminology;
        var loaded = OnTranslationTab ? _rowsLoaded : _termsLoaded;
        var changed = OnTranslationTab ? RowsChanged() > 0 : TermsChanged();

        TermsPanel.Visibility = OnTranslationTab ? Visibility.Collapsed : Visibility.Visible;
        TranslationPanel.Visibility = OnTranslationTab ? Visibility.Visible : Visibility.Collapsed;

        ChangesText.Text = OnTranslationTab
            ? (RowsChanged() > 0 ? Loc.Format("ReviewChangedLines", RowsChanged()) : "")
            : (TermsChanged() ? Loc.Get("ReviewTermsChanged") : "");

        SaveButton.IsEnabled = loaded && changed && CanSave(checkpoint);
        ContinueButton.Visibility = Work.Checkpoint == checkpoint ? Visibility.Visible : Visibility.Collapsed;

        if (!loaded)
            SetState(InfoBarSeverity.Informational, Loc.Get(OnTranslationTab ? "ReviewNoTranslation" : "ReviewNoTerms"));
        else if (Work.Checkpoint == checkpoint)
            SetState(InfoBarSeverity.Warning, Loc.Get(OnTranslationTab ? "ReviewAtTranslation" : "ReviewAtTerms"));
        else if (!CanSave(checkpoint))
            SetState(InfoBarSeverity.Informational, Loc.Get("ReviewReadOnly"));
        else
            StateBar.IsOpen = false;
    }

    private void SetState(InfoBarSeverity severity, string message)
    {
        StateBar.Severity = severity;
        StateBar.Message = message;
        StateBar.IsOpen = true;
    }

    private void ShowError(Exception ex)
    {
        ErrorBar.Title = Loc.Get("ReviewSaveFailed");
        ErrorBar.Message = ex is ApiException api ? api.Detail : ex.Message;
        ErrorBar.IsOpen = true;
    }

    // ------------
    // edits
    // ------------

    private void Tabs_SelectionChanged(SelectorBar sender, SelectorBarSelectionChangedEventArgs args) => UpdateState();

    private void Edited(object sender, TextChangedEventArgs e) => UpdateState();

    private void AddTerm_Click(object sender, RoutedEventArgs e)
    {
        _terms.Add(new TermRow());
        TermsList.ScrollIntoView(_terms[^1]);
        UpdateState();
    }

    private void RemoveTerm_Click(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.Tag is TermRow row)
            _terms.Remove(row);
        UpdateState();
    }

    private void Search_TextChanged(AutoSuggestBox sender, AutoSuggestBoxTextChangedEventArgs args) => Filter();

    private void ChangedOnly_Toggled(object sender, RoutedEventArgs e) => Filter();

    private void Filter()
    {
        var query = SearchBox.Text.Trim();
        var rows = _rows.Where(r =>
            (!ChangedOnly.IsOn || r.IsChanged) &&
            (query.Length == 0 || r.Source.Contains(query, StringComparison.OrdinalIgnoreCase) ||
             r.Translation.Contains(query, StringComparison.OrdinalIgnoreCase)));
        _visibleRows.Clear();
        foreach (var row in rows)
            _visibleRows.Add(row);
        RowCountText.Text = Loc.Format("ReviewRowCount", _visibleRows.Count, _rows.Count);
    }

    // ------------
    // saving
    // ------------

    private async void Reload_Click(object sender, RoutedEventArgs e)
    {
        if (HasChanges())
        {
            var answer = await Shell.ShowDialogAsync(XamlRoot, Loc.Get("ReviewDiscardTitle"), Loc.Get("ReviewDiscardMessage"),
                Loc.Get("Cancel"), Loc.Get("ReviewDiscard"));
            if (answer != ContentDialogResult.Primary)
                return;
        }
        await LoadAsync();
    }

    private async void Save_Click(object sender, RoutedEventArgs e) =>
        await SaveAsync(OnTranslationTab ? ReviewCheckpoint.Translation : ReviewCheckpoint.Terminology);

    private async void Continue_Click(object sender, RoutedEventArgs e)
    {
        var checkpoint = Work.Checkpoint;
        if (!await SaveAsync(checkpoint) || Work.Api is not { } api)
            return;
        try
        {
            await api.ResumeAsync();
            App.Window?.Navigate("Process");
        }
        catch (Exception ex)
        {
            ShowError(ex);
        }
    }

    /// <summary>Save the editor of this checkpoint when it has changes; true when nothing is left to save.</summary>
    private async Task<bool> SaveAsync(ReviewCheckpoint checkpoint)
    {
        if (Services.Backend.Api is not { } api)
            return false;
        ErrorBar.IsOpen = false;
        try
        {
            if (checkpoint == ReviewCheckpoint.Terminology && TermsChanged())
            {
                var terms = CurrentTerms().Where(t => t.Src.Length > 0 || t.Tgt.Length > 0).ToList();
                ShowTerms(await api.SaveTerminologyAsync(new Terminology(ThemeBox.Text, terms)));
            }
            else if (checkpoint == ReviewCheckpoint.Translation && RowsChanged() > 0)
            {
                var empty = _rows.FirstOrDefault(r => r.Original.Trim().Length > 0 && r.Translation.Trim().Length == 0);
                if (empty is not null)
                {
                    ShowError(new InvalidOperationException(Loc.Format("ReviewEmptyLine", empty.Number)));
                    return false;
                }
                var rows = _rows.Select(r => new TranslationRow(r.Source, r.Translation)).ToList();
                ShowRows(await api.SaveTranslationAsync(new TranslationRows(rows)));
            }
            UpdateState();
            return true;
        }
        catch (Exception ex)
        {
            ShowError(ex);
            return false;
        }
    }
}
