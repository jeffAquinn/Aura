using System.Text.Json;

namespace Aura.Core;

// What the app reads of each answer in the contract's core (contract/v1/). A field the server sends
// and no type here reads is on a list by name in the tests, so one that is added shows up there.
// A value kept as it came is a JsonElement: the app passes it on or shows it without reading into it.

/// <summary>GET /v1/status.</summary>
public sealed record Status
{
    public required string Model { get; init; }
    /// <summary>Null where the server can't say: a cloud model, or a local server that isn't up.</summary>
    public required bool? ModelLoaded { get; init; }
    public required double ServerMemoryMb { get; init; }
    public required bool Docker { get; init; }
    public required SkillCount Skills { get; init; }
    public required int TasksRunning { get; init; }
    public required IReadOnlyList<JsonElement> Alerts { get; init; }
    public required JsonElement ContinuousAudit { get; init; }
}

public sealed record SkillCount
{
    public required int Enabled { get; init; }
    public required int Installed { get; init; }
}

/// <summary>POST /v1/stop.</summary>
public sealed record StopAnswer
{
    public required bool Stopped { get; init; }
}

/// <summary>GET /v1/health: what the app asks while it waits and watches.</summary>
public sealed record Health
{
    public required string Status { get; init; }
    public required string Model { get; init; }
    /// <summary>Null where the server can't say: a cloud model, or a local server that isn't up.</summary>
    public required bool? ModelLoaded { get; init; }
    public required string SearchMode { get; init; }
    /// <summary>The Vault's folder on the server's machine.</summary>
    public required string Vault { get; init; }
    public required bool Busy { get; init; }
    public required bool AwaitingApproval { get; init; }
    public RuntimeHealth? RuntimeHealth { get; init; }
    public GovernanceHealth? GovernanceHealth { get; init; }
}

public sealed record RuntimeHealth
{
    public required string State { get; init; }
    public required string Provider { get; init; }
    public required string Model { get; init; }
    public required string Detail { get; init; }
}

public sealed record GovernanceHealth
{
    public required string State { get; init; }
    public required AgentHealth Agent { get; init; }
    public required IReadOnlyList<string> OptionalConnectionAttention { get; init; }
}

public sealed record AgentHealth
{
    public required string State { get; init; }
    public required IReadOnlyDictionary<string, int> Agents { get; init; }
    public required string Detail { get; init; }
}

/// <summary>POST /v1/chat/capacity: how much the person can write in the next message.</summary>
public sealed record ChatCapacity
{
    public required string Provider { get; init; }
    public required string Model { get; init; }
    /// <summary>Null where Aura keeps no window for the model (a cloud model).</summary>
    public required int? ContextTokens { get; init; }
    public required int OverheadTokens { get; init; }
    public required int HistoryTokens { get; init; }
    public required int ReplyReserveTokens { get; init; }
    public required int AvailableInputTokens { get; init; }
    /// <summary>Null where Aura keeps no limit for the model. The transport's limit always holds.</summary>
    public required int? MaxCharacters { get; init; }
    public required int TransportMaxCharacters { get; init; }
    public required bool Estimated { get; init; }
}

/// <summary>GET /v1/conversation, and the answer to opening or deleting a saved chat: the
/// conversation as the server keeps it.</summary>
public sealed record Conversation
{
    public required IReadOnlyList<Message> Messages { get; init; }
    /// <summary>What waits, kept as it came: null, or the card as in GET /v1/approvals/pending.</summary>
    public required JsonElement? Pending { get; init; }

    /// <summary>The card that waits, where one does and it can be read. The messages are read either
    /// way: for a moment the server can name a card before it has given it its id (code review,
    /// 2026-12-26), and a conversation the person can't see is the worse failure.</summary>
    public Card? WaitingCard()
    {
        if (Pending is not { ValueKind: JsonValueKind.Object } kept)
        {
            return null;
        }
        try
        {
            // A card with a blank id is no card either: no answer can be built for it.
            return Wire.Read<Card>(kept.GetRawText()) is { } card && !string.IsNullOrWhiteSpace(card.ApprovalId) ? card : null;
        }
        catch (JsonException)
        {
            return null;
        }
    }

