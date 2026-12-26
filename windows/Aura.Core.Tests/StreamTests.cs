using Aura.Core;

namespace Aura.Core.Tests;

/// <summary>The event stream is read by the library's own parser (phase W2, T3).</summary>
[TestClass]
public sealed class StreamTests
{
    /// <summary>Every stream in contract/v1/, by name.</summary>
    public static readonly string[] Streams =
        ["approval-allowed", "approval-card", "approval-denied", "chat-failed", "chat-stopped", "chat-turn", "plan-card", "plan-step-card"];

    /// <summary>One example's stream as the lines the server writes: an event line, a data line and
    /// an empty line for each event.</summary>
    public static string[] Lines(Example example) =>
    [
        .. example.Response.GetProperty("events").EnumerateArray().SelectMany(recorded => new[]
        {
            $"event: {recorded.GetProperty("event").GetString()}", $"data: {Contract.Filled(recorded.GetProperty("data"))}", "",
        }),
    ];

    /// <summary>The fields of a recorded event that the library reads into nothing, by example, each
    /// as `event: path`. A field the server adds to an event fails here until it is read or written
    /// down, as with the answers. A plan and a step are held through the types that read them.</summary>
    private static readonly Dictionary<string, string[]> Ignored = new()
    {
        ["chat-stopped"] = ["stopped: tools", "stopped: turn_id"],
        ["plan-card"] = ["approval: actions[].plan.criteria", "approval: actions[].plan.gaps", "approval: actions[].plan.steps[].check",
            "approval: actions[].plan.steps[].check_line"],
    };

    /// <summary>One example's stream through the parser, a line at a time, as the client feeds it.</summary>
    public static List<TurnEvent> Read(Example example)
    {
        var (parser, events) = (new EventStreamParser(), new List<TurnEvent>());
        foreach (var recorded in example.Response.GetProperty("events").EnumerateArray())
        {
            string[] lines = [$"event: {recorded.GetProperty("event").GetString()}", $"data: {Contract.Filled(recorded.GetProperty("data"))}", ""];
            var read = lines.Select(parser.Feed).Where(read => read is not null).ToArray();
            Assert.AreEqual(1, read.Length, $"{example.Name}: one event for each event, data and empty line");
            events.Add(read[0]!);
        }
        Assert.IsFalse(parser.Unfinished);
        return events;
    }

    [TestMethod]
    public void EveryStreamedEventIsOneTheLibraryKnows()
    {
        var streams = Contract.Examples.Where(example => example.Streams).ToArray();
        CollectionAssert.AreEqual(Streams, streams.Select(example => example.Name).ToArray());
        foreach (var example in streams)
        {
            var events = Read(example);
            Assert.AreEqual(example.Response.GetProperty("events").GetArrayLength(), events.Count);
            Assert.IsFalse(events.OfType<Unknown>().Any(), $"{example.Name} holds an event the library has no type for");
            Assert.IsInstanceOfType<Done>(events[^1], $"{example.Name} ends with done");
            Assert.AreEqual(1, events.OfType<Thinking>().Count(thinking => thinking.TurnId.Length > 0));
        }
        var reply = Read(Contract.Named("chat-turn"));
        Assert.IsTrue(reply[0] is ModelNamed { Provider.Length: > 0, Model.Length: > 0 } && reply.OfType<ReplyText>().Any(text => text.Text.Length > 0));
        Assert.IsTrue(Read(Contract.Named("approval-allowed")).OfType<StatusLine>().Any(status => status.Text.Length > 0));
    }

