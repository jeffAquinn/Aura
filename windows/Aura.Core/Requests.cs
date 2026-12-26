using System.Text.Json;

namespace Aura.Core;

/// <summary>A request as the app sends it: the two headers every request has, and a JSON body
/// where the route takes one.</summary>
public sealed record Request(string Method, string Path, IReadOnlyDictionary<string, string> Headers, string? Body);

/// <summary>Builds the app's requests. Each carries the token the server gave this app at start;
/// a request with a body says that the body is JSON.</summary>
public sealed class Requests(string token)
{
    public Request Get(string path) => new("GET", path, Headers(body: false), null);

    public Request Chat(string text) => Post("/v1/chat", new { text });

    /// <summary>The answer to a card. It is built from a CardAnswer, which only the card rules make,
    /// and only for a card that has its id.</summary>
    public Request Answer(CardAnswer answer) => Post("/v1/approvals", new { approvals = answer.Approvals, approval_id = answer.ApprovalId });

    public Request WhatWaits() => Get(CardRules.WaitingRoute);

    /// <summary>Stop one turn, by the id its stream began with (<see cref="Thinking"/>). A stop always
    /// names its turn: one that named none would stop whatever runs when it arrives, which may be
    /// another turn that began since (code review, 2026-12-25). With no id nothing is built.</summary>
    public Request Stop(string turnId) => string.IsNullOrWhiteSpace(turnId)
        ? throw new ArgumentException("A stop names the turn it stops.", nameof(turnId))
        : Post("/v1/stop", new { turn_id = turnId });

    private Request Post(string path, object body) => new("POST", path, Headers(body: true), JsonSerializer.Serialize(body));

    private Dictionary<string, string> Headers(bool body)
    {
        var headers = new Dictionary<string, string> { ["Authorization"] = $"Bearer {token}" };
        if (body)
        {
            headers["Content-Type"] = "application/json";
        }
        return headers;
    }
}