    /// <summary>Something waits and this answer doesn't say what: ask GET /v1/approvals/pending.</summary>
    public bool AskWhatWaits => Pending is { ValueKind: not JsonValueKind.Null } && WaitingCard() is null;
    /// <summary>What a restart cut short, in words for the person.</summary>
    public string? RecoveryNote { get; init; }
}

/// <summary>One message as the person saw it: "user" or "aura".</summary>
public sealed record Message
{
    public required string Role { get; init; }
    public required string Text { get; init; }
    /// <summary>Where the person wrote it, when not in this app ("slack").</summary>
    public string? Origin { get; init; }
    /// <summary>When it was said. None for a message from before times were kept.</summary>
    public string? Time { get; init; }
}

/// <summary>GET /v1/chats, and the answer to archiving one: the saved chats, newest first, and
/// which one is open.</summary>
public sealed record SavedChats
{
    public required string Current { get; init; }
    public required IReadOnlyList<SavedChat> Chats { get; init; }
}

public sealed record SavedChat
{
    public required string Id { get; init; }
    public required string Title { get; init; }
    public required string Updated { get; init; }
    /// <summary>The chat's file, by its path from the top of the Vault. Empty for a chat on hold.</summary>
    public required string File { get; init; }
    public bool Archived { get; init; }
    /// <summary>The chat is on hold: it is listed, and its title and file are withheld.</summary>
    public bool Held { get; init; }
}

/// <summary>GET /v1/chats/{id}/messages: a saved chat's messages, read without opening it.</summary>
public sealed record ChatMessages
{
    public required string Id { get; init; }
    public required IReadOnlyList<Message> Messages { get; init; }
}

/// <summary>GET /v1/web/sites: the sites the person approved for reading, by host, and the requests
/// to read one that wait. A request is kept as it came: contract/v1/ holds no example of one.</summary>
public sealed record ApprovedSites
{
    public required IReadOnlyList<string> Hosts { get; init; }
    public required IReadOnlyList<JsonElement> Pending { get; init; }
}

/// <summary>GET /v1/web/searches: the web searches a session of Aura's is waiting to make
/// (contract/v1/: searches-none, search-waiting). Each needs the person's own answer; none is remembered.</summary>
public sealed record WaitingSearches
{
    public required IReadOnlyList<SearchRequest> Pending { get; init; }
}

/// <summary>One search that waits. A client shows the query whole and unchanged, with the note, and
/// answers under the request's id. With no answer from the person, the answer is `allow` false.</summary>
public sealed record SearchRequest
{
    public required string Id { get; init; }
    /// <summary>Who asks, in the server's words.</summary>
    public required string Who { get; init; }
    /// <summary>The query exactly as it would be sent.</summary>
    public required string Query { get; init; }
    /// <summary>Where it would go, in the server's words.</summary>
    public required string Destinations { get; init; }
    /// <summary>The line every such card carries, in the server's words.</summary>
    public required string Note { get; init; }
}

/// <summary>GET /v1/messages: what came in from the connections, and the newest one's number.</summary>
public sealed record RemoteMessages
{
    public required IReadOnlyList<RemoteMessage> Messages { get; init; }
    public required int Latest { get; init; }
}

public sealed record RemoteMessage
{
    public required int Id { get; init; }
    /// <summary>"Slack" or "Discord".</summary>
    public required string Source { get; init; }
    public required string Place { get; init; }
    public required string Author { get; init; }
    public required string Text { get; init; }
    /// <summary>"dm", "mention", "channel", or "reply" for an answer Aura couldn't post.</summary>
    public required string Kind { get; init; }
    /// <summary>When, in seconds since 1970.</summary>
    public required double At { get; init; }
}

/// <summary>GET /v1/changes: what Aura and her agents changed in the Vault, newest first.</summary>
public sealed record ChangeList
{
    public required IReadOnlyList<Change> Changes { get; init; }
}

