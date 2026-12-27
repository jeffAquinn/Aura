using System.Text.Json;
using System.Text.Json.Serialization;

namespace Aura.Core;

/// <summary>One action that waits on a card: the tool, what it was asked to do, and the sentence
/// that says so. The arguments are shown as they came.</summary>
public sealed record CardAction
{
    public required string Tool { get; init; }
    public required JsonElement Args { get; init; }
    public required string Description { get; init; }
    /// <summary>A plan's card (`make_plan`): the plan as the server checked it, kept as it came.</summary>
    public JsonElement? Plan { get; init; }
    /// <summary>A card raised while a plan runs: which step of which plan it serves, kept as it came.</summary>
    public JsonElement? Step { get; init; }

    /// <summary>The plan this card asks to start, where it is a plan's card and the plan can be read.
    /// A plan that can't be read is no reason to lose the card: the description says in words what
    /// is asked, and the card is answered by its id either way.</summary>
    public CardPlan? PlanAsked() => Kept<CardPlan>(Plan) is { } plan && plan.Steps.All(step => step is not null) ? plan : null;

    /// <summary>The step this card serves, where a plan raised it and the step can be read.</summary>
    public CardStep? StepServed() => Kept<CardStep>(Step);

    private static T? Kept<T>(JsonElement? kept) where T : class
    {
        if (kept is not { ValueKind: JsonValueKind.Object } value)
        {
            return null;
        }
        try
        {
            return Wire.Read<T>(value.GetRawText());
        }
        catch (JsonException)
        {
            return null;
        }
    }
}

/// <summary>A plan as the server checked it (contract/v1/: plan-card): its goal and its steps, each
/// with the id the server gave it.</summary>
public sealed record CardPlan
{
    public required string Goal { get; init; }
    public required IReadOnlyList<CardPlanStep> Steps { get; init; }
    /// <summary>The running plan this one would take the place of, if there is one.</summary>
    public ReplacedPlan? Replaces { get; init; }
}

public sealed record CardPlanStep
{
    public required string Id { get; init; }
    public required string Does { get; init; }
    public required string Tool { get; init; }
    /// <summary>The steps that come first, by id.</summary>
    public IReadOnlyList<string> After { get; init; } = [];
    public required string DoneWhen { get; init; }
}

public sealed record ReplacedPlan
{
    public required string Id { get; init; }
    public required string Goal { get; init; }
}

/// <summary>Which step of which plan a card serves (contract/v1/: plan-step-card).</summary>
public sealed record CardStep
{
    public required string Plan { get; init; }
    public required string Goal { get; init; }
    public required string Step { get; init; }
    public required int Index { get; init; }
    public required int Total { get; init; }
    public required string Does { get; init; }
}

/// <summary>An approval card: the actions that wait, bound to the card's own id. A card with no id
/// can't be read at all, since the server takes no answer that names no card. Nor can one with a
/// blank id or with no actions: the server sends neither, and an answer to one would decide nothing
/// (Aura's review, 2026-12-25). Whoever reads one that way gets an error, and asks what waits.</summary>
public sealed record Card : IJsonOnDeserialized
{
    public required string ApprovalId { get; init; }
    public required IReadOnlyList<CardAction> Actions { get; init; }
    /// <summary>Where the card was raised ("mac", "slack"). The event that raises a card has none.</summary>
    public string? Origin { get; init; }

    void IJsonOnDeserialized.OnDeserialized()
    {
        // This runs before the reader has checked that what the type needs was there: a card that
        // lacks its actions has none here yet, and is refused by that check just after.
        if (string.IsNullOrWhiteSpace(ApprovalId))
        {
            throw new JsonException("A card has an id.");
        }
        if (Actions is not null && (Actions.Count == 0 || Actions.Any(action => action is null)))
        {
            throw new JsonException("A card has at least one action, and each of them is one.");
        }
    }
}

/// <summary>GET /v1/approvals/pending: the card that waits now, or none.</summary>
public sealed record Waiting
{
    public required Card? Pending { get; init; }
}

