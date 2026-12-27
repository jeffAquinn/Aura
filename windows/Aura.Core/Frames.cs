using System.Buffers;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace Aura.Core;

/// <summary>One frame on the pipe the app holds: its kind and its JSON.</summary>
public sealed record Frame(string Kind, JsonElement Payload);

/// <summary>The lines the server and the app exchange on the app's pipe, beside the token and the
/// ready line (the Windows design, section 5; contract/pipe/v1.json holds both ends to the same
/// lines). A frame is one line: `AURA_FRAME kind bytes json`. The count is of the JSON's bytes and
/// the JSON is ASCII, so a value can't bring a line break or a second frame with it. Any line that
/// isn't a whole frame of a known kind is nothing: the ready line and a stray line can't be read
/// as one.</summary>
public static class Frames
{
    public const string Ask = "ask";
    public const string Answer = "answer";

    /// <summary>The most a frame's JSON may be, in bytes: the server's own number.</summary>
    public const int MaxBytes = 65_536;

    private const string Prefix = "AURA_FRAME";

    /// <summary>The frame a line is, without its line break, or nothing for any other line.</summary>
    public static Frame? Read(string line)
    {
        var parts = line.Split(' ', 4);
        if (parts.Length != 4 || parts[0] != Prefix || parts[1] is not (Ask or Answer)
            || parts[2].Length is < 1 or > 6 || !parts[2].All(char.IsAsciiDigit) || !Ascii.IsValid(parts[3]))
        {
            return null;
        }
        var count = int.Parse(parts[2]);
        if (count != parts[3].Length || count > MaxBytes)
        {
            return null;
        }
        try
        {
            using var read = JsonDocument.Parse(parts[3]);
            return read.RootElement.ValueKind == JsonValueKind.Object ? new Frame(parts[1], read.RootElement.Clone()) : null;
        }
        catch (JsonException)
        {
            return null;
        }
    }

    /// <summary>A frame's line, without its line break. The JSON is written with everything but
    /// plain ASCII escaped. Throws where it would be over the limit.</summary>
    public static string Write(string kind, Action<Utf8JsonWriter> payload)
    {
        if (kind is not (Ask or Answer))
        {
            throw new ArgumentException("That isn't a kind of frame.", nameof(kind));
        }
        var buffer = new ArrayBufferWriter<byte>();
        using (var writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            payload(writer);
            writer.WriteEndObject();
        }
        var json = Encoding.ASCII.GetString(buffer.WrittenSpan);
        if (!Ascii.IsValid(buffer.WrittenSpan) || json.Length > MaxBytes)
        {
            throw new ArgumentException("That is too large for a frame.", nameof(payload));
        }
        return $"{Prefix} {kind} {json.Length} {json}";
    }
}

/// <summary>A key the person pastes under Keys, with the shape the server holds it to.</summary>
public sealed record SettableKey(string Name, string Label, string Prefix, int MinLength)
{
    /// <summary>The value as it would be kept, or why it can't be: the server's own check
    /// (secrets.py, spec_check), made here because on Windows a key never travels a route.</summary>
    public (string? Value, string? Why) Checked(string pasted)
    {
        var value = pasted.Trim();
        var what = Label.Split(" (")[0];
        return !value.StartsWith(Prefix, StringComparison.Ordinal) || value.Length < MinLength || value.Any(char.IsWhiteSpace) || value.Length > 4096
            ? (null, $"That doesn't look like {("aeiou".Contains(char.ToLowerInvariant(what[0])) ? "an" : "a")} {what} (it should start with '{Prefix}').")
            : (value, null);
    }
}