public sealed record Change
{
    public required string Id { get; init; }
    public required string Ts { get; init; }
    public required string Path { get; init; }
    /// <summary>"created", "changed" or "deleted".</summary>
    public required string Kind { get; init; }
    public required string Actor { get; init; }
    /// <summary>Who approved it, where someone did.</summary>
    public string? By { get; init; }
    public string? Session { get; init; }
    /// <summary>The file's fingerprint before and after. None before where the change created the file.</summary>
    public string? BeforeSha256 { get; init; }
    public string? AfterSha256 { get; init; }
    public int? LinesBefore { get; init; }
    public int? LinesAfter { get; init; }
    /// <summary>The person's note, where they marked the change as wrong.</summary>
    public string? Flag { get; init; }
    public bool? EarlierExpired { get; init; }
    /// <summary>Where the change was undone or edited since, in words.</summary>
    public string? FollowedBy { get; init; }
}

/// <summary>GET /v1/changes/{id}: one change, with the file's earlier content and what it holds now.</summary>
public sealed record ChangeDetail
{
    public required Change Change { get; init; }
    public string? Earlier { get; init; }
    public bool? EarlierExpired { get; init; }
    public string? Current { get; init; }
    public string? CurrentSha256 { get; init; }
}

/// <summary>The answer to an undo or an edit: what was done, in words.</summary>
public sealed record ChangeDone
{
    public required string Output { get; init; }
}

/// <summary>An undo or an edit that was refused because the file has changed since (409): the
/// sentence, and what the file is now. An undo is sent again with <see cref="CurrentSha256"/> only
/// once the person has seen that state.</summary>
public sealed record ChangeConflict
{
    /// <summary>The word that stands for a fingerprint where the file is no longer there.</summary>
    public const string Absent = "absent";

    public required string Error { get; init; }
    /// <summary>What the file holds now. Null where it isn't text, or is gone.</summary>
    public required string? Current { get; init; }
    /// <summary>The file's fingerprint now. For a refused undo of a file that is gone it is
    /// <see cref="Absent"/>; for a refused edit of one it is null.</summary>
    public required string? CurrentSha256 { get; init; }
}

/// <summary>GET and PUT /v1/permissions. A change answers with what changed, then the list.</summary>
public sealed record Permissions
{
    public IReadOnlyList<PermissionChange>? Changed { get; init; }
    public required string State { get; init; }
    public required bool Held { get; init; }
    public required IReadOnlyList<PermissionFamily> Families { get; init; }
    public required string Note { get; init; }
}

public sealed record PermissionChange
{
    public required string Capability { get; init; }
    public required string Old { get; init; }
    public required string New { get; init; }
}

public sealed record PermissionFamily
{
    public required string Family { get; init; }
    public required string Summary { get; init; }
    public required IReadOnlyList<PermissionRow> Rows { get; init; }
}

public sealed record PermissionRow
{
    public required string Capability { get; init; }
    public required string Setting { get; init; }
    public required string Default { get; init; }
    public required IReadOnlyList<string> Choices { get; init; }
    public required string Floor { get; init; }
    public required string Locked { get; init; }
    public required string Owner { get; init; }
}

/// <summary>GET /v1/connections (a list of these) and the routes of one connection.</summary>
public sealed record Connection
{
    public required string Id { get; init; }
    public required string Label { get; init; }
    public required string State { get; init; }
    public required bool Configured { get; init; }
    public required string? Account { get; init; }
    public required IReadOnlyList<ConnectionService> Services { get; init; }
    public required IReadOnlyList<ConnectionCredential> Credentials { get; init; }
    public required string? Problem { get; init; }
    public required IReadOnlyList<JsonElement> Checks { get; init; }
    /// <summary>What a connection's setup needs to show, where it has any (Slack's return address
    /// and app manifest).</summary>
    public ConnectionSetup? Setup { get; init; }
    /// <summary>A connection's live messages, where it has them (Slack, Discord).</summary>
    public LiveMessages? Live { get; init; }
}

public sealed record ConnectionSetup
{
    public string? RedirectUrl { get; init; }
    public string? Manifest { get; init; }
    /// <summary>Discord: the address that adds the bot to a server, and the bot's own page.</summary>
    public string? InviteUrl { get; init; }
    public string? PortalUrl { get; init; }
}

public sealed record LiveMessages
{
    public required string State { get; init; }
    public required string Detail { get; init; }
    public required bool Configured { get; init; }
    public required IReadOnlyList<ConnectionCredential> Credentials { get; init; }
    /// <summary>Slack's chat switch, shown as it came.</summary>
    public JsonElement? Chat { get; init; }
}