/// <summary>An answer to a card: one decision for each action, under the card's id. Only
/// <see cref="CardRules"/> makes one, and it can't be changed once made, so an answer that exists
/// is an answer to the card it was made for.</summary>
public sealed class CardAnswer
{
    internal CardAnswer(IReadOnlyList<bool> approvals, string approvalId) => (Approvals, ApprovalId) = (approvals, approvalId);

    public IReadOnlyList<bool> Approvals { get; }

    public string ApprovalId { get; }
}

/// <summary>The answer was not built, because the card has no id. Nothing was decided.</summary>
public sealed class NoCardIdException() : InvalidOperationException(
    "Aura couldn't tell which request this answer was for, so nothing was decided.");

/// <summary>The answer was not built, because it would start a plan whose steps the app couldn't
/// show. Such a card can be denied and nothing else.</summary>
public sealed class PlanNotShownException() : InvalidOperationException(
    "Aura couldn't show this plan's steps, so it can only be denied.");

/// <summary>What the app does once an answer to a card has come back.</summary>
public enum AfterAnswer
{
    /// <summary>Nothing can be taken as decided. Ask the server what waits before the card is shown
    /// as answered or may be answered again. It is the first of the two, so a value nobody set
    /// means this.</summary>
    AskWhatWaits,
    /// <summary>The turn goes on: read its event stream.</summary>
    ReadTheStream,
}

/// <summary>How a turn's stream ended, as the app saw it. Only <see cref="TurnReader"/> makes one,
/// from the bytes it was given, so one that exists says what was really read.</summary>
public sealed class StreamEnd
{
    internal StreamEnd(bool whole, bool failed, bool stopped, IReadOnlyList<Card> cards) =>
        (Whole, Failed, Stopped, Cards) = (whole, failed, stopped, cards);

    /// <summary>Every event was read, and the stream ended with `done` and nothing after it.</summary>
    public bool Whole { get; }

    /// <summary>The server said the turn failed (`error`).</summary>
    public bool Failed { get; }

    /// <summary>The server said the turn was stopped (`stopped`).</summary>
    public bool Stopped { get; }

    /// <summary>The cards the stream raised. A turn stops at its first, so a whole stream holds one or none.</summary>
    public IReadOnlyList<Card> Cards { get; }
}

/// <summary>What the app does once a turn's stream has ended.</summary>
public enum AfterStream
{
    /// <summary>The stream doesn't say what waits. Ask the server before anything is shown as
    /// settled. It is the first of the three, so a value nobody set means this.</summary>
    AskWhatWaits,
    /// <summary>The turn ran to one card and waits there: show that card.</summary>
    ShowTheCard,
    /// <summary>The turn ran to its end and raised no card: it left nothing waiting.</summary>
    NothingWaits,
}

/// <summary>The rules a client keeps with a card (contract/v1/: approval-card, approval-stale,
/// approval-no-id, approval-not-started, plan-card, chat-failed).</summary>
public static class CardRules
{
    /// <summary>The route asked after an answer to a card, and after a turn that was not read whole: it
    /// says what waits now and nothing else. The conversation's route (`GET /v1/conversation`, also in
    /// the contract's core) holds the same card beside every message, and a card read from it when
    /// the conversation is loaded is the server's too (Aura's review, 2026-12-26).</summary>
    public const string WaitingRoute = "/v1/approvals/pending";

    /// <summary>The tool whose card asks to start a plan.</summary>
    public const string PlanTool = "make_plan";

    /// <summary>Whether the person may allow anything on this card. Not where it asks to start a plan
    /// whose steps the app couldn't read: they would be starting something they can't see (Aura's
    /// ruling, 2026-12-26). The card is kept and shown by its words, and it offers Deny only. A UI
    /// asks this before it offers Allow; an answer that allows anyway is not built.</summary>
    public static bool MayAllow(Card card) => card.Actions.All(action => !AsksForAPlan(action) || (action.PlanAsked() is { } plan && CanBeShown(plan)));

    private static bool AsksForAPlan(CardAction action) => action.Tool == PlanTool || action.Plan is not null;

