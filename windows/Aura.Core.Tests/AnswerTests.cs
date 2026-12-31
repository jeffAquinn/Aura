using System.Text.Json;
using System.Text.Json.Nodes;
using Aura.Core;

namespace Aura.Core.Tests;

/// <summary>Every answer the app reads is read by the app's own type (phase W2, T2).</summary>
[TestClass]
public sealed class AnswerTests
{
    /// <summary>Which of the library's types reads each answer. An example with a 2xx JSON answer is
    /// here, or in <see cref="NotRead"/> with the reason.</summary>
    private static readonly Dictionary<string, Func<string, object>> Readers = new()
    {
        ["status"] = Wire.Read<Status>,
        ["approval-waiting"] = Wire.Read<Waiting>,
        ["approval-none-waiting"] = Wire.Read<Waiting>,
        ["stop-nothing-running"] = Wire.Read<StopAnswer>,
        ["stop-running"] = Wire.Read<StopAnswer>,
        ["health"] = Wire.Read<Health>,
        ["chat-capacity"] = Wire.Read<ChatCapacity>,
        ["conversation"] = Wire.Read<Conversation>,
        ["chat-open"] = Wire.Read<Conversation>,
        ["chat-delete"] = Wire.Read<Conversation>,
        ["chats-list"] = Wire.Read<SavedChats>,
        ["chat-archive"] = Wire.Read<SavedChats>,
        ["chat-messages"] = Wire.Read<ChatMessages>,
        ["sites-none"] = Wire.Read<ApprovedSites>,
        ["sites-one"] = Wire.Read<ApprovedSites>,
        ["searches-none"] = Wire.Read<WaitingSearches>,
        ["search-waiting"] = Wire.Read<WaitingSearches>,
        ["messages-none"] = Wire.Read<RemoteMessages>,
        ["messages-one"] = Wire.Read<RemoteMessages>,
        ["changes-list"] = Wire.Read<ChangeList>,
        ["change-one"] = Wire.Read<ChangeDetail>,
        ["change-undo"] = Wire.Read<ChangeDone>,
        ["change-edit"] = Wire.Read<ChangeDone>,
        ["permissions-list"] = Wire.Read<Permissions>,
        ["permissions-change"] = Wire.Read<Permissions>,
        ["connections-list"] = Wire.Read<List<Connection>>,
        ["connection-one"] = Wire.Read<Connection>,
        ["connection-disconnect"] = Wire.Read<Connection>,
        ["custom-servers-none"] = Wire.Read<CustomServers>,
        ["custom-servers-one"] = Wire.Read<CustomServers>,
        ["custom-servers-review"] = Wire.Read<CustomServers>,
        ["custom-server-add"] = Wire.Read<ServerReview>,
        ["custom-server-approved"] = Wire.Read<ServerReview>,
        ["models-list"] = Wire.Read<Models>,
        ["models-change"] = Wire.Read<Models>,
        ["coding-engine-change"] = Wire.Read<Models>,
        ["models-unload"] = Wire.Read<UnloadedModels>,
        ["developers-list"] = Wire.Read<Developers>,
        ["developer-model"] = Wire.Read<DeveloperEngine>,
        ["developer-check-not-signed-in"] = Wire.Read<DeveloperEngine>,
        ["persona"] = Wire.Read<Persona>,
        ["persona-reset"] = Wire.Read<Persona>,
        ["hol-list"] = Wire.Read<HolOverview>,
        ["hol-start"] = Wire.Read<HolRun>,
        ["hol-terminal"] = Wire.Read<HolTerminal>,
        ["hol-command"] = Wire.Read<HolTerminal>,
        ["hol-message"] = Wire.Read<HolSaid>,
        ["hol-stop"] = Wire.Read<HolTerminal>,
    };

    private static readonly Dictionary<string, string> NotRead = new()
    {
        ["custom-server-removed"] = "the app reads nothing from this answer: a 2xx is all it needs",
        ["conversation-new"] = "the answer has no body: the status is all there is",
        ["site-removed"] = "the app reads nothing from this answer: a 2xx is all it needs",
        ["search-allowed"] = "the app reads nothing from this answer: a 2xx is all it needs",
        ["search-denied"] = "the app reads nothing from this answer: a 2xx is all it needs",
        ["change-flag"] = "the app reads nothing from this answer: a 2xx is all it needs",
    };

