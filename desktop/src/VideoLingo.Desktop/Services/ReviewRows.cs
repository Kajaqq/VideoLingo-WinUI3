using CommunityToolkit.Mvvm.ComponentModel;

namespace VideoLingo.Desktop.Services;

/// <summary>An editable row of the terminology.</summary>
public sealed partial class TermRow : ObservableObject
{
    [ObservableProperty] public partial string Src { get; set; } = "";
    [ObservableProperty] public partial string Tgt { get; set; } = "";
    [ObservableProperty] public partial string Note { get; set; } = "";
}

/// <summary>A translated line; only the translation can be edited.</summary>
public sealed partial class TranslationRowItem(int number, string source, string translation) : ObservableObject
{
    public int Number { get; } = number;
    public string Source { get; } = source;
    public string Original { get; } = translation;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsChanged), nameof(ChangedOpacity))]
    public partial string Translation { get; set; } = translation;

    public bool IsChanged => Translation.Trim() != Original.Trim();
    public double ChangedOpacity => IsChanged ? 1 : 0;
}
