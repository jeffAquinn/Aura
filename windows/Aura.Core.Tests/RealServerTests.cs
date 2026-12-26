using Aura.Client;
using Aura.Core;

namespace Aura.Core.Tests;

/// <summary>The link against Aura's own server over real sockets (windows-client-tickets.md, T5;
/// Aura's review of the client design, 2026-12-26). The other tests hold the link to recorded
/// examples through a stand-in for the network. These show what a stand-in can't: that the server's
/// keep-alive reaches a client and keeps its stream alive, and that a stream closed early stops the
/// turn on the server.
///
/// They run only where a scripted server is up (`tests/scripted_server.py`, started by
/// `scripts/verify-windows-real-server.sh`): its port and token are given in AURA_REAL_SERVER_PORT
/// and AURA_REAL_SERVER_TOKEN. Anywhere else there is no server to ask, and the test says so and is
/// passed over (under that script it fails, which is how the script knows the test ran). It is one test, because it is one conversation with one server, in order.</summary>
[TestClass]
public sealed class RealServerTests
{
    private static async Task<(List<TurnEvent> Events, TurnResult Result)> Turn(ServerLink link, Request request)
    {
        var events = new List<TurnEvent>();
        var result = await link.Run(request, events.Add);
        return (events, result);
    }

    private static async Task<T> Read<T>(ServerLink link, Request request)
    {
        var answer = await link.Send(request);
        Assert.IsTrue(answer.Succeeded, $"{request.Method} {request.Path}: {answer.Status}");
        return Wire.Read<T>(answer.Body);
    }

