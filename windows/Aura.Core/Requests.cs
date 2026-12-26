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

    public Request ChatCapacity() => Post("/v1/chat/capacity", new { });

    public Request NewConversation() => Post("/v1/conversation/new", new { });

    /// <summary>A saved chat's messages. The id is one part of the path, and only an id the server
    /// itself would take is written there.</summary>
    public Request ChatMessages(string id) => Get($"/v1/chats/{Named(id)}/messages");

    public Request OpenChat(string id) => Post("/v1/chats/open", new { id = Named(id) });

    public Request ArchiveChat(string id, bool archived) => Post("/v1/chats/archive", new { id = Named(id), archived });

    public Request DeleteChat(string id) => Post("/v1/chats/delete", new { id = Named(id) });

    /// <summary>A saved chat's id, as the server takes one: 1 to 64 letters, digits, `_` and `-`.
    /// The list of chats passes on whatever a file in the Vault says its id is, so one that is
    /// anything else is refused here: `..` in a path would name another route (code review, 2026-12-26).</summary>
    private static string Named(string id) =>
        id is { Length: >= 1 and <= 64 } && id.All(letter => char.IsAsciiLetterOrDigit(letter) || letter is '_' or '-')
            ? id
            : throw new ArgumentException("A saved chat is named by its id: letters, digits, _ and -.", nameof(id));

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