/// <summary>The names the app keeps a secret under: Aura's own, and no others (contract/pipe/v1.json,
/// which the server's tests hold to its own list). The app answers for nothing else, so the pipe is
/// never a way to an arbitrary entry of Credential Manager.</summary>
public static partial class SecretNames
{
    public static readonly IReadOnlySet<string> Known = new HashSet<string>(StringComparer.Ordinal)
    {
        "anthropic_api_key", "claude_oauth_token", "discord_bot_token", "discord_profile", "google_client_id", "google_client_secret",
        "google_tokens", "slack_app", "slack_app_refresh", "slack_app_rotation", "slack_app_token", "slack_bot", "slack_bot_token",
        "slack_client_id", "slack_client_secret", "slack_tokens", "tavily_api_key",
    };

    /// <summary>The keys the first Windows release asks the person for, under Keys.</summary>
    public static readonly IReadOnlyList<SettableKey> Settable =
    [
        new("claude_oauth_token", "Claude sign-in token (Claude Code, your Claude plan)", "sk-ant-oat", 40),
        new("anthropic_api_key", "Anthropic API key (Aura cloud models)", "sk-ant-", 20),
        new("tavily_api_key", "Tavily API key (web search)", "tvly-", 20),
    ];

    /// <summary>A custom server's token: `conn.id.token`, the server's own pattern.</summary>
    public const string ConnectionTokenPattern = @"conn\.([a-z][a-z0-9]{0,15})\.token";

    [GeneratedRegex("^(?:" + ConnectionTokenPattern + @")\z", RegexOptions.CultureInvariant)]  // \z: `$` would let a line break by
    private static partial Regex ConnectionToken();

    public static bool IsAuras(string name) => Known.Contains(name) || ConnectionToken().IsMatch(name);
}

/// <summary>Where the app keeps Aura's secrets: Credential Manager on Windows.</summary>
public interface ISecretStore
{
    /// <summary>The value kept under a name, or nothing where none is.</summary>
    string? Get(string name);

    void Set(string name, string value);

    /// <summary>Whether there was one to delete.</summary>
    bool Delete(string name);
}

/// <summary>The app's answer to what the server asks on the pipe: get, set or delete of one of
/// Aura's own names. Anything else gets no answer or a refusal, and a refusal says nothing of why:
/// the server fails closed either way.</summary>
public static class SecretDesk
{
    /// <summary>The answer's line for a line the server wrote, or nothing where the line is not an
    /// ask the app can answer (no frame, not an ask, no id): those are ignored.</summary>
    public static string? Answer(string line, ISecretStore store)
    {
        if (Frames.Read(line) is not { Kind: Frames.Ask, Payload: var ask }
            || Text(ask, "id") is not { Length: >= 1 and <= 64 } id || !id.All(char.IsAsciiLetterOrDigit))
        {
            return null;
        }
        var refused = Frames.Write(Frames.Answer, writer =>
        {
            writer.WriteString("id", id);
            writer.WriteBoolean("ok", false);
        });
        if (Text(ask, "name") is not { } name || !SecretNames.IsAuras(name))
        {
            return refused;
        }
        try
        {
            switch (Text(ask, "op"))
            {
                case "get":
                    var value = store.Get(name);
                    return Frames.Write(Frames.Answer, writer =>
                    {
                        writer.WriteString("id", id);
                        writer.WriteBoolean("ok", true);
                        if (value is null)
                        {
                            writer.WriteNull("value");
                        }
                        else
                        {
                            writer.WriteString("value", value);
                        }
                    });
                case "set" when Text(ask, "value") is { Length: > 0 } kept:
                    store.Set(name, kept);
                    return Frames.Write(Frames.Answer, writer =>
                    {
                        writer.WriteString("id", id);
                        writer.WriteBoolean("ok", true);
                    });
                case "delete":
                    var found = store.Delete(name);
                    return Frames.Write(Frames.Answer, writer =>
                    {
                        writer.WriteString("id", id);
                        writer.WriteBoolean("ok", true);
                        writer.WriteBoolean("found", found);
                    });
                default:
                    return refused;
            }
        }
        catch (Exception fault) when (fault is not OutOfMemoryException)
        {
            return refused;  // the store couldn't do it, or the answer was too large for a frame
        }
    }

    private static string? Text(JsonElement ask, string name) =>
        ask.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;
}
