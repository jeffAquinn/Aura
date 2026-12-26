using System.Text.Json;

namespace Aura.Core;

/// <summary>One action that waits on a card: the tool, what it was asked to do, and the sentence
/// that says so. The arguments are shown as they came.</summary>
public sealed record CardAction
{
    public required string Tool { get; init; }
    public required JsonElement Args { get; init; }
    public required string Description { get; init; }
}

/// <summary>An approval card: the actions that wait, bound to the card's own id. A card with no id
/// can't be read at all, since the server takes no answer that names no card.</summary>
public sealed record Card
{
    public required string ApprovalId { get; init; }
    public required IReadOnlyList<CardAction> Actions { get; init; }
    /// <summary>Where the card was raised ("mac", "slack"). The event that raises a card has none.</summary>
    public string? Origin { get; init; }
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

/// <summary>The rules a client keeps with a card (contract/v1/: approval-card, approval-stale,
/// approval-no-id, approval-not-started).</summary>
public static class CardRules
{
    /// <summary>The route that says what waits now. Never the conversation's route, which is not in
    /// the contract's core.</summary>
    public const string WaitingRoute = "/v1/approvals/pending";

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
        if (decisions.Count != card.Actions.Count)
        {
            throw new ArgumentException($"A card with {card.Actions.Count} actions takes {card.Actions.Count} decisions, not {decisions.Count}.", nameof(decisions));
        }
        return new CardAnswer([.. decisions], card.ApprovalId);  // a copy: the caller's list can't change it afterwards
    }

    /// <summary>After any answer that is not a 2xx, a failure of the server included, the app asks
    /// what waits. A status alone doesn't say whether the card still does.</summary>
    public static AfterAnswer After(int status) => status is >= 200 and < 300 ? AfterAnswer.ReadTheStream : AfterAnswer.AskWhatWaits;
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