public sealed record ConnectionService
{
    public required string Id { get; init; }
    public required string Label { get; init; }
    public required string Purpose { get; init; }
    public required bool Granted { get; init; }
}

/// <summary>Whether a credential is set, never the credential.</summary>
public sealed record ConnectionCredential
{
    public required string Name { get; init; }
    public required string Label { get; init; }
    public required bool Set { get; init; }
    public required string? Hint { get; init; }
    public required bool Retired { get; init; }
}

/// <summary>GET /v1/mcp: the custom servers approved or paused, and the reviews that wait.</summary>
public sealed record CustomServers
{
    public required string State { get; init; }
    public required IReadOnlyList<CustomServer> Servers { get; init; }
    public required IReadOnlyList<ServerReview> Reviews { get; init; }
}

public sealed record CustomServer
{
    public required string Id { get; init; }
    public required string Name { get; init; }
    public required string Url { get; init; }
    public required string State { get; init; }
    public required string Why { get; init; }
    public required IReadOnlyList<JsonElement> Tools { get; init; }
    public required IReadOnlyList<JsonElement> Changes { get; init; }
    public required string Credential { get; init; }
}

/// <summary>A custom server's review: POST /v1/mcp begins one, and deciding it answers with it.</summary>
public sealed record ServerReview
{
    public required string Id { get; init; }
    public required string Skill { get; init; }
    public required string Stage { get; init; }
    public required string Message { get; init; }
    public string? Phase { get; init; }
    /// <summary>The audit's report, shown as it came. Null until the audit has run.</summary>
    public required JsonElement? Report { get; init; }
    /// <summary>The Connection Card, shown as it came. Absent until the audit has run.</summary>
    public JsonElement? Connection { get; init; }
}

/// <summary>GET and PUT /v1/models.</summary>
public sealed record Models
{
    public required IReadOnlyDictionary<string, ModelChoice> Roles { get; init; }
    public required IReadOnlyDictionary<string, string> RoleLabels { get; init; }
    public required string CodingEngine { get; init; }
    public required IReadOnlyList<string> OllamaModels { get; init; }
    public required IReadOnlyList<string> LlamacppModels { get; init; }
    public required IReadOnlyList<string> MlxModels { get; init; }
    public required IReadOnlyList<string> OmlxModels { get; init; }
    public required IReadOnlyList<string> AnthropicModels { get; init; }
    public required bool AnthropicKeySet { get; init; }
    public required SleepMode SleepMode { get; init; }
    public required string? StartupModelProblem { get; init; }
}

/// <summary>GET /v1/hol: what can be started in the HOL Terminal.</summary>
public sealed record HolOverview
{
    /// <summary>Sent back with a start, so that none is made against an older list.</summary>
    public required string Snapshot { get; init; }
    public required string VaultProject { get; init; }
    public required IReadOnlyList<HolSession> Sessions { get; init; }
    public required IReadOnlyList<JsonElement> Savepoints { get; init; }
    public required HolDefaults Defaults { get; init; }
    public required Models Catalog { get; init; }
    public required string Notice { get; init; }
    public required IReadOnlyList<DeveloperEngine> Developers { get; init; }
    public required HolVaultSnapshot VaultSnapshot { get; init; }
    /// <summary>Ended sessions whose changes still wait for a decision.</summary>
    public required IReadOnlyList<JsonElement> Kept { get; init; }
}

public sealed record HolSession
{
    public required string Name { get; init; }
    public required string Purpose { get; init; }
    public required string Runner { get; init; }
    public required string Prompt { get; init; }
    public required string Version { get; init; }
}

public sealed record HolDefaults
{
    public required ModelChoice Model { get; init; }
    public required string? Effort { get; init; }
}

/// <summary>What a session with Create copies into its container.</summary>
public sealed record HolVaultSnapshot
{
    public required int Files { get; init; }
    public required long Bytes { get; init; }
    public required bool WithinLimits { get; init; }
}