    /// <summary>The fields of an answer that the library's type has no property for, by path. The Mac
    /// app ignores the same ones. A field the server adds fails here until it is read or written down.</summary>
    private static readonly Dictionary<string, string[]> Ignored = new()
    {
        ["status"] = ["active_turn", "interrupted_at_start", "last_failure", "recoverable", "recovery_note"],
        ["custom-server-add"] = ["created", "error", "kind", "origin", "progress"],
        ["custom-server-approved"] = ["created", "error", "kind", "origin", "progress"],
        ["custom-servers-review"] = ["reviews[].created", "reviews[].error", "reviews[].kind", "reviews[].origin", "reviews[].progress"],
        ["custom-servers-one"] = ["servers[].approved_at"],
        ["developers-list"] = ["budget_usd", "builds", "recovery", "repair_rounds", "timeout_minutes"],  // the Workshop's, which Windows doesn't have yet
        ["stop-nothing-running"] = ["turn"],
        ["stop-running"] = ["turn"],
        ["health"] = ["active_turn", "interrupted_at_start", "last_failure", "recoverable", "recovery_note"],
        ["conversation"] = ["conversation"],
        ["chat-open"] = ["conversation"],
        ["chat-delete"] = ["conversation"],
        ["changes-list"] = ["changes[].event", "changes[].prev"],
        ["change-one"] = ["change.event", "change.prev"],
    };

    [TestMethod]
    public void EveryAnswerTheAppReadsIsReadByTheLibrarysOwnType()
    {
        var answers = Contract.Examples.Where(example => example.Succeeded && !example.Streams).ToArray();
        Assert.IsTrue(answers.Length >= 17);
        foreach (var example in answers)
        {
            if (NotRead.ContainsKey(example.Name))
            {
                continue;
            }
            Assert.IsTrue(Readers.TryGetValue(example.Name, out var read), $"{example.Name}: no type reads it, and no reason says why not");
            var body = Contract.Filled(example.Body);
            var value = read!(body);
            using var json = JsonDocument.Parse(body);
            var unread = Contract.Unread(json.RootElement, value).ToArray();
            var ignored = Ignored.GetValueOrDefault(example.Name, []).Order(StringComparer.Ordinal).ToArray();
            CollectionAssert.AreEqual(ignored, unread, $"{example.Name}: unread [{string.Join(", ", unread)}], written down [{string.Join(", ", ignored)}]");
        }
        // And each list names only answers there are.
        var names = answers.Select(example => example.Name).ToHashSet();
        foreach (var name in Readers.Keys.Concat(NotRead.Keys).Concat(Ignored.Keys))
        {
            Assert.IsTrue(names.Contains(name), $"'{name}' is no 2xx JSON answer in contract/v1/");
        }
    }

    [TestMethod]
    public void AnAnswerThatLacksWhatItsTypeNeedsIsAnErrorNotAHalfFilledValue()
    {
        Assert.ThrowsExactly<JsonException>(() => Wire.Read<StopAnswer>("{}"));
        var connection = JsonNode.Parse(Contract.Filled(Contract.Named("connection-one").Body))!.AsObject();
        Assert.AreEqual("google", Wire.Read<Connection>(connection.ToJsonString()).Id);
        connection.Remove("label");  // its own label, and nothing else
        Assert.ThrowsExactly<JsonException>(() => Wire.Read<Connection>(connection.ToJsonString()));
        Assert.ThrowsExactly<JsonException>(() => Wire.Read<Waiting>("{\"pending\":{\"actions\":[]}}"));  // a card with no id
        Assert.IsNull(Wire.Read<Waiting>("{\"pending\":null}").Pending);
    }

