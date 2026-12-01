using System.Globalization;
using Windows.UI;

namespace VideoLingo.Desktop;

/// <summary>ASS subtitle colours (&amp;HBBGGRR or &amp;HAABBGGRR, as in config.yaml) to and from XAML colours.</summary>
public static class AssColor
{
    public static Color? ToColor(string? value)
    {
        if (string.IsNullOrWhiteSpace(value))
            return null;
        value = value.Trim();
        string hex;
        if (value.StartsWith("&H", StringComparison.OrdinalIgnoreCase) && value.Length is 8 or 10)
            hex = value[^6..];
        else if (value.StartsWith('#') && value.Length == 7)
            hex = value[5..7] + value[3..5] + value[1..3]; // #RRGGBB → BBGGRR
        else
            return null;
        if (!uint.TryParse(hex, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out var bgr))
            return null;
        return Color.FromArgb(255, (byte)(bgr & 0xFF), (byte)((bgr >> 8) & 0xFF), (byte)((bgr >> 16) & 0xFF));
    }

    public static string FromColor(Color color) => $"&H{color.B:X2}{color.G:X2}{color.R:X2}";
}