    /// <summary>A plan the person can see: it says what it is for, and each of its steps has its id,
    /// says what it does and names its tool. The tool is what the person is allowing, and the server
    /// gives every step one (Aura's review, 2026-12-26). One that reads as a plan and shows nothing is
    /// not one of these.</summary>
    private static bool CanBeShown(CardPlan plan) =>
        !string.IsNullOrWhiteSpace(plan.Goal) && plan.Steps.Count > 0
        && plan.Steps.All(step => !string.IsNullOrWhiteSpace(step.Id) && !string.IsNullOrWhiteSpace(step.Does) && !string.IsNullOrWhiteSpace(step.Tool));

    /// <summary>Deny every action: the answer when the person gives none.</summary>
    public static CardAnswer Deny(Card card) => Answer(card, [.. card.Actions.Select(_ => false)]);

    public static CardAnswer Allow(Card card) => Answer(card, [.. card.Actions.Select(_ => true)]);

    /// <summary>The answer when the person gives none: Deny.</summary>
    public static CardAnswer WhenNoneIsGiven(Card card) => Deny(card);

    /// <summary>An answer under the pressed card's own id, with one decision for each action. With
    /// no id nothing is built, so nothing can be sent: an answer never falls back to another card.</summary>
    public static CardAnswer Answer(Card card, IReadOnlyList<bool> decisions)
    {
        if (string.IsNullOrWhiteSpace(card.ApprovalId))
        {
            throw new NoCardIdException();
        }
        if (card.Actions.Count == 0 || card.Actions.Any(action => action is null))
        {
            throw new ArgumentException("A card with no actions, or with one that is nothing, takes no answer.", nameof(card));
        }
        bool[] decided = [.. decisions];  // a copy, taken first: what is checked below is what is sent, whatever the caller's list does next
        if (decided.Length != card.Actions.Count)
        {
            throw new ArgumentException($"A card with {card.Actions.Count} actions takes {card.Actions.Count} decisions, not {decided.Length}.", nameof(decisions));
        }
        if (decided.Contains(true) && !MayAllow(card))
        {
            throw new PlanNotShownException();
        }
        return new CardAnswer(Array.AsReadOnly(decided), card.ApprovalId);  // read-only through any cast, too
    }

    /// <summary>After any answer that is not a 2xx, a failure of the server included, the app asks
    /// what waits. A status alone doesn't say whether the card still does.</summary>
    public static AfterAnswer After(int status) => status is >= 200 and < 300 ? AfterAnswer.ReadTheStream : AfterAnswer.AskWhatWaits;

    /// <summary>After a stream that broke, the app asks what waits (Aura's review, 2026-12-25). A
    /// card may have been raised that the person never saw: in an `approval` event that couldn't be
    /// read, or after the point where the connection dropped or the stream stopped short of `done`.
    /// No stream at all means the same. So does a turn the server says failed or was stopped: neither
    /// says whether a card still waits, and a Stop can land after the server has a card and before
    /// it has sent it (the security review of 2026-12-25). Only a stream read whole, of a turn that
    /// ran to its end or to its card, is taken at its word.</summary>
    public static AfterStream AfterTheStream(StreamEnd? end) => end switch
    {
        { Whole: true, Failed: false, Stopped: false, Cards.Count: 0 } => AfterStream.NothingWaits,
        { Whole: true, Failed: false, Stopped: false, Cards.Count: 1 } => AfterStream.ShowTheCard,
        _ => AfterStream.AskWhatWaits,
    };
}

/// <summary>An answer that is not a 2xx, as the person reads it.</summary>
public sealed record Refusal(int Status, string Sentence)
{
    /// <summary>The server's sentence where the body has one (`error`). A body the route doesn't take
    /// has another shape (`detail`), and is shown as it came.</summary>
    public static Refusal Read(int status, string body)
    {
        try
        {
            using var parsed = JsonDocument.Parse(body);
            if (parsed.RootElement.ValueKind == JsonValueKind.Object
                && parsed.RootElement.TryGetProperty("error", out var error)
                && error.ValueKind == JsonValueKind.String
                && error.GetString() is { Length: > 0 } sentence)
            {
                return new Refusal(status, sentence);
            }
        }
        catch (JsonException)
        {
        }
        return new Refusal(status, body);
    }
}