    [TestMethod]
    public void EveryFieldOfARecordedEventIsReadOrWrittenDown()
    {
        foreach (var example in Streams.Select(Contract.Named))
        {
            var unread = new SortedSet<string>(StringComparer.Ordinal);
            foreach (var (recorded, read) in example.Response.GetProperty("events").EnumerateArray().Zip(Read(example)))
            {
                var name = recorded.GetProperty("event").GetString()!;
                using var data = System.Text.Json.JsonDocument.Parse(Contract.Filled(recorded.GetProperty("data")));
                unread.UnionWith(Contract.Unread(data.RootElement, read is CardRaised raised ? raised.Card : read).Select(path => $"{name}: {path}"));
                if (read is CardRaised { Card: var card })
                {
                    // A plan and a step are kept as they came and read on demand: held through those types.
                    foreach (var (action, asked) in card.Actions.Zip(data.RootElement.GetProperty("actions").EnumerateArray()))
                    {
                        Assert.AreEqual(asked.TryGetProperty("plan", out var plan), action.PlanAsked() is not null, $"{example.Name}: the plan");
                        Assert.AreEqual(asked.TryGetProperty("step", out var step), action.StepServed() is not null, $"{example.Name}: the step");
                        unread.UnionWith(Contract.Unread(plan, action.PlanAsked(), "actions[].plan").Select(path => $"{name}: {path}"));
                        unread.UnionWith(Contract.Unread(step, action.StepServed(), "actions[].step").Select(path => $"{name}: {path}"));
                    }
                }
            }
            var ignored = Ignored.GetValueOrDefault(example.Name, []).Order(StringComparer.Ordinal).ToArray();
            CollectionAssert.AreEqual(ignored, unread.ToArray(), $"{example.Name}: unread [{string.Join(", ", unread)}], written down [{string.Join(", ", ignored)}]");
        }
        Assert.IsTrue(Ignored.Keys.All(Streams.Contains));
    }

    [TestMethod]
    public void APlansCardCarriesThePlanAndAStepsCardItsStep()
    {
        var asks = Read(Contract.Named("plan-card")).OfType<CardRaised>().Single().Card;
        Assert.IsTrue(asks.ApprovalId.Length > 0 && asks.Actions is [{ Tool: "make_plan", Description.Length: > 0 }]);
        var plan = asks.Actions[0].PlanAsked()!;
        Assert.IsTrue(plan is { Goal: "Write a note on tides", Replaces: null } && asks.Actions[0].StepServed() is null);
        Assert.IsTrue(plan.Steps is [{ Id: "s1", Tool: "search_vault", After.Count: 0, DoneWhen: "listed" },
            { Id: "s2", Does: "Save the note", Tool: "write_file", After: ["s1"], DoneWhen: "saved" }]);
        // A plan's card is answered as any card is, and Deny is the answer when the person gives none.
        Assert.AreEqual("deny", Contract.Named("plan-card").Client!.Value.GetProperty("default").GetString());
        Assert.IsTrue(CardRules.WhenNoneIsGiven(asks) is { Approvals: [false] } none && none.ApprovalId == asks.ApprovalId);
        var serves = Read(Contract.Named("plan-step-card")).OfType<CardRaised>().Single().Card;
        Assert.IsTrue(serves.Actions is [{ Tool: "write_file" }] && serves.Actions[0].PlanAsked() is null);
        Assert.IsTrue(serves.Actions[0].StepServed() is { Plan.Length: > 0, Goal: "Write a note on tides", Step: "s2", Index: 2, Total: 2, Does: "Save the note" });
        // A plan or a step that can't be read doesn't lose the card: it is still shown, by its words, and answered by its id.
        var odd = Feed("event: approval", "data: {\"actions\": [{\"tool\": \"make_plan\", \"args\": {}, \"description\": \"Start this plan?\", "
            + "\"plan\": {\"steps\": 7}, \"step\": \"s2\"}], \"approval_id\": \"a-1\"}", "");
        Assert.IsTrue(odd is [CardRaised { Card: { ApprovalId: "a-1", Actions: [{ Tool: "make_plan" }] } card }]
            && card.Actions[0].PlanAsked() is null && card.Actions[0].StepServed() is null && CardRules.Deny(card).Approvals is [false]);
    }

    [TestMethod]
    public void TheKeepAliveCommentIsPassedOverAndIsNoEvent()
    {
        var parser = new EventStreamParser();
        string[] lines = [": working", "", "event: text", "data: {\"text\": \"Hi\"}", ": working", "", ""];
        var events = lines.Select(parser.Feed).Where(read => read is not null).ToArray();
        Assert.IsTrue(events is [ReplyText { Text: "Hi" }] && !parser.Unfinished);
        // The same stream with each line ending in a carriage return as well, as some readers hand them over.
        var returned = new EventStreamParser();
        Assert.IsTrue(lines.Select(line => returned.Feed(line + "\r")).Where(read => read is not null).ToArray() is [ReplyText { Text: "Hi" }] && !returned.Unfinished);
    }

