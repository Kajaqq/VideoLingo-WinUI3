using System.Net;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace VideoLingo.Client.Tests;

public class ApiTests
{
    [Fact]
    public async Task Status_is_read_from_snake_case()
    {
        var handler = new FakeHandler((_, _) => FakeHandler.Json("""
            {"seq": 7, "run_id": "r1", "state": "paused", "active": true, "step": "Translate", "step_index": 2,
             "total_steps": 5, "progress": 0.5, "detail": "chunk 3/6", "error": null,
             "pause_message": "Review", "files": ["src.srt"], "transcribed": true, "subtitled": false}
            """));
        var status = await FakeHandler.Api(handler, "tok").StatusAsync();

        Assert.Equal(7, status.Seq);
        Assert.Equal("paused", status.State);
        Assert.Equal(2, status.StepIndex);
        Assert.Equal("Review", status.PauseMessage);
        Assert.True(status.Transcribed);
        var request = handler.Requests.Single().Request;
        Assert.Equal("http://127.0.0.1:8000/status", request.RequestUri!.ToString());
        Assert.Equal("Bearer tok", request.Headers.Authorization!.ToString());
    }

    [Fact]
    public async Task Run_sends_snake_case_and_leaves_out_nulls()
    {
        var handler = new FakeHandler((_, _) => FakeHandler.Json("""{"accepted": true}""", HttpStatusCode.Accepted));
        await FakeHandler.Api(handler).RunAsync(new RunRequest("subtitles", TargetLanguage: "German"));

        var (request, body) = handler.Requests.Single();
        Assert.Equal(HttpMethod.Post, request.Method);
        var json = JsonNode.Parse(body!)!.AsObject();
        Assert.Equal("subtitles", (string?)json["stage"]);
        Assert.False((bool)json["dubbing"]!);
        Assert.Equal("German", (string?)json["target_language"]);
        Assert.False(json.ContainsKey("source_language"));
    }

    [Fact]
    public async Task Errors_carry_the_server_detail()
    {
        var handler = new FakeHandler((_, _) => FakeHandler.Json("""{"detail": "An operation is active"}""", HttpStatusCode.Conflict));
        var error = await Assert.ThrowsAsync<ApiException>(() => FakeHandler.Api(handler).PauseAsync());
        Assert.True(error.IsConflict);
        Assert.Equal("An operation is active", error.Detail);
    }

    [Fact]
    public void Validation_errors_are_joined()
    {
        var detail = ApiException.ReadDetail("""
            {"detail": [{"loc": ["body", "terms", 0, "note"], "msg": "Field required"},
                        {"loc": ["body", "theme"], "msg": "Input should be a valid string"}]}
            """);
        Assert.Equal("body.terms.0.note: Field required; body.theme: Input should be a valid string", detail);
        Assert.Equal("plain text", ApiException.ReadDetail("plain text"));
    }

    [Fact]
    public async Task Patch_settings_keeps_dotted_keys()
    {
        var handler = new FakeHandler((_, _) => FakeHandler.Json("""
            {"version": "v2", "settings": {"api": {"model": "b"}}, "secrets": {"api.key": true}}
            """));
        var changes = new Dictionary<string, JsonNode?> { ["api.model"] = "b", ["max_workers"] = 2 };
        var result = await FakeHandler.Api(handler).PatchSettingsAsync("v1", changes);

        var (request, body) = handler.Requests.Single();
        Assert.Equal(HttpMethod.Patch, request.Method);
        var json = JsonNode.Parse(body!)!;
        Assert.Equal("v1", (string?)json["version"]);
        Assert.Equal("b", (string?)json["changes"]!["api.model"]);
        Assert.Equal(2, (int)json["changes"]!["max_workers"]!);
        Assert.Equal("v2", result.Version);
        Assert.True(result.Secrets["api.key"]);
    }

    [Fact]
    public async Task Review_models_round_trip()
    {
        var handler = new FakeHandler((req, body) => FakeHandler.Json(body ?? """{"theme": "t", "terms": []}"""));
        var api = FakeHandler.Api(handler);
        var saved = await api.SaveTerminologyAsync(new Terminology(null, [new Term("GPU", "显卡", "")]));
        Assert.Equal("显卡", saved.Terms.Single().Tgt);
        Assert.DoesNotContain("theme", handler.Requests.Single().Body);

        var options = JsonSerializer.Deserialize<SettingOptions>("""
            {"recognition_languages": [{"code": "auto", "label": "Auto"}], "enums": {"whisper.runtime": ["local", "mai"]},
             "whisperx_installed": false, "demucs_available": true, "video_formats": ["mp4"], "audio_formats": ["wav"]}
            """, ApiJson.Options)!;
        Assert.Equal(["local", "mai"], options.Enums["whisper.runtime"]);
        Assert.True(options.DemucsAvailable);
    }
}
