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
