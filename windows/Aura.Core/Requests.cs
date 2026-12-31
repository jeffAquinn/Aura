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

    /// <summary>The messages from the connections. After: only those newer than this number. Wait:
    /// how long the server may hold the answer for one to come, 25 seconds at most.</summary>
    public Request Messages(int after = 0, int waitSeconds = 0) =>
        Get(after <= 0 && waitSeconds <= 0 ? "/v1/messages" : $"/v1/messages?after={Math.Max(0, after)}&wait={Math.Clamp(waitSeconds, 0, 25)}");

    /// <summary>Take back a site's approval. Only a host name is written into the path.</summary>
    public Request RemoveSite(string host) => new("DELETE", $"/v1/web/sites/{Host(host)}", Headers(body: false), null);

    /// <summary>The person's answer to a request to read a site. With no answer from the person, a
    /// client sends `allow` false.</summary>
    public Request AnswerSiteRequest(string requestId, bool allow) => Post($"/v1/web/sites/requests/{Named(requestId)}", new { allow });

    /// <summary>The person's answer to a search that waits. Allow lets that one query go, once: no
    /// site is approved by it and the next search asks again. With no answer from the person, a client
    /// sends `allow` false.</summary>
    public Request AnswerSearchRequest(string requestId, bool allow) => Post($"/v1/web/searches/requests/{Named(requestId)}", new { allow });

    /// <summary>Switch talking to Aura from a connection on or off, in this channel. The channel is
    /// always sent: the server keeps the one it is given, and given none it would put its usual one
    /// in place of the person's (code review, 2026-12-26).</summary>
    public Request SwitchChat(string connectionId, bool enabled, string channel) =>
        new("PUT", $"/v1/connections/{Named(connectionId)}/chat", Headers(body: true), JsonSerializer.Serialize(new { enabled, channel = Channel(channel) }));

    /// <summary>Ask a connection whether its sign-in still works. The answer is the connection as it then is.</summary>
    public Request CheckConnection(string connectionId) => Post($"/v1/connections/{Named(connectionId)}/check", new { });

    /// <summary>Sign Aura out of a connection.</summary>
    public Request Disconnect(string connectionId) => Post($"/v1/connections/{Named(connectionId)}/disconnect", new { });

    /// <summary>Ask Anthropic, with the key the server holds, which cloud models the account may use.</summary>
    public Request SyncCloudModels() => Post("/v1/models/sync-cloud", new { });

    public Request Change(string id) => Get($"/v1/changes/{Named(id)}");

    public Request FlagChange(string id, string note) => Post($"/v1/changes/{Named(id)}/flag", new { note });

    /// <summary>Undo a change. Over a later change the server refuses until the undo carries the
    /// fingerprint of what the file holds now (<see cref="ChangeConflict"/>), which the person has seen.</summary>
    public Request UndoChange(string id, string? confirmSha256 = null) => confirmSha256 is null
        ? Post($"/v1/changes/{Named(id)}/undo", new { })
        : Post($"/v1/changes/{Named(id)}/undo", new { confirm_sha256 = confirmSha256 == ChangeConflict.Absent ? confirmSha256 : Fingerprint(confirmSha256) });

    /// <summary>Save the person's own version over a change. The fingerprint is that of the content
    /// they opened, or none where there was no file.</summary>
    public Request EditChange(string id, string content, string? expectedSha256) =>
        Post($"/v1/changes/{Named(id)}/edit", new { content, expected_sha256 = expectedSha256 is null ? null : Fingerprint(expectedSha256) });

    /// <summary>Give each role its model. Every role is sent, as the server listed them: it refuses a
    /// change that leaves one out, and then nothing changes.</summary>
    public Request ChooseModels(IReadOnlyDictionary<string, ModelChoice> roles) => roles.Count == 0
        ? throw new ArgumentException("A change of models names every role.", nameof(roles))
        : new("PUT", "/v1/models", Headers(body: true),
            JsonSerializer.Serialize(new { roles = roles.ToDictionary(role => role.Key, role => new { provider = role.Value.Provider, model = role.Value.Model }) }));

    /// <summary>Which Developer takes code-change requests: claude or codex.</summary>
    public Request ChooseCodingEngine(string engine) => new("PUT", "/v1/models/coding-engine", Headers(body: true), JsonSerializer.Serialize(new { engine = Engine(engine) }));

    /// <summary>Unload every local model held in memory. Roles and settings stay.</summary>
    public Request UnloadModels() => Post("/v1/models/unload", new { });

    /// <summary>The model and effort one Developer runs on: scope "chat" for the chat box, "create" for the HOL Terminal.</summary>
    public Request ChooseDeveloperModel(string engine, string model, string effort, string scope) =>
        scope is not ("chat" or "create") || model is not { Length: >= 1 and <= 64 } || effort is not { Length: >= 1 and <= 16 }
            ? throw new ArgumentException("A Developer's model is chosen by its id and an effort, for the chat or for Create.")
            : new("PUT", $"/v1/developer/{Engine(engine)}/model", Headers(body: true), JsonSerializer.Serialize(new { model, effort, scope }));

    /// <summary>Ask one Developer's account to answer once, in an empty container. It can take two minutes.</summary>
    public Request CheckDeveloper(string engine) => Post($"/v1/developer/{Engine(engine)}/check", new { });

    public Request ResetPersona() => Post("/v1/persona/reset", new { });

    /// <summary>Launch an approved HOL session with Claude Code or Codex as Create. `snapshot` is the
    /// one the list gave (<see cref="HolOverview.Snapshot"/>): the server refuses a start made against an older list.</summary>
    public Request StartHol(string session, string snapshot, string engine) =>
        snapshot is not { Length: 64 } || !snapshot.All(char.IsAsciiHexDigit)
            ? throw new ArgumentException("A start sends back the snapshot the list gave.", nameof(snapshot))
            : Post($"/v1/hol/{Named(session)}/start", new { snapshot, engine = Engine(engine) });

    /// <summary>The terminal's lines since a place in its output: `after` is the `next` of the last read.</summary>
    public Request HolTerminal(string terminal, int after) => after < 0
        ? throw new ArgumentOutOfRangeException(nameof(after))
        : Get($"/v1/hol/terminals/{Named(terminal)}?after={after.ToString(System.Globalization.CultureInfo.InvariantCulture)}");

    /// <summary>A line for the container's shell (12,000 characters at most, the server's limit).</summary>
    public Request HolCommand(string terminal, string command) => command is not { Length: >= 1 and <= 12_000 }
        ? throw new ArgumentException("A command is 1 to 12,000 characters.", nameof(command))
        : Post($"/v1/hol/terminals/{Named(terminal)}/command", new { command });

    /// <summary>A message to Create (8,000 characters at most, the server's limit). The answer comes when Create's turn ends.</summary>
    public Request HolMessage(string terminal, string message) => message is not { Length: >= 1 and <= 8_000 }
        ? throw new ArgumentException("A message to Create is 1 to 8,000 characters.", nameof(message))
        : Post($"/v1/hol/terminals/{Named(terminal)}/message", new { message });

    public Request StopHol(string terminal) => Post($"/v1/hol/terminals/{Named(terminal)}/stop", new { });

    private static string Engine(string engine) => engine is "claude" or "codex" ? engine : throw new ArgumentException("A Developer is claude or codex.", nameof(engine));

    /// <summary>Give one capability a setting. The server takes only a choice the row offers, and
    /// answers with what changed and the list as it now is.</summary>
    public Request ChangePermission(string capability, string setting) => capability.Length == 0 || setting is not ("off" or "ask" or "allowed")
        ? throw new ArgumentException("A permission change names a capability and one of off, ask and allowed.")
        : new("PUT", "/v1/permissions", Headers(body: true), JsonSerializer.Serialize(new { changes = new[] { new { capability, setting } } }));

    /// <summary>Put one family's settings, or with "all" every setting, back to the defaults.</summary>
    public Request ResetPermissions(string family) => family.Length == 0
        ? throw new ArgumentException("A reset names a family, or all.", nameof(family))
        : new("PUT", "/v1/permissions", Headers(body: true), JsonSerializer.Serialize(new { reset = family }));

    public Request OpenChat(string id) => Post("/v1/chats/open", new { id = Named(id) });

    public Request ArchiveChat(string id, bool archived) => Post("/v1/chats/archive", new { id = Named(id), archived });

    public Request DeleteChat(string id) => Post("/v1/chats/delete", new { id = Named(id) });

    /// <summary>An id that goes into a request, as the server takes one: 1 to 64 letters, digits, `_`
    /// and `-`. The list of chats passes on whatever a file in the Vault says its id is, so one that
    /// is anything else is refused here: `..` in a path would name another route (code review, 2026-12-26).</summary>
    private static string Named(string id) =>
        id is { Length: >= 1 and <= 64 } && id.All(letter => char.IsAsciiLetterOrDigit(letter) || letter is '_' or '-')
            ? id
            : throw new ArgumentException("An id is letters, digits, _ and -, 64 at most.", nameof(id));

    /// <summary>A host name that goes into a path: labels of letters, digits, `-` and `_`, with one
    /// dot between them. So never an empty label: `.` and `..` are no host. The underscore is there
    /// because the server approves such a host. The server's own rule for a host is looser still (it
    /// has none for a label), so a name it lists that is no host name can't be taken back from here.</summary>
    private static string Host(string host) =>
        host is { Length: >= 1 and <= 253 } && host.Split('.').All(label => label.Length is >= 1 and <= 63 && label.All(letter => char.IsAsciiLetterOrDigit(letter) || letter is '-' or '_'))
            ? host
            : throw new ArgumentException("A site is named by its host.", nameof(host));

    /// <summary>A Slack channel's name as the server keeps it: lowercase letters, digits, `-` and `_`.</summary>
    private static string Channel(string channel) =>
        channel is { Length: >= 1 and <= 80 } && channel.All(letter => letter is (>= 'a' and <= 'z') or (>= '0' and <= '9') or '-' or '_')
            ? channel
            : throw new ArgumentException("A channel's name is lowercase letters, digits, - and _.", nameof(channel));

    /// <summary>A file's fingerprint: 64 hexadecimal digits.</summary>
    private static string Fingerprint(string sha256) =>
        sha256 is { Length: 64 } && sha256.All(char.IsAsciiHexDigit)
            ? sha256
            : throw new ArgumentException("A fingerprint is 64 hexadecimal digits.", nameof(sha256));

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