    [TestMethod]
    public void WhatTheServerMaySendAsNullIsReadAsNull()
    {
        // The examples hold one value of each field. These are the ones the server also sends as null,
        // and the Mac app's types take as absent (code review, 2026-12-25: a status with no local model
        // loaded couldn't be read).
        var status = JsonNode.Parse(Contract.Filled(Contract.Named("status").Body))!.AsObject();
        Assert.IsTrue(Wire.Read<Status>(status.ToJsonString()).ModelLoaded is true);
        status["model_loaded"] = null;  // a cloud model, or a local server that isn't up
        Assert.IsNull(Wire.Read<Status>(status.ToJsonString()).ModelLoaded);
        var review = JsonNode.Parse(Contract.Filled(Contract.Named("custom-server-add").Body))!.AsObject();
        review["phase"] = null;
        Assert.IsNull(Wire.Read<ServerReview>(review.ToJsonString()).Phase);
        review.Remove("phase");
        Assert.IsNull(Wire.Read<ServerReview>(review.ToJsonString()).Phase);
        // The card that waits, in the conversation as the server keeps it: the same card GET /v1/approvals/pending gives.
        var talk = JsonNode.Parse(Contract.Filled(Contract.Named("conversation").Body))!.AsObject();
        var none = Wire.Read<Conversation>(talk.ToJsonString());
        Assert.IsTrue(none is { Pending: null, AskWhatWaits: false, RecoveryNote: null, Messages: [{ Role: "user" }, { Role: "aura", Origin: null }] } && none.WaitingCard() is null);
        var waits = JsonNode.Parse(Contract.Filled(Contract.Named("approval-waiting").Body))!["pending"]!;
        talk["pending"] = waits.DeepClone();
        talk["recovery_note"] = "Aura was working on your last message when it restarted.";
        var card = Wire.Read<Conversation>(talk.ToJsonString());
        Assert.IsTrue(card is { AskWhatWaits: false, RecoveryNote.Length: > 0 } && card.WaitingCard() is { ApprovalId.Length: > 0, Origin: "mac", Actions: [{ Tool: "create_folder" }] });
        using (var kept = JsonDocument.Parse(waits.ToJsonString()))
        {
            Assert.AreEqual(0, Contract.Unread(kept.RootElement, card.WaitingCard()).Count);  // every field of the card is read
        }
        // For a moment the server can name a card before it has given it its id. The messages are read
        // all the same, no card is shown, and the answer says to ask what waits (code review, 2026-12-26).
        foreach (var odd in new JsonNode?[] { null, "", 7 })
        {
            talk["pending"]!["approval_id"] = odd?.DeepClone();
            var early = Wire.Read<Conversation>(talk.ToJsonString());
            Assert.IsTrue(early is { AskWhatWaits: true, Messages.Count: 2 } && early.WaitingCard() is null, $"approval_id: {odd?.ToJsonString() ?? "null"}");
        }
        talk["pending"] = "soon";
        Assert.IsTrue(Wire.Read<Conversation>(talk.ToJsonString()) is { AskWhatWaits: true, Messages.Count: 2 });
        // A chat on hold is listed with its title and file withheld, and says so.
        var chats = JsonNode.Parse(Contract.Filled(Contract.Named("chats-list").Body))!.AsObject();
        Assert.IsTrue(Wire.Read<SavedChats>(chats.ToJsonString()) is { Current.Length: > 0, Chats: [{ Held: false, Archived: false, File.Length: > 0 }] });
        var held = chats["chats"]![0]!.AsObject();
        (held["held"], held["file"]) = (true, "");
        Assert.IsTrue(Wire.Read<SavedChats>(chats.ToJsonString()).Chats is [{ Held: true, File: "" }]);
        Assert.IsTrue(Wire.Read<SavedChats>(Contract.Filled(Contract.Named("chat-archive").Body)).Chats is [{ Archived: true }]);
        // A cloud model: Aura keeps no window and no limit of its own.
        var room = JsonNode.Parse(Contract.Filled(Contract.Named("chat-capacity").Body))!.AsObject();
        Assert.IsTrue(Wire.Read<ChatCapacity>(room.ToJsonString()) is { ContextTokens: > 0, MaxCharacters: > 0, TransportMaxCharacters: > 0 });
        (room["context_tokens"], room["max_characters"]) = (null, null);
        Assert.IsTrue(Wire.Read<ChatCapacity>(room.ToJsonString()) is { ContextTokens: null, MaxCharacters: null });
        // The sites, the messages and the changes, as recorded.
        Assert.IsTrue(Wire.Read<ApprovedSites>(Contract.Filled(Contract.Named("sites-one").Body)) is { Hosts: ["example.com"], Pending.Count: 0 });
        Assert.IsTrue(Wire.Read<RemoteMessages>(Contract.Filled(Contract.Named("messages-one").Body)) is
            { Latest: 1, Messages: [{ Id: 1, Source: "Slack", Author: "Sam", Kind: "channel", At: > 0 }] });
        var listed = Wire.Read<ChangeList>(Contract.Filled(Contract.Named("changes-list").Body)).Changes;
        Assert.IsTrue(listed is [{ Kind: "changed", Actor: "aura", Path: "notes/a.md", BeforeSha256.Length: 64, AfterSha256.Length: 64, LinesBefore: 1, Flag: null, FollowedBy: null },
            { Kind: "created", BeforeSha256: null, LinesBefore: null, LinesAfter: 1 }] && listed[0].BeforeSha256 == listed[1].AfterSha256);
        var shown = Wire.Read<ChangeDetail>(Contract.Filled(Contract.Named("change-one").Body));
        Assert.IsTrue(shown is { Earlier: "one\n", EarlierExpired: false, Current.Length: > 0 } && shown.CurrentSha256 == shown.Change.AfterSha256);
        // An undo or an edit over a file that has changed since: the refusal carries what the file holds now.
        foreach (var name in new[] { "change-undo-newer", "change-edit-stale" })
        {
            var example = Contract.Named(name);
            var conflict = Wire.Read<ChangeConflict>(example.Body.GetRawText());
            Assert.IsTrue(example.Status == 409 && conflict is { Error.Length: > 0, Current.Length: > 0, CurrentSha256.Length: 64 }, name);
            // The file may be no text, or gone: the server then sends null for its content, and for a
            // fingerprint the word "absent" (an undo) or null (an edit). The refusal is read all the same.
            var gone = JsonNode.Parse(example.Body.GetRawText())!.AsObject();
            (gone["current"], gone["current_sha256"]) = (null, name == "change-undo-newer" ? ChangeConflict.Absent : null);
            Assert.IsTrue(Wire.Read<ChangeConflict>(gone.ToJsonString()) is { Error.Length: > 0, Current: null } absent
                && absent.CurrentSha256 == (name == "change-undo-newer" ? "absent" : null), name);
            Assert.AreEqual(conflict.Error, Refusal.Read(example.Status, example.Body.GetRawText()).Sentence, name);
            using var refused = JsonDocument.Parse(example.Body.GetRawText());
            Assert.AreEqual(0, Contract.Unread(refused.RootElement, conflict).Count, name);
        }
        Assert.ThrowsExactly<JsonException>(() => Wire.Read<ChangeConflict>(Contract.Named("change-unknown").Body.GetRawText()));  // a refusal that is no conflict
        // Discord's setup, which the recorded list doesn't hold (it has Google and Slack): its two addresses are read.
        var discord = JsonNode.Parse(Contract.Filled(Contract.Named("connection-one").Body))!.AsObject();
        discord["setup"] = new JsonObject { ["invite_url"] = "https://discord.example/invite", ["portal_url"] = "https://discord.example/bot" };
        var read = Wire.Read<Connection>(discord.ToJsonString());
        Assert.IsTrue(read.Setup is { InviteUrl: "https://discord.example/invite", PortalUrl: "https://discord.example/bot", Manifest: null });
        using var json = JsonDocument.Parse(discord.ToJsonString());
        Assert.AreEqual(0, Contract.Unread(json.RootElement, read).Count);
    }

