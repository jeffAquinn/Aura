using System.Text.Json;
using System.Text.Json.Nodes;
using Aura.Core;

namespace Aura.Core.Tests;

/// <summary>The card rules a second client must keep (phase W2, T4).</summary>
[TestClass]
public sealed class CardTests
{
    private static readonly Requests App = new("<token>");

    private static Card Raised() => StreamTests.Read(Contract.Named("approval-card")).OfType<CardRaised>().Single().Card;

    private static void Same(JsonElement recorded, Request built, string name)
    {
        Assert.AreEqual(recorded.GetProperty("method").GetString(), built.Method, name);
        Assert.AreEqual(recorded.GetProperty("path").GetString(), built.Path, name);
        var headers = recorded.GetProperty("headers").EnumerateObject().ToDictionary(header => header.Name, header => header.Value.GetString()!);
        CollectionAssert.AreEquivalent(headers.ToArray(), built.Headers.ToArray(), $"{name}: the headers");
        var body = recorded.GetProperty("body");
        Assert.IsTrue(body.ValueKind == JsonValueKind.Null ? built.Body is null
            : built.Body is not null && JsonNode.DeepEquals(JsonNode.Parse(body.GetRawText()), JsonNode.Parse(built.Body)), $"{name}: the body, built as {built.Body}");
    }