    [TestMethod]
    public void AStreamThatIsntOneEventLineAndOneDataLineIsRefused()
    {
        Assert.ThrowsExactly<FormatException>(() => Feed("event: text", "data: {}", "data: {}"));
        Assert.ThrowsExactly<FormatException>(() => Feed("event: text", "event: text"));
        Assert.ThrowsExactly<FormatException>(() => Feed("data: {\"text\": \"Hi\"}", ""));
        Assert.ThrowsExactly<FormatException>(() => Feed("event: text", ""));
        Assert.ThrowsExactly<FormatException>(() => Feed("text: Hi"));
        var cut = new EventStreamParser();
        cut.Feed("event: text");
        Assert.IsTrue(cut.Unfinished);
    }

    [TestMethod]
    public void AnEventTheLibraryHasNoTypeForIsKeptAsItCameAndOneThatLacksItsFieldsIsAnError()
    {
        Assert.IsTrue(Feed("event: something_new", "data: {\"a\": 1}", "") is [Unknown { Name: "something_new", Data: "{\"a\": 1}" }]);
        Assert.ThrowsExactly<System.Text.Json.JsonException>(() => Feed("event: thinking", "data: {}", ""));
        Assert.ThrowsExactly<System.Text.Json.JsonException>(() => Feed("event: approval", "data: {\"actions\": []}", ""));  // a card with no id
    }

    [TestMethod]
    public void AnEventThatCantBeReadIsAnErrorForThatEventAndTheNextIsRead()
    {
        // Code review, 2026-12-25: the event in hand was kept when reading it failed, so every line
        // after it failed too and the stream's end was never seen.
        string[][] broken = [["event: thinking", "data: {}", ""], ["event: text", "event: text"], ["event: text", "data: {}", "data: {}"], ["text: Hi"], ["event: text", ""]];
        foreach (var lines in broken)
        {
            var parser = new EventStreamParser();
            try
            {
                foreach (var line in lines)
                {
                    parser.Feed(line);
                }
                Assert.Fail($"'{string.Join("|", lines)}' was read");
            }
            catch (Exception error) when (error is FormatException or System.Text.Json.JsonException)
            {
            }
            Assert.IsFalse(parser.Unfinished, string.Join("|", lines));
            string[] next = ["event: text", "data: {\"text\": \"Hi\"}", "", "event: done", "data: {}", ""];
            var read = next.Select(parser.Feed).Where(read => read is not null).ToArray();
            Assert.IsTrue(read is [ReplyText { Text: "Hi" }, Done], string.Join("|", lines));
        }
    }

    [TestMethod]
    public void ATurnThatFailsOrIsStoppedSaysSo()
    {
        // The server ends such a turn with an `error` or a `stopped` event before `done` (chat-failed,
        // chat-stopped). Passed over, a turn that failed showed the person nothing.
        var words = Contract.Named("chat-failed").Response.GetProperty("events")[2].GetProperty("data").GetProperty("message").GetString()!;
        Assert.IsTrue(words.Length > 20 && Read(Contract.Named("chat-failed")) is [ModelNamed, Thinking, TurnFailed failed, Done] && failed.Message == words);
        Assert.IsTrue(Read(Contract.Named("chat-stopped")) is [ModelNamed, Thinking, TurnStopped { Partial: false }, Done]);
        Assert.IsTrue(Feed("event: stopped", "data: {\"turn_id\": \"t-1\", \"tools\": 1, \"partial\": true}", "") is [TurnStopped { Partial: true }]);
        Assert.IsTrue(Feed("event: stopped", "data: {}", "") is [TurnStopped { Partial: false }]);
        Assert.ThrowsExactly<System.Text.Json.JsonException>(() => Feed("event: error", "data: {}", ""));  // a failure with no words is not one
    }

    private static TurnEvent[] Feed(params string[] lines)
    {
        var parser = new EventStreamParser();
        return [.. lines.Select(parser.Feed).Where(read => read is not null).Select(read => read!)];
    }
}
