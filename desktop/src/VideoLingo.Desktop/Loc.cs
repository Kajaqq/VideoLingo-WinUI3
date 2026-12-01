using Microsoft.Windows.ApplicationModel.Resources;

namespace VideoLingo.Desktop;

/// <summary>UI strings from Strings/&lt;language&gt;/Resources.resw (English for now).</summary>
public static class Loc
{
    private static readonly ResourceLoader Loader = new();

    public static string Get(string key)
    {
        try
        {
            var value = Loader.GetString(key);
            return string.IsNullOrEmpty(value) ? key : value;
        }
        catch (Exception)
        {
            return key;
        }
    }

    public static string Format(string key, params object?[] args) => string.Format(Get(key), args);
}
