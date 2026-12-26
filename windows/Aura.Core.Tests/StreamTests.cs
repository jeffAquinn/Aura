using Aura.Core;

namespace Aura.Core.Tests;

/// <summary>The event stream is read by the library's own parser (phase W2, T3).</summary>
[TestClass]
public sealed class StreamTests
{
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
        CollectionAssert.AreEqual(new[] { "approval-allowed", "approval-card", "approval-denied", "chat-turn" }, streams.Select(example => example.Name).ToArray());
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
        // The server ends such a turn with an `error` or a `stopped` event before `done`. contract/v1/ has
        // no example of either yet, so these are the lines as the server writes them (server.py, broadcast.py)
        // and as the Mac app reads them. Passed over, a turn that failed showed the person nothing.
        var failed = Feed("event: model", "data: {\"provider\": \"ollama\", \"model\": \"m\"}", "", "event: thinking", "data: {\"turn_id\": \"t-1\"}", "",
            "event: error", "data: {\"message\": \"Aura can't reach its language model. Make sure Ollama is running, then try again.\"}", "", "event: done", "data: {}", "");
        Assert.IsTrue(failed is [ModelNamed, Thinking, TurnFailed { Message: "Aura can't reach its language model. Make sure Ollama is running, then try again." }, Done]);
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
