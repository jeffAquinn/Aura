using Aura.Core;

namespace Aura.Core.Tests;

/// <summary>The event stream is read by the library's own parser (phase W2, T3).</summary>
[TestClass]
public sealed class StreamTests
{
    /// <summary>Every stream in contract/v1/, by name.</summary>
    public static readonly string[] Streams =
        ["approval-allowed", "approval-card", "approval-denied", "approval-stopped-said", "chat-failed", "chat-line-ends", "chat-stopped-said", "chat-stopped", "chat-turn", "plan-card", "plan-step-card"];

    /// <summary>One example's stream as the lines the server writes: an event line, a data line and
    /// an empty line for each event. Where an event keeps its data line as the server wrote it (`wire`),
    /// that line is used and not this program's own writing of the same JSON.</summary>
    public static string[] Lines(Example example) =>
    [
        .. example.Response.GetProperty("events").EnumerateArray().SelectMany(recorded => new[]
        {
            $"event: {recorded.GetProperty("event").GetString()}", $"data: {Data(recorded)}", "",
        }),
    ];

    /// <summary>A recorded event's data line: as the server wrote it where the example keeps that
    /// (`wire`), and otherwise this program's writing of the recorded JSON.</summary>
    private static string Data(System.Text.Json.JsonElement recorded) =>
        recorded.TryGetProperty("wire", out var wire) ? wire.GetString()! : Contract.Filled(recorded.GetProperty("data"));

    /// <summary>One example's stream as the bytes the server sends: each event is its event line, its
    /// data line and an empty line, every line ended by a line feed, in UTF-8.</summary>
    public static byte[] Bytes(Example example) => Sent(Lines(example));

    /// <summary>These lines as the server sends them: each ended by a line feed, in UTF-8.</summary>
    public static byte[] Sent(params string[] lines) => System.Text.Encoding.UTF8.GetBytes(string.Concat(lines.Select(line => line + "\n")));

    /// <summary>An event as text, to compare two readings of the same stream.</summary>
    private static string Shown(TurnEvent read) => $"{read.GetType().Name} {System.Text.Json.JsonSerializer.Serialize(read, read.GetType())}";

    /// <summary>The fields of a recorded event that the library reads into nothing, by example, each
    /// as `event: path`. A field the server adds to an event fails here until it is read or written
    /// down, as with the answers. A plan and a step are held through the types that read them.</summary>
    private static readonly Dictionary<string, string[]> Ignored = new()
    {
        ["approval-stopped-said"] = ["stopped: tools", "stopped: turn_id"],
        ["chat-stopped"] = ["stopped: tools", "stopped: turn_id"],
        ["chat-stopped-said"] = ["stopped: tools", "stopped: turn_id"],
        ["plan-card"] = ["approval: actions[].plan.criteria", "approval: actions[].plan.gaps", "approval: actions[].plan.steps[].check",
            "approval: actions[].plan.steps[].check_line"],
    };

    /// <summary>One example's stream through the library's reader, an event at a time, as the bytes come.</summary>
    public static List<TurnEvent> Read(Example example)
    {
        var (reader, events) = (new TurnReader(), new List<TurnEvent>());
        foreach (var recorded in example.Response.GetProperty("events").EnumerateArray())
        {
            var read = reader.Take(Sent($"event: {recorded.GetProperty("event").GetString()}", $"data: {Data(recorded)}", ""));
            Assert.AreEqual(1, read.Count, $"{example.Name}: one event for each event, data and empty line");
            events.Add(read[0]);
        }
        Assert.IsTrue(reader.End().Whole, $"{example.Name}: read to its end, with nothing left in hand");
        return events;
    }