    [TestMethod]
    public void TheWordsThatStandForValuesAreTheOnesTheseTestsCanPutBack()
    {
        var known = new HashSet<string> { "<id>", "<time>", "<text>", "<seconds>", "<number>", "<flag>", "<names>", "<tmp>", "Bearer <token>" };
        foreach (var example in Contract.Examples)
        {
            foreach (var word in Strings(example.Request).Concat(Strings(example.Response)).Where(text => text.Contains('<') && text.Contains('>') && text.Length <= 16 && !text.StartsWith("/v1/", StringComparison.Ordinal)))  // a path that holds <id> is no word
            {
                // A path into the recording's temporary folders is written from <tmp> on (health's `vault`).
                Assert.IsTrue(known.Contains(word) || word.StartsWith("<tmp>/", StringComparison.Ordinal), $"{example.Name} writes '{word}', a word these tests don't know");
            }
        }
        Assert.IsTrue(Contract.Words.Keys.All(known.Contains));
    }

    private static IEnumerable<string> Strings(JsonElement value) => value.ValueKind switch
    {
        JsonValueKind.String => [value.GetString()!],
        JsonValueKind.Array => value.EnumerateArray().SelectMany(Strings),
        JsonValueKind.Object => value.EnumerateObject().SelectMany(field => Strings(field.Value)),
        _ => [],
    };
}