    [TestMethod]
    public void ACardBindsItsActionsToItsIdAndDenyIsTheAnswerWhenNoneIsGiven()
    {
        var (card, client) = (Raised(), Contract.Named("approval-card").Client!.Value);
        Assert.IsTrue(card.ApprovalId.Length > 0 && card.Actions is [{ Tool: "create_folder", Description.Length: > 0 }]);
        // What the contract says a client does with a card: Deny when the person gives no answer, and every answer under the card's id.
        Assert.AreEqual("deny", client.GetProperty("default").GetString());
        var none = CardRules.WhenNoneIsGiven(card);
        Assert.IsTrue(none.Approvals is [false] && none.ApprovalId == card.ApprovalId);
        var answers = client.GetProperty("answers");
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse(answers.GetProperty("deny").GetRawText()), JsonNode.Parse(App.Answer(CardRules.Deny(card)).Body!)));
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse(answers.GetProperty("allow").GetRawText()), JsonNode.Parse(App.Answer(CardRules.Allow(card)).Body!)));
        // The same card as the server names it when asked what waits.
        var waiting = Wire.Read<Waiting>(Contract.Filled(Contract.Named("approval-waiting").Body)).Pending!;
        Assert.IsTrue(waiting.ApprovalId == card.ApprovalId && waiting.Actions.Select(action => action.Tool).SequenceEqual(card.Actions.Select(action => action.Tool)));
    }

    /// <summary>The recorded plan card, with its one action changed before the library reads it.</summary>
    private static Card PlanCard(Action<JsonObject> change)
    {
        var data = JsonNode.Parse(Contract.Filled(Contract.Named("plan-card").Response.GetProperty("events")[2].GetProperty("data")))!.AsObject();
        change(data["actions"]![0]!.AsObject());
        return Wire.Read<Card>(data.ToJsonString());
    }

    [TestMethod]
    public void APlansCardWhosePlanCantBeReadCanOnlyBeDenied()
    {
        // As recorded, the plan is read and the card may be allowed like any other.
        var plan = PlanCard(_ => { });
        Assert.IsTrue(CardRules.MayAllow(plan) && CardRules.Allow(plan).Approvals is [true] && plan.Actions[0].PlanAsked() is { Steps.Count: 2 });
        Assert.AreEqual(CardRules.PlanTool, plan.Actions[0].Tool);
        Assert.IsTrue(CardRules.MayAllow(Raised()) && CardRules.MayAllow(StreamTests.Read(Contract.Named("plan-step-card")).OfType<CardRaised>().Single().Card));
        // A plan the app can't show, in each way that can come about: the card is kept, and it offers Deny only.
        Action<JsonObject>[] unseen =
        [
            action => action.Remove("plan"),  // a plan's card with no plan at all
            action => action["plan"] = null,
            action => action["plan"] = new JsonObject(),
            action => action["plan"] = "Write a note on tides",
            action => action["plan"]!["steps"] = 7,
            action => action["plan"]!["steps"] = new JsonArray(),  // a plan of no steps shows nothing either
            action => action["plan"]!.AsObject().Remove("goal"),
            action => action["plan"]!["steps"]![0]!.AsObject().Remove("does"),
            action => action["plan"]!["steps"] = new JsonArray((JsonNode?)null),  // a step that is nothing
            action => action["plan"]!["steps"]!.AsArray().Add(null),
            action => action["plan"]!["goal"] = "  ",  // a plan that doesn't say what it is for
            action => action["plan"]!["steps"]![1]!["does"] = "",  // a step that doesn't say what it does
            action => action["plan"]!["steps"]![0]!["id"] = " ",
            action => action["plan"]!["steps"]![1]!["tool"] = " ",  // a step that doesn't name what it would run
            action => action["plan"]!["steps"]![0]!["tool"] = "",
            action => action["plan"]!["steps"]![0]!.AsObject().Remove("tool"),
            action => action["tool"] = "create_folder",  // another tool's card that carries a plan the app can't read
        ];
        foreach (var (change, at) in unseen.Select((change, at) => (change, at)))
        {
            var card = PlanCard(action =>
            {
                change(action);
                if (at == unseen.Length - 1)
                {
                    action["plan"] = new JsonObject { ["steps"] = 7 };
                }
            });
            Assert.IsTrue(card.ApprovalId.Length > 0 && card.Actions is [{ Description.Length: > 0 }], $"case {at}: the card is still read");
            Assert.IsFalse(CardRules.MayAllow(card), $"case {at}");
            Assert.IsTrue(CardRules.Deny(card).Approvals is [false] && CardRules.WhenNoneIsGiven(card).Approvals is [false], $"case {at}: Deny is built");
            Assert.IsTrue(CardRules.Answer(card, [false]).ApprovalId == card.ApprovalId, $"case {at}");
            Assert.ThrowsExactly<PlanNotShownException>(() => CardRules.Allow(card), $"case {at}");
            Assert.ThrowsExactly<PlanNotShownException>(() => CardRules.Answer(card, [true]), $"case {at}");
        }
        Assert.IsNull(PlanCard(action => action["plan"]!["steps"] = new JsonArray((JsonNode?)null)).Actions[0].PlanAsked());  // nothing a UI could walk
        // How `"plan": null` is read (Aura asked, 2026-12-26): as no plan at all, the same as a card that
        // leaves the field out. Either way no plan is shown, so the card offers Deny only (case 1 above).
        var written = PlanCard(action => action["plan"] = null).Actions[0];
        Assert.IsTrue(written.Plan is null && written.PlanAsked() is null && PlanCard(action => action.Remove("plan")).Actions[0].Plan is null);
        // What is checked is what is sent: a list that changes while it is read can't turn a Deny into an Allow.
        var flips = new Flipping();
        var denied = CardRules.Answer(PlanCard(action => action.Remove("plan")), flips);
        Assert.IsTrue(denied.Approvals is [false] && flips.Reads >= 1);
        // A card of two actions, one of them a plan that can't be shown: the whole card can only be denied,
        // whichever action the Allow is for and whichever comes first (the server raises such a card for a
        // message that holds both calls).
        var folder = Raised().Actions[0];
        var unshown = PlanCard(action => action.Remove("plan")).Actions[0];
        foreach (var both in new[] { new[] { folder, unshown }, [unshown, folder] })
        {
            var mixed = Raised() with { Actions = both };
            Assert.IsFalse(CardRules.MayAllow(mixed));
            Assert.ThrowsExactly<PlanNotShownException>(() => CardRules.Allow(mixed));
            Assert.ThrowsExactly<PlanNotShownException>(() => CardRules.Answer(mixed, [true, false]));
            Assert.ThrowsExactly<PlanNotShownException>(() => CardRules.Answer(mixed, [false, true]));
            Assert.IsTrue(CardRules.Answer(mixed, [false, false]).Approvals is [false, false] && CardRules.Deny(mixed).Approvals.Count == 2);
        }
        Assert.IsTrue(CardRules.MayAllow(Raised() with { Actions = [folder, plan.Actions[0]] }));  // and a plan that is shown doesn't hold the other back
        // An answer can't be changed once made, through a cast either.
        Assert.IsFalse(denied.Approvals is bool[] or List<bool>);
        Assert.ThrowsExactly<NotSupportedException>(() => ((IList<bool>)denied.Approvals)[0] = true);
        // The id and the count are still checked first: a card with no id says so, whatever its plan.
        Assert.ThrowsExactly<NoCardIdException>(() => CardRules.Allow(PlanCard(action => action.Remove("plan")) with { ApprovalId = "" }));
        Assert.ThrowsExactly<ArgumentException>(() => CardRules.Answer(PlanCard(action => action.Remove("plan")), [true, true]));
    }

    [TestMethod]
    public void ACardWithNoActionsOrABlankIdIsNotRead()
    {
        // The server sends neither. One that came anyway would be answered with nothing decided, so it is
        // an error for whoever reads it, and that reader asks what waits.
        var action = "{\"tool\": \"create_folder\", \"args\": {}, \"description\": \"create folder\"}";
        string[] none = ["{\"actions\": [], \"approval_id\": \"a-1\"}", "{\"actions\": [], \"approval_id\": \"a-1\", \"origin\": \"mac\"}",
            "{\"actions\": [null], \"approval_id\": \"a-1\"}", $"{{\"actions\": [{action}, null], \"approval_id\": \"a-1\"}}"];  // an action that is nothing
        string[] blank = [$"{{\"actions\": [{action}], \"approval_id\": \"\"}}", $"{{\"actions\": [{action}], \"approval_id\": \"  \"}}"];
        foreach (var card in none.Concat(blank))
        {
            Assert.ThrowsExactly<JsonException>(() => Wire.Read<Card>(card), card);
            Assert.ThrowsExactly<JsonException>(() => Wire.Read<Waiting>($"{{\"pending\": {card}}}"), card);
            // In a turn's stream: the event can't be read, and the stream's end says to ask.
            var lines = StreamTests.Lines(Contract.Named("approval-card"));
            var (next, end, events) = Ended([.. lines[..7], $"data: {card}", .. lines[8..]]);
            Assert.IsTrue(next == AfterStream.AskWhatWaits && end.Cards.Count == 0 && events.OfType<Unreadable>().Any(), card);
            // In the conversation: the messages are read, no card is shown, and it says to ask.
            var talk = JsonNode.Parse(Contract.Filled(Contract.Named("conversation").Body))!.AsObject();
            talk["pending"] = JsonNode.Parse(card);
            Assert.IsTrue(Wire.Read<Conversation>(talk.ToJsonString()) is { AskWhatWaits: true, Messages.Count: 2 } read && read.WaitingCard() is null, card);
        }
        Assert.AreEqual(1, Wire.Read<Card>($"{{\"actions\": [{action}], \"approval_id\": \"a-1\"}}").Actions.Count);
        // A card that lacks its actions altogether, or its id, is the same kind of error: never another kind,
        // which a reader that asks what waits after an unreadable card would not catch (code review, 2026-12-26).
        string[] lacking = ["{\"approval_id\": \"a-1\"}", "{\"approval_id\": \"a-1\", \"actions\": null}", $"{{\"actions\": [{action}]}}", "{}"];
        foreach (var card in lacking)
        {
            Assert.ThrowsExactly<JsonException>(() => Wire.Read<Card>(card), card);
            var lines = StreamTests.Lines(Contract.Named("approval-card"));
            var (next, _, events) = Ended([.. lines[..7], $"data: {card}", .. lines[8..]]);
            Assert.IsTrue(next == AfterStream.AskWhatWaits && events.OfType<Unreadable>().Any() && events[^1] is Done, card);
            var talk = JsonNode.Parse(Contract.Filled(Contract.Named("conversation").Body))!.AsObject();
            talk["pending"] = JsonNode.Parse(card);
            Assert.IsTrue(Wire.Read<Conversation>(talk.ToJsonString()) is { AskWhatWaits: true, Messages.Count: 2 }, card);
        }
        // And a card with no actions that was never read off the wire takes no answer either.
        var real = Raised();
        Assert.ThrowsExactly<ArgumentException>(() => CardRules.Deny(real with { Actions = [] }));
        Assert.ThrowsExactly<ArgumentException>(() => CardRules.Allow(real with { Actions = [] }));
        Assert.ThrowsExactly<ArgumentException>(() => CardRules.Answer(new Card { ApprovalId = "a-1", Actions = [] }, []));
        Assert.ThrowsExactly<ArgumentException>(() => CardRules.Deny(real with { Actions = [null!] }));
        Assert.ThrowsExactly<ArgumentException>(() => CardRules.Allow(real with { Actions = [real.Actions[0], null!] }));
    }

    /// <summary>A list of one decision that says Deny the first time it is read and Allow ever after.</summary>
    private sealed class Flipping : IReadOnlyList<bool>
    {
        public int Reads { get; private set; }

        public int Count => 1;

        public bool this[int index] => Reads++ > 0;

        public IEnumerator<bool> GetEnumerator()
        {
            yield return Reads++ > 0;
        }

        System.Collections.IEnumerator System.Collections.IEnumerable.GetEnumerator() => GetEnumerator();
    }

    [TestMethod]
    public void TheRequestsTheLibraryBuildsAreTheOnesRecorded()
    {
        var card = Raised();
        Same(Contract.Named("approval-denied").Request, App.Answer(CardRules.Deny(card)), "approval-denied");
        Same(Contract.Named("approval-allowed").Request, App.Answer(CardRules.Allow(card)), "approval-allowed");
        Same(Contract.Named("approval-waiting").Request, App.WhatWaits(), "approval-waiting");
        Same(Contract.Named("status").Request, App.Get("/v1/status"), "status");
        foreach (var name in new[] { "chat-turn", "chat-failed", "chat-stopped", "approval-card", "plan-card" })
        {
            var said = Contract.Named(name).Request;
            Same(said, App.Chat(said.GetProperty("body").GetProperty("text").GetString()!), name);
        }
        // A stop names its turn, by the id the turn's stream began with, or it isn't built.
        var turn = StreamTests.Read(Contract.Named("chat-stopped")).OfType<Thinking>().Single().TurnId;
        Same(Contract.Named("stop-running").Request, App.Stop(turn), "stop-running");
        Assert.IsTrue(turn.Length > 0 && Contract.Named("stop-running").Request.GetProperty("body").GetProperty("turn_id").GetString() == turn);
        Assert.ThrowsExactly<ArgumentException>(() => App.Stop(""));
        Assert.ThrowsExactly<ArgumentException>(() => App.Stop("  "));
        Same(Contract.Named("plan-step-card").Request, App.Answer(CardRules.Allow(Raised())), "plan-step-card");
    }

    [TestMethod]
    public void TheRequestsForTheConversationAndTheSavedChatsAreTheOnesRecorded()
    {
        foreach (var name in new[] { "health", "conversation", "chats-list" })
        {
            Same(Contract.Named(name).Request, App.Get(Contract.Named(name).Path), name);
        }
        Same(Contract.Named("chat-capacity").Request, App.ChatCapacity(), "chat-capacity");
        Same(Contract.Named("conversation-new").Request, App.NewConversation(), "conversation-new");
        // Where a request names a saved chat, the example writes <id>: the library's request is the same with an id there.
        static JsonElement With(string name) => JsonDocument.Parse(Contract.Named(name).Request.GetRawText().Replace("<id>", "c0ffee")).RootElement;
        Assert.IsTrue(Contract.Named("chat-open").Request.GetRawText().Contains("\"<id>\"") && !With("chat-open").GetRawText().Contains("<id>"));
        Same(With("chat-open"), App.OpenChat("c0ffee"), "chat-open");
        Same(Contract.Named("chat-open-unknown").Request, App.OpenChat("nope"), "chat-open-unknown");
        Same(With("chat-archive"), App.ArchiveChat("c0ffee", true), "chat-archive");
        // Restoring is the same request with `archived` false: the server reads the word, not its absence.
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse("{\"id\": \"c0ffee\", \"archived\": false}"), JsonNode.Parse(App.ArchiveChat("c0ffee", false).Body!)));
        Same(With("chat-delete"), App.DeleteChat("c0ffee"), "chat-delete");
        Same(Contract.Named("chat-delete-unknown").Request, App.DeleteChat("nope"), "chat-delete-unknown");
        Same(Contract.Named("chat-messages-unknown").Request, App.ChatMessages("nope"), "chat-messages-unknown");
        Assert.AreEqual("/v1/chats/<id>/messages", Contract.Named("chat-messages").Path);
        Same(With("chat-messages"), App.ChatMessages("c0ffee"), "chat-messages");
        // Only an id the server itself would take is written into a request. The list of chats passes on
        // whatever a file says its id is, and `..` as a part of a path names another route: a client
        // that sent /v1/chats/../messages would be asking /v1/messages (code review, 2026-12-26).
        foreach (var bad in new[] { "", "  ", ".", "..", "../../stop", "a/b?c", "a b", "a%2Fb", "caf\u00e9", new string('a', 65) })
        {
            Assert.ThrowsExactly<ArgumentException>(() => App.OpenChat(bad), bad);
            Assert.ThrowsExactly<ArgumentException>(() => App.DeleteChat(bad), bad);
            Assert.ThrowsExactly<ArgumentException>(() => App.ArchiveChat(bad, true), bad);
            Assert.ThrowsExactly<ArgumentException>(() => App.ChatMessages(bad), bad);
        }
        Assert.AreEqual($"/v1/chats/{new string('a', 64)}/messages", App.ChatMessages(new string('a', 64)).Path);
        Assert.AreEqual("/v1/chats/A-z_09/messages", App.ChatMessages("A-z_09").Path);
    }

    [TestMethod]
    public void AnAnswerIsBuiltOnlyUnderThePressedCardsId()
    {
        var card = Raised();
        Assert.ThrowsExactly<NoCardIdException>(() => CardRules.Deny(card with { ApprovalId = "" }));
        Assert.ThrowsExactly<NoCardIdException>(() => CardRules.Answer(card with { ApprovalId = "" }, [true]));
        Assert.ThrowsExactly<NoCardIdException>(() => CardRules.Allow(card with { ApprovalId = "  " }));
        // Only the rules make an answer, and one that is made can't be changed: not by building one, not by
        // setting it, and not through the list the decisions came in (code review, 2026-12-25).
        Assert.AreEqual(0, typeof(CardAnswer).GetConstructors().Length);
        Assert.IsTrue(typeof(CardAnswer).GetProperties().All(property => property.SetMethod is null));
        var decisions = new List<bool> { false };
        var denied = CardRules.Answer(card, decisions);
        decisions[0] = true;
        Assert.IsTrue(denied.Approvals is [false]);
        Assert.ThrowsExactly<ArgumentException>(() => CardRules.Answer(card, []));  // the contract's approval-wrong-count
        Assert.ThrowsExactly<ArgumentException>(() => CardRules.Answer(card, [true, true]));
        // Another card's answer names that card: nothing is carried over from the one seen before.
        var other = card with { ApprovalId = "a-0000000000000001" };
        Assert.AreEqual("a-0000000000000001", CardRules.Allow(other).ApprovalId);
        Assert.AreEqual(card.ApprovalId, CardRules.Allow(card).ApprovalId);
    }

    [TestMethod]
    public void ARefusalIsReadAsItsSentence()
    {
        var refusals = Contract.Examples.Where(example => !example.Succeeded).ToArray();
        Assert.IsTrue(refusals.Length >= 15);
        foreach (var example in refusals)
        {
            var refusal = Refusal.Read(example.Status, example.Body.GetRawText());
            if (example.Name is "error-invalid-body" or "approval-no-id")
            {
                // A body the route doesn't take has no `error`: it is shown as it came.
                Assert.IsTrue(example.Status == 422 && refusal.Sentence == example.Body.GetRawText() && refusal.Sentence.Contains("\"detail\""), example.Name);
            }
            else
            {
                Assert.AreEqual(example.Body.GetProperty("error").GetString(), refusal.Sentence, example.Name);
                Assert.IsTrue(refusal.Sentence.Length > 0 && !refusal.Sentence.StartsWith('{'), example.Name);
            }
            // One is the server's own failure and not a refusal: a turn that couldn't be started.
            Assert.IsTrue(example.Name == "approval-not-started" ? example.Status == 500 : example.Status is >= 400 and < 500, example.Name);
        }
        Assert.AreEqual("plain words", Refusal.Read(502, "plain words").Sentence);
    }

    [TestMethod]
    public void AfterAnyErrorAnswerTheLibraryAsksWhatWaitsByTheCoreRoute()
    {
        foreach (var name in new[] { "approval-not-started", "approval-stale", "approval-no-id", "approval-wrong-count" })
        {
            var example = Contract.Named(name);
            Assert.IsTrue(example.Method == "POST" && example.Path == "/v1/approvals");
            Assert.AreEqual(AfterAnswer.AskWhatWaits, CardRules.After(example.Status), name);
        }
        Assert.IsTrue(Contract.Named("approval-not-started").Status == 500 && Contract.Named("approval-not-started").Body.GetProperty("error").GetString()!.Contains("nothing was run"));
        Assert.AreEqual(AfterAnswer.ReadTheStream, CardRules.After(Contract.Named("approval-denied").Status));
        Assert.IsTrue(Enumerable.Range(400, 200).All(status => CardRules.After(status) == AfterAnswer.AskWhatWaits));
        Assert.IsTrue(new[] { 0, 100, 199, 300, 304 }.All(status => CardRules.After(status) == AfterAnswer.AskWhatWaits));
        Assert.AreEqual(AfterAnswer.AskWhatWaits, Enum.GetValues<AfterAnswer>().Single(value => (int)value == 0));  // a value nobody set asks, too
        // The route it asks after an answer is the one that says what waits and nothing else. The
        // conversation's route is in the contract's core too and holds the same card beside every message:
        // a store may take the card from it when it loads the conversation, never in place of this one.
        Assert.IsTrue(Contract.CoreRoutes.ContainsKey($"GET {CardRules.WaitingRoute}") && App.WhatWaits().Path == CardRules.WaitingRoute);
        Assert.IsTrue(CardRules.WaitingRoute == "/v1/approvals/pending" && Contract.Named("approval-waiting").Path == CardRules.WaitingRoute);
    }

    [TestMethod]
    public void TheRequestThatGivesEachRoleItsModelIsTheOneRecorded()
    {
        // The recorded answer lists the roles as the request set them, so the request is built from it.
        var listed = Wire.Read<Models>(Contract.Filled(Contract.Named("models-change").Body));
        Same(Contract.Named("models-change").Request, App.ChooseModels(listed.Roles), "models-change");
        Assert.ThrowsExactly<ArgumentException>(() => App.ChooseModels(new Dictionary<string, ModelChoice>()));
    }

    [TestMethod]
    public void TheRequestThatChangesAPermissionIsTheOneRecorded()
    {
        Same(Contract.Named("permissions-change").Request, App.ChangePermission("read_page", "off"), "permissions-change");
        // A reset is its own request: the server refuses one that also names changes.
        var reset = App.ResetPermissions("Files");
        Assert.AreEqual("PUT /v1/permissions", $"{reset.Method} {reset.Path}");
        Assert.AreEqual("""{"reset":"Files"}""", reset.Body);
        Assert.AreEqual("""{"reset":"all"}""", App.ResetPermissions("all").Body);
        foreach (var setting in new[] { "", "Allowed", "always", "on" })
        {
            Assert.ThrowsExactly<ArgumentException>(() => App.ChangePermission("read_page", setting), setting);
        }
        Assert.ThrowsExactly<ArgumentException>(() => App.ChangePermission("", "off"));
        Assert.ThrowsExactly<ArgumentException>(() => App.ResetPermissions(""));
    }

    [TestMethod]
    public void TheRequestsThatCheckAndLeaveAConnectionAndSyncTheCloudModelsAreTheOnesRecorded()
    {
        Same(Contract.Named("connection-check-refused").Request, App.CheckConnection("google"), "connection-check-refused");
        Same(Contract.Named("connection-disconnect").Request, App.Disconnect("google"), "connection-disconnect");
        Same(Contract.Named("models-sync-refused").Request, App.SyncCloudModels(), "models-sync-refused");
        foreach (var id in new[] { "", "..", "google/check", "a b" })
        {
            Assert.ThrowsExactly<ArgumentException>(() => App.CheckConnection(id), id);
            Assert.ThrowsExactly<ArgumentException>(() => App.Disconnect(id), id);
        }
    }

    [TestMethod]
    public void TheRequestsOfACreateSessionAreTheOnesRecorded()
    {
        var snapshot = new string('a', 64);
        // The example writes the snapshot as <id>: the library's request is the same with a snapshot there.
        static JsonElement With(string name, string id) => JsonDocument.Parse(Contract.Named(name).Request.GetRawText().Replace("<id>", id)).RootElement;
        Same(Contract.Named("hol-list").Request, App.Get("/v1/hol"), "hol-list");
        Same(With("hol-start", snapshot), App.StartHol("neo_session_protocol", snapshot, "claude"), "hol-start");
        Same(Contract.Named("hol-start-stale").Request, App.StartHol("neo_session_protocol", new string('0', 64), "claude"), "hol-start-stale");
        Same(Contract.Named("hol-terminal").Request, App.HolTerminal("terminal-1", 1), "hol-terminal");
        Same(Contract.Named("hol-terminal-unknown").Request, App.HolTerminal("other", 0), "hol-terminal-unknown");
        Same(Contract.Named("hol-command").Request, App.HolCommand("terminal-1", "ls"), "hol-command");
        Same(Contract.Named("hol-message").Request, App.HolMessage("terminal-1", "Read notes.md and tell me what it says."), "hol-message");
        Same(Contract.Named("hol-stop").Request, App.StopHol("terminal-1"), "hol-stop");
        Same(Contract.Named("hol-message-stopped").Request, App.HolMessage("terminal-1", "Are you there?"), "hol-message-stopped");
        // Nothing but a name goes into a path, only the list's snapshot and one of the two Developers start a session, and the lengths are the server's.
        foreach (var id in new[] { "", "..", "a/b", "a b", "a?after=1" })
        {
            Assert.ThrowsExactly<ArgumentException>(() => App.HolTerminal(id, 0), id);
            Assert.ThrowsExactly<ArgumentException>(() => App.HolCommand(id, "ls"), id);
            Assert.ThrowsExactly<ArgumentException>(() => App.HolMessage(id, "hi"), id);
            Assert.ThrowsExactly<ArgumentException>(() => App.StopHol(id), id);
            Assert.ThrowsExactly<ArgumentException>(() => App.StartHol(id, snapshot, "claude"), id);
        }
        Assert.ThrowsExactly<ArgumentException>(() => App.StartHol("neo_session_protocol", "short", "claude"));
        Assert.ThrowsExactly<ArgumentException>(() => App.StartHol("neo_session_protocol", new string('g', 64), "claude"));
        Assert.ThrowsExactly<ArgumentException>(() => App.StartHol("neo_session_protocol", snapshot, "other"));
        Assert.ThrowsExactly<ArgumentOutOfRangeException>(() => App.HolTerminal("terminal-1", -1));
        Assert.ThrowsExactly<ArgumentException>(() => App.HolCommand("terminal-1", ""));
        Assert.ThrowsExactly<ArgumentException>(() => App.HolCommand("terminal-1", new string('x', 12_001)));
        Assert.ThrowsExactly<ArgumentException>(() => App.HolMessage("terminal-1", new string('x', 8_001)));
    }

    [TestMethod]
    public void TheRequestsForTheDevelopersTheCodingEngineThePersonaAndUnloadingAreTheOnesRecorded()
    {
        Same(Contract.Named("developers-list").Request, App.Get("/v1/developer"), "developers-list");
        Same(Contract.Named("developer-model").Request, App.ChooseDeveloperModel("claude", "claude-fable-5-2", "low", "chat"), "developer-model");
        Same(Contract.Named("developer-check-not-signed-in").Request, App.CheckDeveloper("claude"), "developer-check-not-signed-in");
        Same(Contract.Named("coding-engine-change").Request, App.ChooseCodingEngine("codex"), "coding-engine-change");
        Same(Contract.Named("persona").Request, App.Get("/v1/persona"), "persona");
        Same(Contract.Named("persona-reset").Request, App.ResetPersona(), "persona-reset");
        Same(Contract.Named("models-unload").Request, App.UnloadModels(), "models-unload");
        // Only the two Developers are ever written into a path, and only the two scopes into a body.
        foreach (var engine in new[] { "", "other", "..", "claude/model" })
        {
            Assert.ThrowsExactly<ArgumentException>(() => App.CheckDeveloper(engine), engine);
            Assert.ThrowsExactly<ArgumentException>(() => App.ChooseCodingEngine(engine), engine);
            Assert.ThrowsExactly<ArgumentException>(() => App.ChooseDeveloperModel(engine, "m", "low", "chat"), engine);
        }
        Assert.ThrowsExactly<ArgumentException>(() => App.ChooseDeveloperModel("claude", "m", "low", "build"));
        Assert.ThrowsExactly<ArgumentException>(() => App.ChooseDeveloperModel("claude", "", "low", "chat"));
    }

    [TestMethod]
    public void TheRequestsForTheSitesTheMessagesAndTheChangesAreTheOnesRecorded()
    {
        static JsonElement With(string name) => JsonDocument.Parse(Contract.Named(name).Request.GetRawText().Replace("<id>", "c-0ffee")).RootElement;
        foreach (var name in new[] { "sites-none", "sites-one", "changes-list" })
        {
            Same(Contract.Named(name).Request, App.Get(Contract.Named(name).Path), name);
        }
        Same(Contract.Named("messages-none").Request, App.Messages(), "messages-none");
        Same(Contract.Named("messages-one").Request, App.Messages(), "messages-one");
        Assert.AreEqual("/v1/messages?after=7&wait=25", App.Messages(after: 7, waitSeconds: 600).Path);  // the server waits 25 seconds at most
        Assert.AreEqual("/v1/messages?after=0&wait=10", App.Messages(after: -3, waitSeconds: 10).Path);
        Same(Contract.Named("site-removed").Request, App.RemoveSite("example.com"), "site-removed");
        Same(Contract.Named("site-request-gone").Request, App.AnswerSiteRequest("nope", true), "site-request-gone");
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse("{\"allow\": false}"), JsonNode.Parse(App.AnswerSiteRequest("r-1", false).Body!)));
        // A search a session asks to make: its own route, answered under the request's own id.
        foreach (var name in new[] { "searches-none", "search-waiting" })
        {
            Same(Contract.Named(name).Request, App.Get(Contract.Named(name).Path), name);
        }
        Same(With("search-denied"), App.AnswerSearchRequest("c-0ffee", false), "search-denied");
        Same(With("search-allowed"), App.AnswerSearchRequest("c-0ffee", true), "search-allowed");
        Same(Contract.Named("search-request-gone").Request, App.AnswerSearchRequest("nope", true), "search-request-gone");
        Assert.IsFalse(App.AnswerSearchRequest("r-1", true).Path.Contains("/sites/"), "a search is never answered on the site route");
        var waits = Wire.Read<WaitingSearches>(Contract.Filled(Contract.Named("search-waiting").Body)).Pending;
        Assert.IsTrue(waits is [{ Id.Length: > 0, Who: "Trinity", Query: "Qt 6 deployment guide", Destinations.Length: > 0, Note.Length: > 20 }]);
        Assert.AreEqual("deny", Contract.Named("search-waiting").Client!.Value.GetProperty("default").GetString());
        Assert.AreEqual(0, Wire.Read<WaitingSearches>(Contract.Filled(Contract.Named("searches-none").Body)).Pending.Count);
        Same(Contract.Named("connection-chat-refused").Request, App.SwitchChat("google", true, "aura-chat"), "connection-chat-refused");
        Same(Contract.Named("connection-chat-not-ready").Request, App.SwitchChat("slack", true, "aura-chat"), "connection-chat-not-ready");
        // The channel is always sent, off as well as on: given none, the server would put its usual one in the person's place.
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse("{\"enabled\": false, \"channel\": \"ops_aura-2\"}"), JsonNode.Parse(App.SwitchChat("slack", false, "ops_aura-2").Body!)));
        foreach (var bad in new[] { "", " ", "#aura-chat", "Aura-Chat", "aura chat", "caf\u00e9", new string('a', 81) })
        {
            Assert.ThrowsExactly<ArgumentException>(() => App.SwitchChat("slack", true, bad), bad);
        }
        Same(With("change-one"), App.Change("c-0ffee"), "change-one");
        Same(Contract.Named("change-unknown").Request, App.Change("nope"), "change-unknown");
        Same(With("change-flag"), App.FlagChange("c-0ffee", "Not what I asked for."), "change-flag");
        Same(With("change-undo"), App.UndoChange("c-0ffee"), "change-undo");
        Same(With("change-undo-newer"), App.UndoChange("c-0ffee"), "change-undo-newer");
        var edit = Contract.Named("change-edit").Request.GetProperty("body");
        var seen = edit.GetProperty("expected_sha256").GetString()!;
        Same(With("change-edit"), App.EditChange("c-0ffee", edit.GetProperty("content").GetString()!, seen), "change-edit");
        Same(With("change-edit-stale"), App.EditChange("c-0ffee", "x\n", seen), "change-edit-stale");
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse("{\"content\": \"new\", \"expected_sha256\": null}"), JsonNode.Parse(App.EditChange("c-0ffee", "new", null).Body!)));
        // The undo over a later change, confirmed: it carries the state the refusal gave. That is a
        // fingerprint, or the server's word for a file that is gone, and nothing else.
        var now = Wire.Read<ChangeConflict>(Contract.Named("change-undo-newer").Body.GetRawText()).CurrentSha256!;
        Assert.IsTrue(JsonNode.DeepEquals(new JsonObject { ["confirm_sha256"] = now }, JsonNode.Parse(App.UndoChange("c-0ffee", now).Body!)));
        Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse("{\"confirm_sha256\": \"absent\"}"), JsonNode.Parse(App.UndoChange("c-0ffee", ChangeConflict.Absent).Body!)));
        foreach (var bad in new[] { "", "abc", "Absent", "absent ", now + "0", now[..63] + "g", "../" + now[3..] })
        {
            Assert.ThrowsExactly<ArgumentException>(() => App.UndoChange("c-0ffee", bad), bad);
            Assert.ThrowsExactly<ArgumentException>(() => App.EditChange("c-0ffee", "x", bad), bad);
        }
        Assert.ThrowsExactly<ArgumentException>(() => App.EditChange("c-0ffee", "x", ChangeConflict.Absent));  // an edit of a file that is gone names no state
        // Only an id the server would take goes into a path, and only a host's own name.
        foreach (var bad in new[] { "", " ", ".", "..", "../stop", "a/b", "a?b", new string('a', 65) })
        {
            Assert.ThrowsExactly<ArgumentException>(() => App.Change(bad), bad);
            Assert.ThrowsExactly<ArgumentException>(() => App.FlagChange(bad, "x"), bad);
            Assert.ThrowsExactly<ArgumentException>(() => App.UndoChange(bad), bad);
            Assert.ThrowsExactly<ArgumentException>(() => App.EditChange(bad, "x", null), bad);
            Assert.ThrowsExactly<ArgumentException>(() => App.AnswerSiteRequest(bad, false), bad);
            Assert.ThrowsExactly<ArgumentException>(() => App.AnswerSearchRequest(bad, false), bad);
            Assert.ThrowsExactly<ArgumentException>(() => App.SwitchChat(bad, true, "aura-chat"), bad);
        }
        foreach (var bad in new[] { "", " ", ".", "..", "example..com", ".example.com", "example.com.", "example.com/x", "a b.com", "../stop", "example.com?x", new string('a', 64) + ".com" })
        {
            Assert.ThrowsExactly<ArgumentException>(() => App.RemoveSite(bad), bad);
        }
        Assert.AreEqual("/v1/web/sites/docs.example-site.org", App.RemoveSite("docs.example-site.org").Path);
        Assert.AreEqual("/v1/web/sites/localhost", App.RemoveSite("localhost").Path);
        Assert.AreEqual("/v1/web/sites/my_docs.example.com", App.RemoveSite("my_docs.example.com").Path);  // the server approves such a host
    }

    /// <summary>What the rules say once these lines have been read and the connection has closed.</summary>
    private static (AfterStream Next, StreamEnd End, TurnEvent[] Events) Ended(IEnumerable<string> lines)
    {
        var reader = new TurnReader();
        TurnEvent[] events = [.. reader.Take(StreamTests.Sent([.. lines]))];
        return (CardRules.AfterTheStream(reader.End()), reader.End(), events);
    }

    [TestMethod]
    public void AWholeStreamIsTakenAtItsWord()
    {
        var after = new Dictionary<string, AfterStream>
        {
            ["approval-card"] = AfterStream.ShowTheCard, ["plan-card"] = AfterStream.ShowTheCard, ["plan-step-card"] = AfterStream.ShowTheCard,
            ["chat-turn"] = AfterStream.NothingWaits, ["chat-line-ends"] = AfterStream.NothingWaits,
            ["approval-denied"] = AfterStream.NothingWaits, ["approval-allowed"] = AfterStream.NothingWaits,
            // A turn the server says failed or was stopped: neither says whether a card still waits.
            ["chat-failed"] = AfterStream.AskWhatWaits, ["chat-stopped"] = AfterStream.AskWhatWaits,
            ["chat-stopped-said"] = AfterStream.AskWhatWaits, ["approval-stopped-said"] = AfterStream.AskWhatWaits,
        };
        CollectionAssert.AreEquivalent(StreamTests.Streams, after.Keys.ToArray());
        foreach (var (name, next) in after)
        {
            var (said, end, events) = Ended(StreamTests.Lines(Contract.Named(name)));
            Assert.AreEqual(next, said, name);
            Assert.IsTrue(end.Whole && !events.OfType<Unreadable>().Any(), name);
            Assert.IsTrue(end.Failed == (name == "chat-failed") && end.Stopped == (name is "chat-stopped" or "chat-stopped-said" or "approval-stopped-said"), name);
            // The card to show is the one the stream raised, under its own id.
            var raised = StreamTests.Read(Contract.Named(name)).OfType<CardRaised>().Select(card => card.Card.ApprovalId).ToArray();
            CollectionAssert.AreEqual(raised, end.Cards.Select(card => card.ApprovalId).ToArray(), name);
            Assert.AreEqual(next == AfterStream.ShowTheCard ? 1 : 0, end.Cards.Count, name);
        }
        // A Stop can land after the server has a card and before it has sent it (the security review of
        // 2026-12-25): the stream is whole, shows no card, and one waits. And a stop after a card was
        // shown asks too: the answer is the card, from the server and not from what was read.
        var stopped = StreamTests.Lines(Contract.Named("chat-stopped"));
        string[] advice = ["event: advice", "data: {\"id\": \"abc\", \"problem\": \"The plan is long for this model.\"}", ""];
        var unseen = Ended([.. stopped[..6], .. advice, .. stopped[6..]]);
        Assert.IsTrue(unseen.Next == AfterStream.AskWhatWaits && unseen.End is { Whole: true, Stopped: true, Cards.Count: 0 });
        var seen = Ended([.. StreamTests.Lines(Contract.Named("approval-card"))[..9], .. stopped[6..]]);
        Assert.IsTrue(seen.Next == AfterStream.AskWhatWaits && seen.End is { Whole: true, Stopped: true, Cards.Count: 1 });
        // The keep-alive comment changes nothing, wherever it comes: before, between, and after the end.
        string[] working = [": working", ""];
        var turn = StreamTests.Lines(Contract.Named("approval-card"));
        Assert.AreEqual(AfterStream.ShowTheCard, Ended([.. working, .. turn[..3], .. working, .. turn[3..], .. working]).Next);
    }

    [TestMethod]
    public void AStreamThatStopsShortLeadsToAskingWhatWaits()
    {
        // A dropped connection, at every line of every recorded stream: whatever was read so far, the
        // stream didn't reach its end, so nothing it showed says what waits now.
        foreach (var example in StreamTests.Streams.Select(Contract.Named))
        {
            var lines = StreamTests.Lines(example);
            for (var read = 0; read < lines.Length; read++)
            {
                var (next, end, _) = Ended(lines[..read]);
                Assert.IsTrue(next == AfterStream.AskWhatWaits && !end.Whole, $"{example.Name}, cut after {read} of {lines.Length} lines");
            }
        }
        // No stream at all, and an end nobody made: both ask.
        Assert.AreEqual(AfterStream.AskWhatWaits, CardRules.AfterTheStream(new TurnReader().End()));
        Assert.AreEqual(AfterStream.AskWhatWaits, CardRules.AfterTheStream(null));
        Assert.AreEqual(AfterStream.AskWhatWaits, Enum.GetValues<AfterStream>().Single(value => (int)value == 0));  // a value nobody set asks, too
        // Only the reader makes an end, from the lines it was fed.
        Assert.AreEqual(0, typeof(StreamEnd).GetConstructors().Length);
        Assert.IsTrue(typeof(StreamEnd).GetProperties().All(property => property.SetMethod is null));
    }

    [TestMethod]
    public void AStreamWithAnEventThatCantBeReadLeadsToAskingWhatWaits()
    {
        var card = StreamTests.Lines(Contract.Named("approval-card"));
        Assert.IsTrue(card[6] == "event: approval" && card[7].Contains("\"approval_id\""));
        // The card's own event, unreadable in each way it can be. The rest of the stream is read, `done`
        // included, and the card is still lost to the person unless the app asks.
        string[][] broken =
        [
            [.. card[..7], "data: {\"actions\": []}", .. card[8..]],  // a card with no id
            [.. card[..7], "data: {\"actions\": [{\"tool\": \"create_folder\"}], \"approval_id\": \"a-1\"}", .. card[8..]],  // an action that lacks its words
            [.. card[..7], "data: {not json", .. card[8..]],
            [.. card[..7], .. card[8..]],  // no data line
            [.. card[..7], card[7], card[7], .. card[8..]],  // two data lines
            [.. card[..6], "approval: " + card[7], .. card[8..]],  // a line that is none of the stream's
        ];
        foreach (var lines in broken)
        {
            var (next, end, events) = Ended(lines);
            Assert.AreEqual(AfterStream.AskWhatWaits, next, string.Join("|", lines));
            Assert.IsTrue(!end.Whole && end.Cards.Count == 0 && events.OfType<Unreadable>().Any(unreadable => unreadable.Why.Length > 0), string.Join("|", lines));
            Assert.IsInstanceOfType<Done>(events[^1], "the reading goes on to the stream's end");
        }
        // Why is one of the library's own sentences, and never text from the stream.
        var odd = Ended([.. card[..7], "data: {\"actions\": nulAWORDFROMTHESTREAM}", .. card[8..]]);
        Assert.IsTrue(odd.Next == AfterStream.AskWhatWaits && odd.Events.OfType<Unreadable>().Single().Why is { Length: > 0 } why && !why.Contains("AWORD"));
        // Bytes that are no text at all, in the card's own line. The reading goes on after them, and it
        // still ends at asking.
        var reader = new TurnReader();
        byte[] spoiled = [.. StreamTests.Sent(card[..7]), .. "data: {\"actions\": [], \"approval_id\": \"a-"u8, 0xFF, .. "\"}\n"u8, .. StreamTests.Sent(card[8..])];
        var got = reader.Take(spoiled);
        Assert.IsTrue(got.OfType<Unreadable>().Any() && got[^1] is Done);
        Assert.IsTrue(CardRules.AfterTheStream(reader.End()) == AfterStream.AskWhatWaits && !reader.End().Whole);
        // Any event that can't be read, not only one named a card: it may have been one.
        var reply = StreamTests.Lines(Contract.Named("chat-turn"));
        Assert.AreEqual(AfterStream.NothingWaits, Ended(reply).Next);
        Assert.AreEqual(AfterStream.AskWhatWaits, Ended([.. reply[..6], "event: text", "data: {}", "", .. reply[6..]]).Next);
        Assert.AreEqual(AfterStream.AskWhatWaits, Ended([.. reply[..6], "something else", .. reply[6..]]).Next);
        // An event the library has no type for is passed over, as before: it is read, and it is no card.
        Assert.AreEqual(AfterStream.NothingWaits, Ended([.. reply[..6], "event: something_new", "data: {\"a\": 1}", "", .. reply[6..]]).Next);
        // Nothing follows the stream's end, and a turn stops at its first card.
        Assert.AreEqual(AfterStream.AskWhatWaits, Ended([.. reply, "event: text", "data: {\"text\": \"more\"}", ""]).Next);
        Assert.AreEqual(AfterStream.AskWhatWaits, Ended([.. reply, "event: done", "data: {}", ""]).Next);
        Assert.AreEqual(AfterStream.AskWhatWaits, Ended([.. reply, "event: text"]).Next);
        var twice = Ended([.. card[..9], .. card[6..]]);
        Assert.IsTrue(twice.Next == AfterStream.AskWhatWaits && twice.End is { Whole: true, Cards.Count: 2 });
    }
}