    /// <summary>The example the contract keeps for this: a reply with U+2028, U+2029 and U+0085, and the
    /// data lines as the server wrote them, the three escaped. Read from the bytes that were sent, the
    /// reply is whole, character for character.</summary>
    [TestMethod]
    public void AReplyWithACharacterSomeReadersTakeForALineEndIsReadWholeFromTheBytesThatWereSent()
    {
        var example = Contract.Named("chat-line-ends");
        var texts = example.Response.GetProperty("events").EnumerateArray().Where(recorded => recorded.GetProperty("event").GetString() == "text").ToArray();
        Assert.IsTrue(texts.Length >= 1 && texts.All(recorded => recorded.TryGetProperty("wire", out _)));
        var said = string.Concat(texts.Select(recorded => recorded.GetProperty("data").GetProperty("text").GetString()));
        Assert.AreEqual("one\u2028two\u2029three\u0085four", said);
        var sent = System.Text.Encoding.UTF8.GetString(Bytes(example));
        Assert.IsFalse(sent.Contains('\u2028') || sent.Contains('\u2029') || sent.Contains('\u0085'), "the server wrote the three escaped");
        Assert.AreEqual(said, string.Concat(Read(example).OfType<ReplyText>().Select(text => text.Text)));
        // A byte at a time, the same.
        var reader = new TurnReader();
        var events = Bytes(example).SelectMany(one => reader.Take([one])).ToArray();
        Assert.IsTrue(reader.End().Whole && string.Concat(events.OfType<ReplyText>().Select(text => text.Text)) == said);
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
    public void TheRawStreamIsCutIntoLinesByTheLibraryHoweverItArrives()
    {
        foreach (var example in Streams.Select(Contract.Named))
        {
            var (bytes, expected) = (Bytes(example), Read(example).Select(Shown).ToArray());
            // All at once, a byte at a time, and in two pieces cut at every place there is.
            var whole = new TurnReader();
            CollectionAssert.AreEqual(expected, whole.Take(bytes).Select(Shown).ToArray(), example.Name);
            Assert.IsTrue(whole.End().Whole, example.Name);
            var slow = new TurnReader();
            var one = new List<string>();
            foreach (var piece in bytes)
            {
                one.AddRange(slow.Take([piece]).Select(Shown));
            }
            CollectionAssert.AreEqual(expected, one, $"{example.Name}, a byte at a time");
            Assert.IsTrue(slow.End().Whole, example.Name);
            for (var cut = 0; cut <= bytes.Length; cut++)
            {
                var two = new TurnReader();
                string[] read = [.. two.Take(bytes.AsSpan(0, cut)).Select(Shown), .. two.Take(bytes.AsSpan(cut)).Select(Shown)];
                CollectionAssert.AreEqual(expected, read, $"{example.Name}, cut at {cut}");
                Assert.IsTrue(two.End().Whole, $"{example.Name}, cut at {cut}");
                // And a stream that stops at that place is not whole, unless that place is its end.
                var stopped = new TurnReader();
                stopped.Take(bytes.AsSpan(0, cut));
                Assert.AreEqual(cut == bytes.Length, stopped.End().Whole, $"{example.Name}, stopped at {cut}");
            }
        }
    }

    [TestMethod]
    public void ALineEndsAtALineFeedAndNowhereElse()
    {
        // Each of these three is the end of a line to some reader, .NET's own among them, and none is one
        // here: the reply is one event, with every character in it. The server writes them escaped since
        // 2026-12-26; the library reads a stream that holds them raw all the same, whoever wrote it.
        var said = "one\u2028two\u2029three\u0085four";
        var count = 0;
        foreach (var _ in said.AsSpan().EnumerateLines())
        {
            count++;
        }
        Assert.IsTrue(count > 1, "a reader that cuts at these would cut this reply's event in two");
        var reader = new TurnReader();
        var read = reader.Take(Sent("event: text", $"data: {{\"text\": \"{said}\"}}", "", "event: done", "data: {}", ""));
        Assert.IsTrue(read is [ReplyText text, Done] && text.Text == said && reader.End().Whole);
        // Characters of two, three and four bytes, with the stream cut inside each of them.
        var wide = "caf\u00e9 \u6f22\u5b57 \ud83d\ude00";
        var bytes = Sent("event: text", $"data: {{\"text\": \"{wide}\"}}", "", "event: done", "data: {}", "");
        for (var cut = 0; cut <= bytes.Length; cut++)
        {
            var pieces = new TurnReader();
            TurnEvent[] got = [.. pieces.Take(bytes.AsSpan(0, cut)), .. pieces.Take(bytes.AsSpan(cut))];
            Assert.IsTrue(got is [ReplyText reply, Done] && reply.Text == wide && pieces.End().Whole, $"cut at {cut}");
        }
        // A line ended by a carriage return and a line feed is the same line: some servers and proxies write both.
        var both = new TurnReader();
        Assert.IsTrue(both.Take(System.Text.Encoding.UTF8.GetBytes("event: text\r\ndata: {\"text\": \"Hi\"}\r\n\r\nevent: done\r\ndata: {}\r\n\r\n")) is [ReplyText { Text: "Hi" }, Done] && both.End().Whole);
        // A carriage return by itself ends no line: what follows it is the same line, and that line is none of the stream's.
        var alone = new TurnReader();
        var odd = alone.Take(System.Text.Encoding.UTF8.GetBytes("event: text\rdata: {\"text\": \"Hi\"}\n\nevent: done\ndata: {}\n\n"));
        Assert.IsTrue(odd.OfType<Unreadable>().Any() && odd[^1] is Done && !alone.End().Whole);
        Assert.AreEqual(AfterStream.AskWhatWaits, CardRules.AfterTheStream(alone.End()));
        // The keep-alive comment, as bytes.
        var kept = new TurnReader();
        Assert.IsTrue(kept.Take(Sent(": working", "", "event: done", "data: {}", "", ": working", "")) is [Done] && kept.End().Whole);
    }

    [TestMethod]
    public void BytesThatAreNotTextAreAnEventThatCantBeReadAndNeverMadeUp()
    {
        var card = Bytes(Contract.Named("approval-card"));
        var at = card.AsSpan().IndexOf("create_folder"u8);
        Assert.IsTrue(at > 0);
        // One byte of the card's own line is no UTF-8. Nothing is put in its place: the card is not read, the
        // rest of the stream is, and the stream's end says to ask what waits.
        foreach (byte bad in new byte[] { 0xFF, 0xC0, 0x80 })
        {
            var spoiled = (byte[])card.Clone();
            spoiled[at] = bad;
            var reader = new TurnReader();
            var read = reader.Take(spoiled);
            Assert.IsTrue(read.OfType<Unreadable>().Any(unreadable => unreadable.Why.Length > 0) && !read.OfType<CardRaised>().Any() && read[^1] is Done, $"{bad:X2}");
            Assert.IsTrue(!reader.End().Whole && CardRules.AfterTheStream(reader.End()) == AfterStream.AskWhatWaits, $"{bad:X2}");
        }
        // A stream that stops inside a character, after its last event: not whole.
        var cut = new TurnReader();
        Assert.IsTrue(cut.Take([.. Bytes(Contract.Named("chat-turn")), 0xE2, 0x80]) is [.., Done] && !cut.End().Whole);
        // The lines themselves: whole lines only, a line that is not text as null, and what is left over.
        var lines = new StreamLines();
        Assert.IsTrue(lines.Take("a\nb"u8) is ["a"] && lines.Unfinished);
        Assert.IsTrue(lines.Take("c\n\n"u8) is ["bc", ""] && !lines.Unfinished);
        Assert.IsTrue(lines.Take([0xFF, (byte)'\n', (byte)'x', (byte)'\n']) is [null, "x"]);
    }

    [TestMethod]
    public void BytesAreTheOnlyWayIntoAReader()
    {
        // An app can hand the reader bytes and ask how the stream ended, and nothing else: there is no way
        // to hand it lines that the app cut for itself, and the line-by-line parser is not the app's to use.
        var open = typeof(TurnReader).GetMethods(System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.DeclaredOnly)
            .Select(method => method.Name).Order(StringComparer.Ordinal).ToArray();
        CollectionAssert.AreEqual(new[] { "End", "Take" }, open);
        var takes = typeof(TurnReader).GetMethod("Take")!.GetParameters().Single().ParameterType;
        Assert.AreEqual(typeof(ReadOnlySpan<byte>), takes);
        Assert.IsFalse(typeof(TurnReader).Assembly.GetExportedTypes().Any(type => type.Name.Contains("Parser")));
    }

    [TestMethod]
    public void ALineThatNeverEndsIsNotKept()
    {
        // A line may be only so long. One that goes on is let go and passed over to its end, where it counts
        // as a line that can't be read; the lines after it are read as ever.
        var lines = new StreamLines(longest: 8);
        Assert.IsTrue(lines.Take("12345678\n"u8) is ["12345678"] && !lines.Unfinished);
        Assert.IsTrue(lines.Take("123456789"u8).Count == 0 && lines.Unfinished);
        Assert.IsTrue(lines.Take(new byte[100_000]).Count == 0 && lines.Unfinished);  // and still nothing is kept of it
        Assert.IsTrue(lines.Take("\nok\n"u8) is [null, "ok"] && !lines.Unfinished);
        Assert.ThrowsExactly<ArgumentOutOfRangeException>(() => new StreamLines(longest: 0));
        Assert.ThrowsExactly<ArgumentOutOfRangeException>(() => new TurnReader(longestLine: -1));
        // In a turn: the card's own line is too long. It is not read, the stream's end is, and the end says to ask.
        var card = Lines(Contract.Named("approval-card"));
        var limit = card.Where((_, at) => at != 7).Max(line => line.Length);  // every other line fits, to the byte
        var reader = new TurnReader(longestLine: limit);
        Assert.IsTrue(card[7].Length > limit && card[6] == "event: approval");
        var read = reader.Take(Sent(card));
        Assert.IsTrue(read.OfType<Unreadable>().Any() && !read.OfType<CardRaised>().Any() && read[^1] is Done);
        Assert.IsTrue(!reader.End().Whole && CardRules.AfterTheStream(reader.End()) == AfterStream.AskWhatWaits);
        // A stream that stops inside such a line is not whole either.
        var endless = new TurnReader(longestLine: 200);  // every line of this stream fits
        Assert.IsTrue(endless.Take([.. Bytes(Contract.Named("chat-turn")), .. new byte[5_000]]) is [.., Done] && !endless.End().Whole);
    }

    [TestMethod]
    public void TheKeepAliveCommentIsPassedOverAndIsNoEvent()
    {
        string[] lines = [": working", "", "event: text", "data: {\"text\": \"Hi\"}", ": working", "", ""];
        Assert.IsTrue(Feed(lines) is [ReplyText { Text: "Hi" }]);
        // The same stream with each line ended by a carriage return and a line feed, as some servers and proxies write them.
        Assert.IsTrue(Feed([.. lines.Select(line => line + "\r")]) is [ReplyText { Text: "Hi" }]);
        // And nothing of it is left in hand: the stream's end follows, and the stream is whole.
        var reader = new TurnReader();
        Assert.IsTrue(reader.Take(Sent([.. lines, "event: done", "data: {}", ""])) is [ReplyText, Done] && reader.End().Whole);
    }

    [TestMethod]
    public void AStreamThatIsntOneEventLineAndOneDataLineIsRefused()
    {
        // Each is an event that can't be read, and says why in the library's own words.
        string[][] refused = [["event: text", "data: {}", "data: {}"], ["event: text", "event: text"], ["data: {\"text\": \"Hi\"}", ""], ["event: text", ""], ["text: Hi"]];
        foreach (var lines in refused)
        {
            Assert.IsTrue(Feed(lines) is [Unreadable { Why.Length: > 20 }], string.Join("|", lines));
        }
        // A stream that stops inside an event is not whole: before its end, and after it.
        var cut = new TurnReader();
        Assert.IsTrue(cut.Take(Sent("event: text")).Count == 0 && !cut.End().Whole);
        var after = new TurnReader();
        Assert.IsTrue(after.Take(Sent("event: done", "data: {}", "", "event: text")) is [Done] && !after.End().Whole);
        var ended = new TurnReader();
        Assert.IsTrue(ended.Take(Sent("event: done", "data: {}", "")) is [Done] && ended.End().Whole);
    }

    [TestMethod]
    public void AnEventTheLibraryHasNoTypeForIsKeptAsItCameAndOneThatLacksItsFieldsIsAnError()
    {
        Assert.IsTrue(Feed("event: something_new", "data: {\"a\": 1}", "") is [Unknown { Name: "something_new", Data: "{\"a\": 1}" }]);
        Assert.IsTrue(Feed("event: thinking", "data: {}", "") is [Unreadable]);
        Assert.IsTrue(Feed("event: approval", "data: {\"actions\": []}", "") is [Unreadable]);  // a card with no id
    }

    [TestMethod]
    public void AnEventThatCantBeReadIsAnErrorForThatEventAndTheNextIsRead()
    {
        // Code review, 2026-12-25: the event in hand was kept when reading it failed, so every line
        // after it failed too and the stream's end was never seen.
        string[][] broken = [["event: thinking", "data: {}", ""], ["event: text", "event: text"], ["event: text", "data: {}", "data: {}"], ["text: Hi"], ["event: text", ""]];
        foreach (var lines in broken)
        {
            var reader = new TurnReader();
            Assert.IsTrue(reader.Take(Sent(lines)) is [Unreadable], string.Join("|", lines));
            var read = reader.Take(Sent("event: text", "data: {\"text\": \"Hi\"}", "", "event: done", "data: {}", ""));
            Assert.IsTrue(read is [ReplyText { Text: "Hi" }, Done], string.Join("|", lines));
            Assert.IsFalse(reader.End().Whole, string.Join("|", lines));  // read to its end, and still not whole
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
        // A stopped turn whose end dropped work says so after `stopped` and before `done` (chat-stopped-said).
        var dropped = Contract.Named("chat-stopped-said").Response.GetProperty("events")[3].GetProperty("data").GetProperty("text").GetString()!;
        Assert.IsTrue(dropped.Length > 20 && Read(Contract.Named("chat-stopped-said")) is [ModelNamed, Thinking, TurnStopped, ReplyText said, Done] && said.Text == dropped);
        // The same from its real cause, on an answer's stream: work had run, so the stop says `partial` (approval-stopped-said).
        Assert.IsTrue(Read(Contract.Named("approval-stopped-said")) is [Thinking, .., TurnStopped { Partial: true }, ReplyText after, Done] && after.Text == dropped);
        Assert.IsTrue(Feed("event: stopped", "data: {\"turn_id\": \"t-1\", \"tools\": 1, \"partial\": true}", "") is [TurnStopped { Partial: true }]);
        Assert.IsTrue(Feed("event: stopped", "data: {}", "") is [TurnStopped { Partial: false }]);
        Assert.IsTrue(Feed("event: error", "data: {}", "") is [Unreadable]);  // a failure with no words is not one
    }

    private static TurnEvent[] Feed(params string[] lines) => [.. new TurnReader().Take(Sent(lines))];
}
