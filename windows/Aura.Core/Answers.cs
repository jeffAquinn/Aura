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