/// <summary>The container's shell: whether it runs, and its lines from the place asked.</summary>
public sealed record HolTerminal
{
    public required string Id { get; init; }
    public required bool Running { get; init; }
    public required IReadOnlyList<string> Output { get; init; }
    /// <summary>Where the next read starts.</summary>
    public required int Next { get; init; }
}

/// <summary>The answer to a start.</summary>
public sealed record HolRun
{
    public required string Session { get; init; }
    public required string WorkingDirectory { get; init; }
    public required ModelChoice Model { get; init; }
    public required string? Effort { get; init; }
    public required string Prompt { get; init; }
    public required IReadOnlyList<string> Output { get; init; }
    public required string? Engine { get; init; }
    public required HolTerminal Terminal { get; init; }
    /// <summary>Null for a session started without Create.</summary>
    public required CreateState? Neo { get; init; }
}

/// <summary>The answer to a message: what was said, and the file changes that wait for the user.</summary>
public sealed record HolSaid
{
    public required IReadOnlyList<string> Output { get; init; }
    public required IReadOnlyList<JsonElement> Changes { get; init; }
    public required CreateState? Neo { get; init; }
}

/// <summary>The part of Create's state the app reads. The server sends much more (its agents, tasks and events).</summary>
public sealed record CreateState
{
    public required CreateLead Lead { get; init; }
    public required CreateBudget Budget { get; init; }
    public required string Belief { get; init; }
    /// <summary>Whether changed files are held back from the next message.</summary>
    public required bool Held { get; init; }
    /// <summary>Whether the next turn's workspace is read-only. Absent until the session has a workflow.</summary>
    public bool PlanOnly { get; init; }
}

public sealed record CreateLead
{
    public required string Engine { get; init; }
    public required string Model { get; init; }
    public required IReadOnlyList<string> Permissions { get; init; }
}

public sealed record CreateBudget
{
    public required double LimitUsd { get; init; }
    public required double UsedUsd { get; init; }
    public required double RemainingUsd { get; init; }
}

/// <summary>The models that were unloaded to free memory, by name.</summary>
public sealed record UnloadedModels
{
    public required IReadOnlyList<string> Unloaded { get; init; }
}

/// <summary>The two Developers (Claude Code and Codex), and the build settings the Workshop shows.</summary>
public sealed record Developers
{
    public required IReadOnlyList<DeveloperEngine> Engines { get; init; }
}

/// <summary>One Developer: whether it can run (Problem is why not), the person's last account
/// check, and the model and effort it runs on for the chat and, in Create, for the HOL Terminal.</summary>
public sealed record DeveloperEngine
{
    public required string Name { get; init; }
    public required string Label { get; init; }
    public required string Vendor { get; init; }
    /// <summary>Whether the engine itself enforces a dollar limit.</summary>
    public required bool CapsCost { get; init; }
    public required string? Problem { get; init; }
    public required string? CheckState { get; init; }
    public required string? CheckMessage { get; init; }
    public required string? CheckedAt { get; init; }
    public required string Model { get; init; }
    public required string ModelLabel { get; init; }
    public required string Effort { get; init; }
    public required IReadOnlyList<DeveloperModel> Models { get; init; }
    public required DeveloperChoice Create { get; init; }
}

public sealed record DeveloperModel
{
    public required string Id { get; init; }
    public required string Label { get; init; }
    public required IReadOnlyList<string> Efforts { get; init; }
}

public sealed record DeveloperChoice
{
    public required string Model { get; init; }
    public required string ModelLabel { get; init; }
    public required string Effort { get; init; }
}

/// <summary>Who Aura is to the person: her name, tone and constraints, and how often they changed.</summary>
public sealed record Persona
{
    public required string Name { get; init; }
    public required string Tone { get; init; }
    public required string Brevity { get; init; }
    public required string Formality { get; init; }
    public required string Backstory { get; init; }
    public required IReadOnlyList<string> Style { get; init; }
    public required IReadOnlyList<string> Constraints { get; init; }
    public required int History { get; init; }
    public required string? Error { get; init; }
}

public sealed record ModelChoice
{
    public required string Provider { get; init; }
    public required string Model { get; init; }
}

public sealed record SleepMode
{
    public required bool Enabled { get; init; }
    public required string Model { get; init; }
}
