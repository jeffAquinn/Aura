using System.Net;
using System.Text;
using System.Text.Json.Nodes;
using Aura.Client;
using Aura.Core;

namespace Aura.Core.Tests;

/// <summary>The stores, held to the rules of the Windows client design (2026-12-26) over a stand-in
/// for the network that answers with the recorded examples. Each rule has a test that fails when the
/// rule is taken out.</summary>
[TestClass]
public sealed class StoreTests
{
    private const string Token = "t0ken-" + "ssssssssssssssssssssssssssssssssssssssss";

    /// <summary>A server that answers the requests a test expects, in order, and counts any other as
    /// a mistake. What was asked is kept as `METHOD /path`, with each body beside it.</summary>
    private sealed class Served
    {
        private readonly Queue<(string Route, Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> Says)> steps = new();
        public List<string> Asked { get; } = [];
        public List<string?> Bodies { get; } = [];
        public Network Network { get; }
        public ServerLink Link { get; }
        public Requests Asks { get; } = new(Token);

        public Served()
        {
            Network = new Network(async (request, cancel) =>
            {
                var route = $"{request.Method.Method} {request.RequestUri!.PathAndQuery}";
                Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>>? says = null;
                lock (steps)
                {
                    Asked.Add(route);
                    Bodies.Add(Network!.Seen[^1].Body);
                    if (steps.Count > 0 && steps.Peek().Route == route)
                    {
                        says = steps.Dequeue().Says;
                    }
                }
                return says is null ? Network.Said(500, Encoding.UTF8.GetBytes("{\"error\": \"The test expected no such request.\"}"), "application/json") : await says(request, cancel);
            });
            Link = new ServerLink(49300, Network, TimeSpan.FromSeconds(5), TimeSpan.FromSeconds(5));
        }

        public Served Then(string route, Func<HttpResponseMessage> says) => Then(route, (_, _) => Task.FromResult(says()));

        public Served Then(string route, Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> says)
        {
            lock (steps)
            {
                steps.Enqueue((route, says));
            }
            return this;
        }

        /// <summary>The next request is this example's, and gets its recorded answer. `id`: what the answer holds
        /// where the example writes the word for an id, for a test that goes on to ask by it.</summary>
        public Served Then(Example example, string? path = null, string? id = null) => Then($"{example.Method} {path ?? example.Path}", () => Recorded(example, id));

        public Served ThenStream(string route, Stream body) => Then(route, () => Network.Said(200, body, "text/event-stream; charset=utf-8"));

        public Served ThenFails(string route) => Then(route, (_, _) => Task.FromException<HttpResponseMessage>(new HttpRequestException("refused")));

        public int Left
        {
            get
            {
                lock (steps)
                {
                    return steps.Count;
                }
            }
        }
    }

    private static HttpResponseMessage Recorded(Example example, string? id = null) => example.Streams
        ? Network.Said(200, StreamTests.Bytes(example), "text/event-stream; charset=utf-8")
        : Network.Said(example.Status, Encoding.UTF8.GetBytes(example.Body.ValueKind == System.Text.Json.JsonValueKind.Null ? "" : Contract.Filled(example.Body).Replace("\\u003Cid\\u003E", id ?? "\\u003Cid\\u003E")), "application/json");  // as .NET writes the word for an id

    private static Example Named(string name) => Contract.Named(name);

    /// <summary>The card of the recorded examples, as a window would hold the one it drew.</summary>
    private static readonly Card TheCard = Wire.Read<Waiting>(Contract.Filled(Contract.Named("approval-waiting").Body)).Pending!;

    private static (Served Server, ConversationStore Store) Conversation()
    {
        var server = new Served();
        return (server, new ConversationStore(server.Link, server.Asks));
    }

    /// <summary>A store with the recorded card waiting, raised by a stream read whole.</summary>
    private static async Task<(Served Server, ConversationStore Store)> WithACard()
    {
        var (server, store) = Conversation();
        server.Then(Named("approval-card"));
        Assert.IsTrue(await store.Say("Create a folder named Project Aura."));
        Assert.IsTrue(store.Waiting is { ApprovalId: "<id>" } && !store.Unsure && !store.Running);
        return (server, store);
    }

    /// <summary>A body whose first part comes at once and whose rest comes when the test says.</summary>
    private sealed class Held(byte[] first, byte[] rest) : Stream
    {
        private readonly TaskCompletionSource go = new(TaskCreationOptions.RunContinuationsAsynchronously);
        private int at;

