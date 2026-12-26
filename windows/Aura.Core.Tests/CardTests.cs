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

    [TestMethod]
    public void TheRequestsTheLibraryBuildsAreTheOnesRecorded()
    {
        var card = Raised();
        Same(Contract.Named("approval-denied").Request, App.Answer(CardRules.Deny(card)), "approval-denied");
        Same(Contract.Named("approval-allowed").Request, App.Answer(CardRules.Allow(card)), "approval-allowed");
        Same(Contract.Named("approval-waiting").Request, App.WhatWaits(), "approval-waiting");
        Same(Contract.Named("status").Request, App.Get("/v1/status"), "status");
        var said = Contract.Named("chat-turn").Request;
        Same(said, App.Chat(said.GetProperty("body").GetProperty("text").GetString()!), "chat-turn");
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
        // The route it asks is in the contract's core, and the conversation's route is not.
        Assert.IsTrue(Contract.CoreRoutes.ContainsKey($"GET {CardRules.WaitingRoute}") && App.WhatWaits().Path == CardRules.WaitingRoute);
        Assert.IsFalse(Contract.CoreRoutes.Keys.Any(route => route.Contains("/v1/conversation")));
    }
}
