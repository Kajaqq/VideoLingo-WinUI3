namespace VideoLingo.Client.Tests;

public class EventStreamTests
{
    private static async Task<List<ApiEvent>> Take(EventStream stream, int count)
    {
        using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(5));
        var events = new List<ApiEvent>();
        await foreach (var e in stream.ReadAsync(cts.Token))
        {
            events.Add(e);
            if (events.Count == count)
                break;
        }
        return events;
    }

    [Fact]
    public async Task Events_are_parsed_and_reconnects_resume_after_the_last_id()
    {
        var calls = 0;
        var handler = new FakeHandler((request, _) => ++calls switch
        {
            1 => FakeHandler.Sse(
                "id: 4\nevent: snapshot\ndata: {\"seq\": 4, \"run_id\": null, \"state\": \"idle\", \"active\": false, \"step\": null, " +
                "\"step_index\": -1, \"total_steps\": 0, \"progress\": 0, \"detail\": null, \"error\": null, " +
                "\"pause_message\": null, \"files\": [], \"transcribed\": false, \"subtitled\": false}\n\n" +
                ": ping\n\n" +
                "id: 5\nevent: step\ndata: {\"run_id\": \"r\", \"index\": 1, \"total\": 3, \"label\": \"Translate\", \"overall\": 0.33}\n\n"),
            _ => FakeHandler.Sse("id: 6\nevent: log\ndata: {\"run_id\": \"r\", \"text\": \"hello\"}\n\n"),
        });
        var stream = new EventStream(FakeHandler.Api(handler).Http);

        var events = await Take(stream, 3);

        Assert.Equal(["snapshot", "step", "log"], events.Select(e => e.Kind));
        Assert.Equal("idle", events[0].AsSnapshot()!.State);
        Assert.Equal("Translate", events[1].GetString("label"));
        Assert.Equal(1, events[1].GetInt("index"));
        Assert.Equal("r", events[2].RunId);
        Assert.Equal(6, stream.LastId);
        Assert.False(handler.Requests[0].Request.Headers.Contains("Last-Event-ID"));
        Assert.Equal("5", handler.Requests[1].Request.Headers.GetValues("Last-Event-ID").Single());
    }

    [Fact]
    public async Task Failed_connections_are_retried()
    {
        var calls = 0;
        var failures = 0;
        var handler = new FakeHandler((_, _) => ++calls < 3
            ? throw new HttpRequestException("refused")
            : FakeHandler.Sse("id: 1\nevent: state\ndata: {\"state\": \"running\"}\n\n"));
        var stream = new EventStream(FakeHandler.Api(handler).Http) { MaxRetryDelay = TimeSpan.FromMilliseconds(20) };
        stream.ConnectionFailed += _ => failures++;

        var events = await Take(stream, 1);

        Assert.Equal("running", events.Single().GetString("state"));
        Assert.Equal(2, failures);
    }
}
