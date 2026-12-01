using System.Globalization;
using System.Text.RegularExpressions;

namespace VideoLingo.Client;

public sealed record SubtitleCue(int Index, TimeSpan Start, TimeSpan End, string Text)
{
    public string StartText => Start.ToString(Start.TotalHours >= 1 ? @"h\:mm\:ss" : @"m\:ss", CultureInfo.InvariantCulture);
}

/// <summary>Reads the cues of an SRT file; tolerant of BOMs, blank lines, `.` milliseconds and missing indexes.</summary>
public static partial class SrtParser
{
    [GeneratedRegex(@"^\s*(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})")]
    private static partial Regex TimeLine();

    public static List<SubtitleCue> Parse(string text)
    {
        var cues = new List<SubtitleCue>();
        var lines = text.TrimStart('﻿').Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');
        for (var i = 0; i < lines.Length; i++)
        {
            var match = TimeLine().Match(lines[i]);
            if (!match.Success)
                continue;
            var body = new List<string>();
            var j = i + 1;
            for (; j < lines.Length && lines[j].Trim().Length > 0; j++)
            {
                // A cue without the blank line before the next one
                if (TimeLine().IsMatch(lines[j]) || (j + 1 < lines.Length && IsIndex(lines[j]) && TimeLine().IsMatch(lines[j + 1])))
                    break;
                body.Add(lines[j].TrimEnd());
            }
            var index = i > 0 && int.TryParse(lines[i - 1].Trim(), out var n) ? n : cues.Count + 1;
            cues.Add(new SubtitleCue(index, Time(match, 1), Time(match, 5), string.Join("\n", body)));
            i = j - 1;
        }
        return cues;
    }

    public static async Task<List<SubtitleCue>> ParseAsync(Stream stream, CancellationToken ct = default)
    {
        using var reader = new StreamReader(stream);
        return Parse(await reader.ReadToEndAsync(ct));
    }

    private static bool IsIndex(string line) => int.TryParse(line.Trim(), out _);

    private static TimeSpan Time(Match match, int group)
    {
        int Part(int offset) => int.Parse(match.Groups[group + offset].Value, CultureInfo.InvariantCulture);
        var ms = match.Groups[group + 3].Value.PadRight(3, '0');
        return new TimeSpan(0, Part(0), Part(1), Part(2), int.Parse(ms, CultureInfo.InvariantCulture));
    }
}
