using System.Text.Json.Nodes;

namespace VideoLingo.Client.Tests;

public class SrtParserTests
{
    [Fact]
    public void Parses_cues_with_multiple_lines_and_odd_spacing()
    {
        var srt = "﻿1\r\n00:00:01,000 --> 00:00:02,500\r\nHello.\r\n你好。\r\n\r\n\r\n" +
                  "2\n00:01:02.5 --> 01:00:03,040\nSecond\n" +
                  "3\n01:00:04,000 --> 01:00:05,000\nNo blank line before me\n";
        var cues = SrtParser.Parse(srt);

        Assert.Equal(3, cues.Count);
        Assert.Equal(new SubtitleCue(1, TimeSpan.FromSeconds(1), TimeSpan.FromMilliseconds(2500), "Hello.\n你好。"), cues[0]);
        Assert.Equal(TimeSpan.FromMilliseconds(62_500), cues[1].Start);
        Assert.Equal(new TimeSpan(0, 1, 0, 3, 40), cues[1].End);
        Assert.Equal("Second", cues[1].Text);
        Assert.Equal(3, cues[2].Index);
        Assert.Equal("1:02", cues[1].StartText);
        Assert.Equal("1:00:04", cues[2].StartText);
    }

    [Fact]
    public void Empty_or_broken_input_gives_no_cues() => Assert.Empty(SrtParser.Parse("not a subtitle file"));
}

public class SettingsDocumentTests
{
    private static SettingsDocument Document() => new(new SettingsResponse(
        "v1",
        JsonNode.Parse("""{"api": {"key": null, "model": "a"}, "max_workers": 4, "burn_subtitles": true, "subtitle": {"target_multiplier": 1.0}}""")!.AsObject(),
        new Dictionary<string, bool> { ["api.key"] = true }));

    [Fact]
    public void Tracks_only_real_changes()
    {
        var doc = Document();
        Assert.Equal("a", doc.GetString("api.model"));
        Assert.True(doc.GetBool("burn_subtitles"));
        Assert.Equal(4, doc.GetDouble("max_workers"));
        Assert.Null(doc.Get("missing.key"));

        doc.Set("api.model", "b");
        doc.Set("burn_subtitles", true);
        Assert.Equal(["api.model"], doc.Changes.Keys);
        Assert.Equal("b", doc.GetString("api.model"));

        doc.Set("api.model", "a");
        Assert.False(doc.HasChanges);
    }

    [Fact]
    public void Numbers_and_secrets()
    {
        var doc = Document();
        doc.Set("max_workers", 2);
        Assert.Equal(2, doc.GetDouble("max_workers"));
        doc.Set("subtitle.target_multiplier", 1.5);
        Assert.Equal(1.5, doc.GetDouble("subtitle.target_multiplier"));
        Assert.True(doc.IsSecretSet("api.key"));
        Assert.False(doc.IsSecretSet("whisper.mai_api_key"));

        doc.Load(new SettingsResponse("v2", new JsonObject(), new Dictionary<string, bool>()));
        Assert.False(doc.HasChanges);
        Assert.Equal("v2", doc.Version);
    }
}