    [TestMethod]
    [Timeout(120_000)]
    public async Task TheLinkAgainstTheRealServer()
    {
        if (!int.TryParse(Environment.GetEnvironmentVariable("AURA_REAL_SERVER_PORT"), out var port)
            || Environment.GetEnvironmentVariable("AURA_REAL_SERVER_TOKEN") is not { Length: >= 32 } token)
        {
            // Where the script started a server, not finding it is a failure and nothing to pass over.
            Assert.IsNull(Environment.GetEnvironmentVariable("AURA_REAL_SERVER_REQUIRED"), "a server was started for this run, and its port or its token is missing");
            Assert.Inconclusive("No scripted server was started for this run (scripts/verify-windows-real-server.sh starts one).");
            return;
        }
        var asks = new Requests(token);
        using var link = new ServerLink(port);

        // The server is there, and the token is what lets a request in.
        Assert.IsTrue((await Read<Health>(link, asks.Get("/v1/health"))) is { Status: "ok", Busy: false, AwaitingApproval: false });
        Assert.AreEqual(401, (await link.Send(new Requests(new string('x', 46)).Get("/v1/status"))).Status);

        // A message and its reply, read whole.
        var (events, result) = await Turn(link, asks.Chat("Hi"));
        Assert.IsTrue(result is { Refused: null, End: { Whole: true, Failed: false, Stopped: false, Cards.Count: 0 } });
        Assert.IsTrue(events is [ModelNamed, Thinking { TurnId.Length: > 0 }, ReplyText { Text: "Hello." }, Done]);

        // A card, the same card when the server is asked what waits, and a Deny under its id.
        (events, result) = await Turn(link, asks.Chat("card"));
        Assert.AreEqual(AfterStream.ShowTheCard, CardRules.AfterTheStream(result.End));
        var card = result.End!.Cards[0];
        Assert.IsTrue(card is { ApprovalId.Length: > 0, Actions: [{ Tool: "create_folder" }] } && CardRules.MayAllow(card));
        Assert.AreEqual(card.ApprovalId, (await Read<Waiting>(link, asks.WhatWaits())).Pending?.ApprovalId);
        var busy = await link.Run(asks.Chat("Hi"), _ => Assert.Fail("no event"));  // a message while a card waits is refused, with no stream
        Assert.IsTrue(busy is { End: null, Refused: { Status: 409, Succeeded: false } });
        (events, result) = await Turn(link, asks.Answer(CardRules.Deny(card)));
        Assert.AreEqual(AfterStream.NothingWaits, CardRules.AfterTheStream(result.End));
        Assert.IsTrue(events.OfType<ReplyText>().Any() && (await Read<Waiting>(link, asks.WhatWaits())).Pending is null);

        // The keep-alive. The model says nothing for five seconds, and this link takes three seconds
        // of silence for a broken stream: the turn is read whole because the server's comment lines
        // arrive meanwhile (one a second from the scripted server, one every twenty from the app's).
        using (var impatient = new ServerLink(port, ServerLink.Loopback(port), ServerLink.AnswerLimit, TimeSpan.FromSeconds(3)))
        {
            var clock = System.Diagnostics.Stopwatch.StartNew();
            (events, result) = await Turn(impatient, asks.Chat("wait 5"));
            Assert.IsTrue(result.End is { Whole: true } && events is [.., ReplyText { Text: "Waited." }, Done], "kept alive through the wait");
            Assert.IsTrue(clock.Elapsed > TimeSpan.FromSeconds(4), "it did wait");
        }

        // A stop by the turn's id: the stream ends with `stopped` and `done`, and nothing waits.
        string? running = null;
        var stopped = new TaskCompletionSource<Answer>(TaskCreationOptions.RunContinuationsAsynchronously);
        result = await link.Run(asks.Chat("hold"), one =>
        {
            if (one is Thinking thinking)
            {
                running = thinking.TurnId;
                _ = Task.Run(async () =>
                {
                    try
                    {
                        using var other = new ServerLink(port);  // a stop is its own request, sent while the stream is read
                        stopped.SetResult(await other.Send(asks.Stop(thinking.TurnId)));
                    }
                    catch (Exception fault)
                    {
                        stopped.SetException(fault);
                    }
                });
            }
        });
        Assert.IsTrue(running is not null && (await stopped.Task).Succeeded);
        Assert.IsTrue(result.End is { Whole: true, Stopped: true } && CardRules.AfterTheStream(result.End) == AfterStream.AskWhatWaits);
        Assert.IsNull((await Read<Waiting>(link, asks.WhatWaits())).Pending);

        // A stream closed early stops the turn. The link has no way to close one but to be disposed
        // of, which is what happens when the app goes away: the server takes it for a Stop.
        var began = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var leaving = new ServerLink(port);
        var abandoned = leaving.Run(asks.Chat("hold"), one =>
        {
            if (one is Thinking)
            {
                began.TrySetResult();
            }
        });
        if (await Task.WhenAny(began.Task, abandoned, Task.Delay(TimeSpan.FromSeconds(20))) != began.Task)
        {
            var health = (await link.Send(asks.Get("/v1/health"))).Body;
            var early = abandoned.IsCompletedSuccessfully ? await abandoned : null;
            Assert.Fail($"the turn never began: {abandoned.Status} {early?.Refused?.Status} {early?.Refused?.Body} {early?.End}; the server says {health[..Math.Min(health.Length, 300)]}");
        }
        Assert.IsTrue((await Read<Health>(link, asks.Get("/v1/health"))).Busy, "the turn runs");
        leaving.Dispose();
        Assert.IsTrue((await abandoned.WaitAsync(TimeSpan.FromSeconds(20))).End is { Whole: false });
        var free = false;
        for (var tries = 0; tries < 100 && !free; tries++)
        {
            free = !(await Read<Health>(link, asks.Get("/v1/health"))).Busy;
            if (!free)
            {
                await Task.Delay(100);
            }
        }
        Assert.IsTrue(free, "the turn was stopped by the stream being closed");
        (events, result) = await Turn(link, asks.Chat("Hi"));  // and the next message is taken
        Assert.IsTrue(result.End is { Whole: true } && events is [.., ReplyText { Text: "Hello." }, Done]);
    }
}
