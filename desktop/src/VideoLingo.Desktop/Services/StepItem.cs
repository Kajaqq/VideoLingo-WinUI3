using CommunityToolkit.Mvvm.ComponentModel;

namespace VideoLingo.Desktop.Services;

public enum StepStatus { Pending, Current, Done, Failed, Stopped }

/// <summary>One step of the run on the Process page.</summary>
public sealed partial class StepItem(string label) : ObservableObject
{
    public string Label { get; } = label;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(Glyph), nameof(Opacity))]
    public partial StepStatus Status { get; set; }

    // Segoe Fluent Icons
    public string Glyph => Status switch
    {
        StepStatus.Done => "",     // check
        StepStatus.Current => "",  // play
        StepStatus.Failed => "",   // error
        StepStatus.Stopped => "",  // stop
        _ => "",                   // circle
    };

    public double Opacity => Status == StepStatus.Pending ? 0.55 : 1.0;
}