        public void Release() => go.TrySetResult();

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancel = default)
        {
            cancel.ThrowIfCancellationRequested();
            if (at > 1)
            {
                return 0;
            }
            if (at == 1)
            {
                await go.Task.WaitAsync(cancel);
            }
            var piece = at++ == 0 ? first : rest;
            piece.CopyTo(buffer);
            return piece.Length;
        }

        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }

    /// <summary>An example's stream cut after its `thinking` event: the turn has its id, and the rest
    /// comes when the test releases it.</summary>
    private static Held HeldAfterThinking(Example example)
    {
        var lines = StreamTests.Lines(example);
        var thinking = Array.FindIndex(lines, line => line == "event: thinking");
        var first = StreamTests.Sent(lines[..(thinking + 3)]);
        return new Held(first, StreamTests.Sent(lines[(thinking + 3)..]));
    }

    private static async Task Until(Func<bool> holds)
    {
        for (var tries = 0; tries < 500; tries++)
        {
            if (holds())
            {
                return;  // asked once more and it would be asked of a store that has moved on
            }
            await Task.Delay(10);
        }
        Assert.Fail("it never came to hold");
    }

    // ── the conversation ──

    [TestMethod]
    public async Task AMessageIsShownWithItsReplyAndNothingMoreIsAsked()
    {
        var (server, store) = Conversation();
        var changes = 0;
        store.Changed += () => Interlocked.Increment(ref changes);
        server.Then(Named("chat-turn"));
        Assert.IsTrue(await store.Say("Hi"));
        CollectionAssert.AreEqual(new[] { new Shown("user", "Hi"), new Shown("aura", "Hello.\nSecond line.") }, store.Lines.ToArray());
        Assert.IsTrue(store.Waiting is null && !store.Unsure && !store.Running && !store.MayAllow && changes >= 2);
        CollectionAssert.AreEqual(new[] { "POST /v1/chat" }, server.Asked);  // a stream read whole is taken at its word
        Assert.AreEqual("{\"text\":\"Hi\"}", server.Bodies[0]);
        // A reply that comes in pieces is one line, and the next turn's reply is its own.
        server.Then(Named("chat-line-ends")).Then(Named("chat-turn"));
        Assert.IsTrue(await store.Say("Hi") && await store.Say("Again"));
        CollectionAssert.AreEqual(new[] { new Shown("user", "Hi"), new Shown("aura", "one\u2028two\u2029three\u0085four"), new Shown("user", "Again"), new Shown("aura", "Hello.\nSecond line.") },
            store.Lines.Skip(2).ToArray());
    }

    [TestMethod]
    public async Task ACardFromAStreamReadWholeIsAnsweredUnderItsOwnId()
    {
        var (server, store) = await WithACard();
        Assert.IsTrue(store.MayAllow);
        server.Then(Named("approval-denied"));
        Assert.IsTrue(await store.Deny(TheCard));
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "POST /v1/approvals" }, server.Asked);
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse(server.Bodies[1]!), JsonNode.Parse(Named("approval-denied").Request.GetProperty("body").GetRawText())));
        Assert.IsTrue(store.Waiting is null && !store.Unsure && store.Lines[^1].Kind == "aura");
        // Allow goes out the same way, as the recorded Allow.
        (server, store) = await WithACard();
        server.Then(Named("approval-allowed"));
        Assert.IsTrue(await store.Allow(TheCard));
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse(server.Bodies[1]!), JsonNode.Parse(Named("approval-allowed").Request.GetProperty("body").GetRawText())));
    }

    [TestMethod]
    public async Task OneTurnAtATime()
    {
        var (server, store) = Conversation();
        var held = HeldAfterThinking(Named("approval-card"));
        server.ThenStream("POST /v1/chat", held);
        var turn = store.Say("Create a folder named Project Aura.");
        await Until(() => server.Asked.Count == 1 && store.Running);
        // While the stream is open: no message, no answer, no card, no opening of the conversation.
        Assert.IsFalse(await store.Say("And another thing"));
        Assert.IsFalse(await store.Allow(TheCard) || await store.Deny(TheCard) || await store.Close(TheCard) || await store.Load() || await store.AskWhatWaits());
        Assert.IsTrue(store.Waiting is null && !store.MayAllow);
        CollectionAssert.AreEqual(new[] { "POST /v1/chat" }, server.Asked);
        held.Release();
        Assert.IsTrue(await turn);
        Assert.IsTrue(store.Waiting is { ApprovalId: "<id>" } && !store.Running);
        CollectionAssert.AreEqual(new[] { new Shown("user", "Create a folder named Project Aura.") }, store.Lines.ToArray());  // the refused message was never shown
    }

    [TestMethod]
    public async Task AfterAnAnswerNothingIsDecidedUntilTheServerSaysSo()
    {
        // While the answer's own stream is open the card can't be answered a second time.
        var (server, store) = await WithACard();
        var held = HeldAfterThinking(Named("approval-denied"));
        server.ThenStream("POST /v1/approvals", held);
        var answer = store.Deny(TheCard);
        await Until(() => server.Asked.Count == 2);
        Assert.IsTrue(store.Waiting is null && store.Unsure && !await store.Allow(TheCard) && !await store.Deny(TheCard));
        held.Release();
        Assert.IsTrue(await answer && !store.Unsure && store.Waiting is null);
        Assert.AreEqual(2, server.Asked.Count);

        // A refused answer decided nothing: the store asks what waits, and shows the server's card.
        (server, store) = await WithACard();
        server.Then(Named("approval-stale")).Then(Named("approval-waiting"));
        Assert.IsFalse(await store.Allow(TheCard));
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "POST /v1/approvals", "GET /v1/approvals/pending" }, server.Asked);
        Assert.IsTrue(store.Waiting is { ApprovalId: "<id>" } && !store.Unsure);
        Assert.AreEqual(new Shown("trouble", "That approval card is out of date: it isn't the request Aura is waiting on."), store.Lines[^1]);

        // The answer got no reply at all, and neither did the question: until the server has been
        // asked, the card can't be answered again, and the answer is never sent a second time.
        (server, store) = await WithACard();
        server.ThenFails("POST /v1/approvals").ThenFails("GET /v1/approvals/pending");
        Assert.IsFalse(await store.Allow(TheCard));
        Assert.IsTrue(store.Unsure && store.Waiting is null && !store.MayAllow);
        Assert.IsFalse(await store.Allow(TheCard) || await store.Deny(TheCard) || await store.Close(TheCard));
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "POST /v1/approvals", "GET /v1/approvals/pending" }, server.Asked);
        server.Then(Named("approval-waiting"));
        Assert.IsTrue(await store.AskWhatWaits() && store.Waiting is { ApprovalId: "<id>" } && !store.Unsure);
    }

    [TestMethod]
    public async Task AnAnswerNamesTheCardThatWasShownAndNoOther()
    {
        var (server, store) = await WithACard();
        var gone = TheCard with { ApprovalId = "a-0123456789abcdef" };  // a card that was on screen before this one
        Assert.IsFalse(await store.Allow(gone) || await store.Deny(gone) || await store.Close(gone) || await store.Answer(gone, [true]));
        CollectionAssert.AreEqual(new[] { "POST /v1/chat" }, server.Asked);  // nothing was sent, and the card that waits still waits
        Assert.IsTrue(store.Waiting is { ApprovalId: "<id>" } && !store.Unsure);
        // What is sent is built from the store's own card, whatever the caller's copy says of its actions.
        server.Then(Named("approval-denied"));
        Assert.IsTrue(await store.Answer(TheCard with { Actions = [.. TheCard.Actions, .. TheCard.Actions] }, [false]));
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse(server.Bodies[^1]!), JsonNode.Parse("{\"approvals\": [false], \"approval_id\": \"<id>\"}")));
    }

    [TestMethod]
    public async Task ACardIsNotAnswerableWhileAnotherTurnRunsOrWhileWhatWaitsIsNotKnown()
    {
        // A message is sent while a card waits (the server will refuse it): the card is not offered meanwhile.
        var (server, store) = await WithACard();
        var held = HeldAfterThinking(Named("chat-turn"));
        server.ThenStream("POST /v1/chat", held);
        var turn = store.Say("And another thing");
        await Until(() => store.Running && server.Asked.Count == 2);
        Assert.IsTrue(store.Waiting is null && !store.MayAllow && !await store.Allow(TheCard) && !await store.Deny(TheCard));
        held.Release();
        Assert.IsTrue(await turn);
        // That turn ran to its end with no card, so the server holds none: the one from before is gone.
        Assert.IsTrue(store.Waiting is null && !store.Unsure);
        Assert.AreEqual(2, server.Asked.Count);

        // A message got no answer and neither did the question: what waits is not known, and the card
        // from before is not offered until the server has said.
        (server, store) = await WithACard();
        server.ThenFails("POST /v1/chat").ThenFails("GET /v1/approvals/pending");
        Assert.IsFalse(await store.Say("Hi"));
        Assert.IsTrue(store.Unsure && store.Waiting is null && !store.MayAllow);
        Assert.IsFalse(await store.Allow(TheCard) || await store.Deny(TheCard) || await store.Close(TheCard));
        Assert.AreEqual(3, server.Asked.Count);
        // The server names a card this app can't read: none is offered, the older one least of all.
        server.Then("GET /v1/approvals/pending", () => Network.Said(200, Encoding.UTF8.GetBytes("{\"pending\": {\"approval_id\": \"a-1\", \"actions\": []}}"), "application/json"));
        Assert.IsFalse(await store.AskWhatWaits());
        Assert.IsTrue(store.Unsure && store.Waiting is null && store.Lines[^1].Kind == "trouble" && !await store.Allow(TheCard));
        (server, store) = await WithACard();  // the same when it was only a look, with nothing unsure before it
        server.Then("GET /v1/approvals/pending", () => Network.Said(200, Encoding.UTF8.GetBytes("{\"pending\": {\"approval_id\": \"a-1\", \"actions\": []}}"), "application/json"));
        Assert.IsFalse(await store.AskWhatWaits());
        Assert.IsTrue(store.Unsure && store.Waiting is null && !await store.Allow(TheCard));
    }

    [TestMethod]
    public async Task TheCardShownIsTheServersAndNeverOneFromAStreamThatWasNotWhole()
    {
        // The stream showed a card and stopped short of its `done`: the server is asked, and says none waits.
        var card = StreamTests.Bytes(Named("approval-card"));
        var cut = card[..^Encoding.UTF8.GetByteCount("event: done\ndata: {}\n\n")];
        var (server, store) = Conversation();
        server.ThenStream("POST /v1/chat", new MemoryStream(cut)).Then(Named("approval-none-waiting"));
        Assert.IsTrue(await store.Say("Create a folder named Project Aura."));
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "GET /v1/approvals/pending" }, server.Asked);
        Assert.IsTrue(store.Waiting is null && !store.Unsure);
        // The same, and the server holds a card: that one is shown.
        (server, store) = Conversation();
        server.ThenStream("POST /v1/chat", new MemoryStream(cut)).Then(Named("approval-waiting"));
        await store.Say("Create a folder named Project Aura.");
        Assert.IsTrue(store.Waiting is { ApprovalId: "<id>", Origin: "mac" } && !store.Unsure);  // the origin is only in the server's answer
        // A turn the server refused to start: the same question.
        (server, store) = Conversation();
        server.Then(Named("error-busy")).Then(Named("approval-none-waiting"));
        Assert.IsFalse(await store.Say("Hi"));
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "GET /v1/approvals/pending" }, server.Asked);
        Assert.AreEqual(new Shown("trouble", "Aura is busy with another turn."), store.Lines[^1]);
    }

    [TestMethod]
    public async Task APlanThatCantBeShownCanOnlyBeDenied()
    {
        // The recorded plan's card, with its plan taken out: a card to start a plan that shows none.
        var events = JsonNode.Parse(Named("plan-card").Response.GetProperty("events").GetRawText())!.AsArray();
        var lines = new List<string>();
        foreach (var recorded in events)
        {
            if (recorded!["event"]!.GetValue<string>() == "approval")
            {
                recorded["data"]!["actions"]![0]!.AsObject().Remove("plan");
            }
            lines.AddRange([$"event: {recorded["event"]!.GetValue<string>()}", $"data: {Contract.Filled(System.Text.Json.JsonDocument.Parse(recorded["data"]!.ToJsonString()).RootElement)}", ""]);
        }
        var (server, store) = Conversation();
        server.ThenStream("POST /v1/chat", new MemoryStream(StreamTests.Sent([.. lines])));
        Assert.IsTrue(await store.Say("Plan a note on tides."));
        Assert.IsTrue(store.Waiting is not null && !store.MayAllow);
        Assert.IsFalse(await store.Allow(TheCard));
        CollectionAssert.AreEqual(new[] { "POST /v1/chat" }, server.Asked);  // the Allow was not built, and nothing was sent
        Assert.IsTrue(store.Lines[^1].Kind == "trouble" && store.Waiting is not null && !store.Unsure, "the card still waits, to be denied");
        server.Then(Named("approval-denied"));
        Assert.IsTrue(await store.Deny(TheCard));
        Assert.AreEqual("POST /v1/approvals", server.Asked[^1]);
    }

    [TestMethod]
    public async Task ACardClosedWithoutAnAnswerIsDenied()
    {
        var (server, store) = await WithACard();
        server.Then(Named("approval-denied"));
        Assert.IsTrue(await store.Close(TheCard));
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse(server.Bodies[^1]!), JsonNode.Parse("{\"approvals\": [false], \"approval_id\": \"<id>\"}")));
        // With no card there is nothing to deny, and nothing is sent.
        Assert.IsFalse(await store.Close(TheCard));
        Assert.AreEqual(2, server.Asked.Count);
    }

    [TestMethod]
    public async Task AStopNamesItsTurnAndIsFollowedByAskingWhatWaits()
    {
        var (server, store) = Conversation();
        Assert.IsFalse(await store.Stop());  // nothing runs
        var held = HeldAfterThinking(Named("chat-stopped"));
        server.ThenStream("POST /v1/chat", held).Then(Named("stop-running")).Then(Named("approval-none-waiting"));
        var turn = store.Say("Hi");
        await Until(() => store.Running && server.Asked.Count == 1);
        await Until(() => store.Stop().GetAwaiter().GetResult());  // once the turn has its id
        Assert.AreEqual("POST /v1/stop", server.Asked[1]);
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse(server.Bodies[1]!), JsonNode.Parse("{\"turn_id\": \"<id>\"}")));
        Assert.IsTrue(store.Running, "the turn's own stream says when it has ended");
        held.Release();
        Assert.IsTrue(await turn);
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "POST /v1/stop", "GET /v1/approvals/pending" }, server.Asked);
        Assert.IsTrue(store.Lines[^1] == new Shown("status", "Stopped.") && store.Waiting is null && !store.Unsure && !store.Running);
    }

    [TestMethod]
    public async Task AStoppedTurnThatDroppedWorkSaysSoAfterTheStop()
    {
        // The server's words for what the stop dropped come after `stopped` (chat-stopped-said): they are shown
        // as Aura's reply, below "Stopped.", and what waits is still asked, as after any stopped turn.
        var said = Named("chat-stopped-said").Response.GetProperty("events")[3].GetProperty("data").GetProperty("text").GetString()!;
        var (server, store) = Conversation();
        server.Then(Named("chat-stopped-said")).Then(Named("approval-none-waiting"));
        Assert.IsTrue(await store.Say("Hi"));
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "GET /v1/approvals/pending" }, server.Asked);
        CollectionAssert.AreEqual(new[] { new Shown("status", "Stopped."), new Shown("aura", said) }, store.Lines.TakeLast(2).ToArray());
        Assert.IsTrue(store.Waiting is null && !store.Unsure && !store.Running);
    }

    [TestMethod]
    public async Task AnAllowedCardWhoseTurnIsStoppedShowsWhatWasDroppedAndAsksWhatWaits()
    {
        // The reply after a stop comes in practice on an answer's stream (approval-stopped-said): the person
        // allowed the Developer, and its finished changes were dropped at the stop. An answered card's stream
        // that ends stopped is not taken to mean nothing waits: the server is asked (Aura's answer 3, packet 28).
        var said = Named("approval-stopped-said").Response.GetProperty("events").EnumerateArray()
            .Single(one => one.GetProperty("event").GetString() == "text").GetProperty("data").GetProperty("text").GetString()!;
        var (server, store) = await WithACard();
        server.Then(Named("approval-stopped-said")).Then(Named("approval-none-waiting"));
        await store.Allow(TheCard);
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "POST /v1/approvals", "GET /v1/approvals/pending" }, server.Asked);
        CollectionAssert.AreEqual(new[] { new Shown("status", "Stopped."), new Shown("aura", said) }, store.Lines.TakeLast(2).ToArray());
        Assert.IsTrue(store.Waiting is null && !store.Unsure && !store.Running);

        // The other way, so that the question above is seen to come from the stop (Aura's review of packet 31):
        // the same stream without its `stopped` event is an answer whose turn ended whole, and nothing is asked.
        var lines = StreamTests.Lines(Named("approval-stopped-said")).ToList();
        lines.RemoveRange(lines.IndexOf("event: stopped"), 3);
        (server, store) = await WithACard();
        server.ThenStream("POST /v1/approvals", new MemoryStream(StreamTests.Sent([.. lines])));
        await store.Allow(TheCard);
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "POST /v1/approvals" }, server.Asked);
        Assert.IsTrue(store.Lines[^1] == new Shown("aura", said) && store.Waiting is null && !store.Unsure);
    }

    [TestMethod]
    public async Task WhatAStoppedTurnDroppedIsNeverJoinedToTheReplyTheStopCutShort()
    {
        // The recorded stream with part of a reply before the stop, as a turn stopped while it was answering
        // sends it. The words after `stopped` were added to that half reply, above "Stopped." (packet 28).
        var lines = StreamTests.Lines(Named("chat-stopped-said")).ToList();
        var said = Named("chat-stopped-said").Response.GetProperty("events")[3].GetProperty("data").GetProperty("text").GetString()!;
        lines.InsertRange(lines.IndexOf("event: stopped"), ["event: text", "data: {\"text\": \"Tides follow\"}", ""]);
        var (server, store) = Conversation();
        server.ThenStream("POST /v1/chat", new MemoryStream(StreamTests.Sent([.. lines]))).Then(Named("approval-none-waiting"));
        Assert.IsTrue(await store.Say("Hi"));
        CollectionAssert.AreEqual(new[] { new Shown("aura", "Tides follow"), new Shown("status", "Stopped."), new Shown("aura", said) },
            store.Lines.TakeLast(3).ToArray());
    }

    [TestMethod]
    public async Task NothingIsSentASecondTimeByItself()
    {
        var (server, store) = Conversation();
        server.ThenFails("POST /v1/chat").Then(Named("approval-none-waiting"));
        Assert.IsFalse(await store.Say("Hi"));
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "GET /v1/approvals/pending" }, server.Asked);  // asked once, then only what waits
        Assert.IsTrue(store.Lines is [{ Kind: "user", Text: "Hi" }, { Kind: "trouble" }] && !store.Unsure && !store.Running);
        Assert.IsFalse(store.Lines[^1].Text.Contains("t0ken"));
    }

    [TestMethod]
    public async Task TheConversationIsShownAsTheServerKeepsIt()
    {
        var (server, store) = Conversation();
        server.Then(Named("conversation"));
        Assert.IsTrue(await store.Load());
        var kept = Wire.Read<Conversation>(Contract.Filled(Named("conversation").Body));
        CollectionAssert.AreEqual(kept.Messages.Select(message => new Shown(message.Role == "user" ? "user" : "aura", message.Text)).ToArray(), store.Lines.ToArray());
        Assert.IsTrue(store.Lines.Count >= 2 && store.Waiting?.ApprovalId == kept.WaitingCard()?.ApprovalId && !store.Unsure);
        // A conversation with a card that waits: it is shown, and can be answered.
        var carded = JsonNode.Parse(Contract.Filled(Named("conversation").Body))!;
        carded["pending"] = JsonNode.Parse(Contract.Filled(Named("approval-waiting").Body))!["pending"]!.DeepClone();
        (server, store) = Conversation();
        server.Then("GET /v1/conversation", () => Network.Said(200, Encoding.UTF8.GetBytes(carded.ToJsonString()), "application/json"));
        Assert.IsTrue(await store.Load() && store.Waiting is { ApprovalId: "<id>" } && store.MayAllow && !store.Unsure);
        // A conversation that comes back after a turn began is let go: the turn's own stream says what is so.
        (server, store) = Conversation();
        var late = new TaskCompletionSource<HttpResponseMessage>(TaskCreationOptions.RunContinuationsAsynchronously);
        server.Then("GET /v1/conversation", (_, _) => late.Task).Then(Named("chat-turn"));
        var loading = store.Load();
        await Until(() => server.Asked.Count == 1);
        Assert.IsTrue(await store.Say("Hi"));
        late.SetResult(Recorded(Named("conversation")));
        Assert.IsFalse(await loading);
        Assert.IsTrue(store.Lines is [{ Kind: "user", Text: "Hi" }, { Kind: "aura" }]);
        // A conversation whose card can't be read: the messages are shown, and the server is asked what waits.
        var odd = JsonNode.Parse(Contract.Filled(Named("conversation").Body))!;
        odd["pending"] = new JsonObject { ["approval_id"] = "", ["actions"] = new JsonArray() };
        (server, store) = Conversation();
        server.Then("GET /v1/conversation", () => Network.Said(200, Encoding.UTF8.GetBytes(odd.ToJsonString()), "application/json")).Then(Named("approval-waiting"));
        Assert.IsTrue(await store.Load());
        CollectionAssert.AreEqual(new[] { "GET /v1/conversation", "GET /v1/approvals/pending" }, server.Asked);
        Assert.IsTrue(store.Waiting is { ApprovalId: "<id>" } && !store.Unsure);
    }

    [TestMethod]
    public async Task AnAnswerAboutWhatWaitsThatComesAfterATurnBeganIsLetGo()
    {
        var (server, store) = Conversation();
        var late = new TaskCompletionSource<HttpResponseMessage>(TaskCreationOptions.RunContinuationsAsynchronously);
        server.Then("GET /v1/approvals/pending", (_, _) => late.Task).Then(Named("approval-card"));
        var asking = store.AskWhatWaits();
        await Until(() => server.Asked.Count == 1);
        Assert.IsTrue(await store.Say("Create a folder named Project Aura.") && store.Waiting is { ApprovalId: "<id>" });
        late.SetResult(Recorded(Named("approval-none-waiting")));  // "nothing waits", said of the conversation before that turn
        Assert.IsFalse(await asking);
        Assert.IsTrue(store.Waiting is { ApprovalId: "<id>" } && !store.Unsure);
    }

    // ── the saved chats ──

    private static (Served Server, ConversationStore Conversation, ChatsStore Chats) Chats()
    {
        var (server, conversation) = Conversation();
        return (server, conversation, new ChatsStore(server.Link, server.Asks, conversation));
    }

    [TestMethod]
    public async Task TheSavedChatsAreListedReadArchivedOpenedAndDeleted()
    {
        var (server, conversation, chats) = Chats();
        server.Then(Named("chats-list"), id: "id-1");
        Assert.IsTrue(await chats.Load() && chats.Chats is [{ Id: "id-1", Title: "Plan my week.", Archived: false }] && chats.Current == "id-1" && chats.Trouble is null);
        server.Then(Named("chat-messages"), "/v1/chats/id-1/messages");
        Assert.IsTrue(await chats.Messages("id-1") is [{ Role: "user", Text: "Plan my week." }, ..]);
        server.Then(Named("chat-archive"), id: "id-1");
        Assert.IsTrue(await chats.Archive("id-1", true) && chats.Chats is [{ Archived: true }]);
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse(server.Bodies[^1]!), JsonNode.Parse("{\"id\": \"id-1\", \"archived\": true}")));
        // Opening one makes it the conversation, and the list is read again.
        server.Then(Named("chat-open")).Then(Named("chats-list"), id: "id-1");
        Assert.IsTrue(await chats.Open("id-1"));
        Assert.IsTrue(conversation.Lines is [{ Kind: "user", Text: "Plan my week." }, { Kind: "aura" }, ..]);
        var shown = conversation.Lines.ToArray();
        // Deleting a chat that is not the open one leaves the conversation as it is shown: the server's
        // answer to that is a shortened view of the open one, and never takes its place.
        server.Then(Named("chat-delete")).Then(Named("chats-list"), id: "id-1");
        Assert.IsTrue(await chats.Delete("id-2"));
        CollectionAssert.AreEqual(shown, conversation.Lines.ToArray());
        // Deleting the open one leaves a new, empty conversation.
        server.Then(Named("chat-delete")).Then(Named("chats-list"), id: "id-3");
        Assert.IsTrue(await chats.Delete("id-1") && conversation.Lines.Count == 0 && conversation.Waiting is null && chats.Current == "id-3");
        CollectionAssert.AreEqual(new[] { "GET /v1/chats", "GET /v1/chats/id-1/messages", "POST /v1/chats/archive", "POST /v1/chats/open", "GET /v1/chats",
            "POST /v1/chats/delete", "GET /v1/chats", "POST /v1/chats/delete", "GET /v1/chats" }, server.Asked);
        Assert.AreEqual(0, server.Left);
        // With the list not read yet, which chat is open is not known: it is read first.
        (server, conversation, chats) = Chats();
        server.Then(Named("chats-list"), id: "id-1").Then(Named("chat-delete")).Then(Named("chats-list"), id: "id-1");
        Assert.IsTrue(await chats.Delete("id-2"));
        CollectionAssert.AreEqual(new[] { "GET /v1/chats", "POST /v1/chats/delete", "GET /v1/chats" }, server.Asked);
    }

    /// <summary>The open chat can change without this app (it was opened on the Mac). A delete of a chat
    /// the app took for another then finds the list naming a different open chat, and reads the
    /// conversation again so that what is shown is what the server is in.</summary>
    [TestMethod]
    public async Task ADeleteThatFindsAnotherChatOpenReadsTheConversationAgain()
    {
        var (server, conversation, chats) = Chats();
        server.Then(Named("chats-list"), id: "id-1");
        Assert.IsTrue(await chats.Load() && chats.Current == "id-1");
        server.Then(Named("chat-delete")).Then(Named("chats-list"), id: "id-7").Then(Named("conversation")).Then(Named("chats-list"), id: "id-7");
        Assert.IsTrue(await chats.Delete("id-2"));
        CollectionAssert.AreEqual(new[] { "GET /v1/chats", "POST /v1/chats/delete", "GET /v1/chats", "GET /v1/conversation", "GET /v1/chats" }, server.Asked);
        Assert.IsTrue(chats.Current == "id-7" && conversation.Lines is [{ Kind: "user", Text: "Plan my week." }, ..] && !conversation.Unsure);
    }

    [TestMethod]
    public async Task ANewConversationIsReadFromTheServerAfterItIsStarted()
    {
        // The server answers a new conversation with a status alone: what is shown afterwards is what it keeps.
        var (server, conversation, chats) = Chats();
        server.Then(Named("chat-turn"));
        Assert.IsTrue(await conversation.Say("Plan my week.") && conversation.Lines.Count >= 2);
        server.Then(Named("conversation-new"))
            .Then("GET /v1/conversation", () => Network.Said(200, Encoding.UTF8.GetBytes("{\"messages\": [], \"pending\": null}"), "application/json"))
            .Then(Named("chats-list"), id: "id-2");
        Assert.IsTrue(await chats.New() && conversation.Lines.Count == 0 && conversation.Waiting is null && !conversation.Unsure && chats.Current == "id-2" && chats.Trouble is null);
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "POST /v1/conversation/new", "GET /v1/conversation", "GET /v1/chats" }, server.Asked);
        Assert.AreEqual(0, server.Left);
        // While a turn runs it is not asked for at all.
        (server, conversation, chats) = Chats();
        var held = HeldAfterThinking(Named("chat-turn"));
        server.ThenStream("POST /v1/chat", held);
        var turn = conversation.Say("Plan my week.");
        await Until(() => conversation.Running);
        Assert.IsFalse(await chats.New());
        StringAssert.Contains(chats.Trouble, "Aura is answering");
        held.Release();
        await turn;
        CollectionAssert.AreEqual(new[] { "POST /v1/chat" }, server.Asked);
        // With its answer lost, the server may have started one all the same: the conversation is read
        // again, and it is not sent a second time.
        (server, conversation, chats) = Chats();
        server.ThenFails("POST /v1/conversation/new")
            .Then("GET /v1/conversation", () => Network.Said(200, Encoding.UTF8.GetBytes("{\"messages\": [], \"pending\": null}"), "application/json"));
        Assert.IsFalse(await chats.New());
        Assert.IsTrue(chats.Trouble is { Length: > 0 } && chats.Current is null && !conversation.Unsure);
        CollectionAssert.AreEqual(new[] { "POST /v1/conversation/new", "GET /v1/conversation" }, server.Asked);
    }

    [TestMethod]
    public async Task AnIdThatIsNoIdIsARefusalAndIsNotSentSomeOtherWay()
    {
        var (server, conversation, chats) = Chats();
        server.Then(Named("chats-list"), id: "id-1");
        Assert.IsTrue(await chats.Load());
        foreach (var bad in new[] { "..", "", "a/b", "../conversation", "a b", "<id>", new string('a', 65) })
        {
            Assert.IsNull(await chats.Messages(bad), bad);
            Assert.IsTrue(chats.Trouble is { Length: > 0 }, bad);
            Assert.IsFalse(await chats.Open(bad) || await chats.Delete(bad) || await chats.Archive(bad, true), bad);
            Assert.IsTrue(chats.Trouble is { Length: > 0 } && !conversation.Unsure, bad);
        }
        CollectionAssert.AreEqual(new[] { "GET /v1/chats" }, server.Asked);
        Assert.AreEqual(0, conversation.Lines.Count);
        // A chat the server doesn't have: its own sentence, and the conversation is left as it is.
        server.Then(Named("chat-messages-unknown"));
        Assert.IsNull(await chats.Messages("nope"));
        Assert.AreEqual("There's no saved chat with that id.", chats.Trouble);
        server.Then(Named("chat-open-unknown"));
        Assert.IsFalse(await chats.Open("nope"));
        Assert.IsTrue(chats.Trouble is { Length: > 0 } && conversation.Lines.Count == 0 && !conversation.Unsure);
    }

    [TestMethod]
    public async Task AChatSwitchAndATurnNeverCross()
    {
        // No chat is opened, and the open one is not deleted, while a turn runs.
        var (server, conversation, chats) = Chats();
        server.Then(Named("chats-list"), id: "id-1");
        await chats.Load();
        var held = HeldAfterThinking(Named("chat-turn"));
        server.ThenStream("POST /v1/chat", held);
        var turn = conversation.Say("Hi");
        await Until(() => conversation.Running);
        Assert.IsFalse(await chats.Open("id-2") || await chats.Delete("id-1"));
        Assert.IsTrue(chats.Trouble is { Length: > 0 });
        CollectionAssert.AreEqual(new[] { "GET /v1/chats", "POST /v1/chat" }, server.Asked);
        held.Release();
        Assert.IsTrue(await turn);

        // And while a chat is being opened no message goes out and no card can be answered: the chat the
        // server ends up in and the one shown can't come apart.
        (server, conversation, chats) = Chats();
        server.Then(Named("approval-card"));
        await conversation.Say("Create a folder named Project Aura.");
        var opened = new TaskCompletionSource<HttpResponseMessage>(TaskCreationOptions.RunContinuationsAsynchronously);
        server.Then("POST /v1/chats/open", (_, _) => opened.Task).Then(Named("chats-list"), id: "id-1");
        var opening = chats.Open("id-1");
        await Until(() => server.Asked.Count == 2);
        Assert.IsTrue(conversation.Waiting is null && !conversation.MayAllow);
        Assert.IsFalse(await conversation.Say("Hi") || await conversation.Allow(TheCard) || await conversation.Deny(TheCard) || await conversation.Load() || await conversation.AskWhatWaits());
        Assert.IsFalse(await chats.Open("id-2"));  // nor a second switch on top of the first
        Assert.AreEqual(2, server.Asked.Count);
        opened.SetResult(Recorded(Named("chat-open")));
        Assert.IsTrue(await opening && conversation.Lines is [{ Kind: "user", Text: "Plan my week." }, ..]);
    }

    [TestMethod]
    public async Task AChatOpenedOrDeletedWithItsAnswerLostLeavesNoCardAnswerableUntilTheServerSays()
    {
        var (server, conversation, chats) = Chats();
        server.Then(Named("approval-card"));
        Assert.IsTrue(await conversation.Say("Create a folder named Project Aura.") && conversation.Waiting is not null);
        // The request went out and no answer came back: the server may have opened the chat and settled
        // the card. The conversation is read again, as the server has it now.
        server.Then(Named("chats-list"), id: "id-9");
        Assert.IsTrue(await chats.Load() && chats.Current == "id-9");
        server.ThenFails("POST /v1/chats/open").Then(Named("conversation"));
        Assert.IsFalse(await chats.Open("id-1"));
        CollectionAssert.AreEqual(new[] { "POST /v1/chat", "GET /v1/chats", "POST /v1/chats/open", "GET /v1/conversation" }, server.Asked);
        Assert.IsTrue(conversation.Waiting is null && !conversation.Unsure && chats.Trouble is { Length: > 0 });
        Assert.IsTrue(conversation.Lines is [{ Kind: "user", Text: "Plan my week." }, ..]);
        Assert.IsNull(chats.Current);  // which chat is open is not known until the list is read again
        // The conversation can't be read again either: what waits is not known, and the old card is not offered.
        (server, conversation, chats) = Chats();
        server.Then(Named("approval-card"));
        await conversation.Say("Create a folder named Project Aura.");
        server.ThenFails("POST /v1/chats/open").ThenFails("GET /v1/conversation");
        Assert.IsFalse(await chats.Open("id-1"));
        Assert.IsTrue(conversation.Unsure && conversation.Waiting is null && !await conversation.Allow(TheCard));
        // An answer that can't be read is the same.
        (server, conversation, chats) = Chats();
        server.Then(Named("approval-card"));
        await conversation.Say("Create a folder named Project Aura.");
        server.Then("POST /v1/chats/open", () => Network.Said(200, Encoding.UTF8.GetBytes("{\"messages\": 7}"), "application/json")).Then(Named("conversation"));
        Assert.IsFalse(await chats.Open("id-1"));
        Assert.IsTrue(server.Asked[^1] == "GET /v1/conversation" && conversation.Waiting is null && chats.Trouble is { Length: > 0 });
        // A refusal is the server's word that nothing changed: the card still waits, and nothing more is asked.
        (server, conversation, chats) = Chats();
        server.Then(Named("approval-card"));
        await conversation.Say("Create a folder named Project Aura.");
        server.Then(Named("chat-open-unknown"));
        Assert.IsFalse(await chats.Open("nope"));
        Assert.IsTrue(conversation.Waiting is { ApprovalId: "<id>" } && !conversation.Unsure && server.Asked.Count == 2);
    }

    // ── when things go wrong around a turn ──

    [TestMethod]
    public async Task TheAppClosingInTheMiddleOfATurnEndsItWithoutAnError()
    {
        var (server, store) = Conversation();
        var held = HeldAfterThinking(Named("chat-turn"));
        server.ThenStream("POST /v1/chat", held);
        var turn = store.Say("Hi");
        await Until(() => store.Running && server.Asked.Count == 1);
        server.Link.Dispose();  // the window closed
        await turn.WaitAsync(TimeSpan.FromSeconds(10));  // it ends, and with an answer: no error of .NET's reaches the caller
        Assert.IsTrue(!store.Running && store.Unsure && store.Waiting is null);
        // Whatever is asked of it afterwards is answered the same way, and nothing is sent.
        Assert.IsFalse(await store.Say("Again") || await store.AskWhatWaits() || await store.Load() || await store.Stop());
        Assert.AreEqual(1, server.Asked.Count);
        var (_, _, chats) = (server, store, new ChatsStore(server.Link, server.Asks, store));
        Assert.IsFalse(await chats.Load() || await chats.Open("id-1"));
        Assert.IsTrue(chats.Trouble is { Length: > 0 } && server.Asked.Count == 1);
    }

    [TestMethod]
    public async Task AListenerThatThrowsNeverLeavesTheStoreRunningForEver()
    {
        var (server, store) = Conversation();
        var broken = true;
        store.Changed += () =>
        {
            if (broken && store.Lines.Any(line => line.Kind == "aura"))
            {
                throw new InvalidOperationException("the window was touched from the wrong thread");
            }
        };
        server.Then(Named("approval-card"));
        // The card's turn: fine, no reply line in it. Then a turn whose reply makes the listener throw.
        Assert.IsTrue(await store.Say("Create a folder named Project Aura."));
        server.Then(Named("approval-denied"));
        var thrown = await Assert.ThrowsExactlyAsync<InvalidOperationException>(() => store.Deny(TheCard));
        Assert.AreEqual("the window was touched from the wrong thread", thrown.Message);
        Assert.IsTrue(!store.Running && store.Unsure && store.Waiting is null, "the turn is over, and what waits is not known");
        // The same for a message: nothing made the store unsure before it, and the error does.
        var (other, second) = Conversation();
        second.Changed += () =>
        {
            if (second.Lines.Any(line => line.Kind == "aura"))
            {
                throw new InvalidOperationException("again");
            }
        };
        other.Then(Named("chat-turn"));
        await Assert.ThrowsExactlyAsync<InvalidOperationException>(() => second.Say("Hi"));
        Assert.IsTrue(!second.Running && second.Unsure && other.Asked.Count == 1);
        // And for a chat switch: a listener that throws as the conversation is held doesn't leave it held.
        var (third, held, chats) = Chats();
        var throwing = true;
        held.Changed += () =>
        {
            if (throwing)
            {
                throw new InvalidOperationException("once more");
            }
        };
        await Assert.ThrowsExactlyAsync<InvalidOperationException>(() => chats.Open("id-1"));
        Assert.IsEmpty(third.Asked);
        throwing = false;
        third.Then(Named("chat-turn")).Then(Named("chat-open")).Then(Named("chats-list"), id: "id-1");
        Assert.IsTrue(await held.Say("Hi") && await chats.Open("id-1"));
        // The store works again once its listener does.
        broken = false;
        server.Then(Named("approval-none-waiting")).Then(Named("chat-turn"));
        Assert.IsTrue(await store.AskWhatWaits() && !store.Unsure && await store.Say("Hi"));
    }

    [TestMethod]
    public async Task WhatARestartCutShortIsSaid()
    {
        var noted = JsonNode.Parse(Contract.Filled(Named("conversation").Body))!;
        noted["recovery_note"] = "A restart cut this short: the folder may not have been made.";
        var (server, store) = Conversation();
        server.Then("GET /v1/conversation", () => Network.Said(200, Encoding.UTF8.GetBytes(noted.ToJsonString()), "application/json"));
        Assert.IsTrue(await store.Load());
        Assert.AreEqual(new Shown("status", "A restart cut this short: the folder may not have been made."), store.Lines[^1]);
        Assert.IsTrue(store.Lines.Count == noted["messages"]!.AsArray().Count + 1);
    }
}
