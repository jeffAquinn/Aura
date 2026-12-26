using System.Text.Json;

namespace Aura.Core;

/// <summary>One event of a turn's stream (contract/v1/: chat-turn, chat-failed, chat-stopped,
/// approval-card, approval-denied, approval-allowed, plan-card, plan-step-card).</summary>
public abstract record TurnEvent;

/// <summary>The model that answers this turn.</summary>
public sealed record ModelNamed(string Provider, string Model) : TurnEvent;

/// <summary>The turn has begun, under this id.</summary>
public sealed record Thinking(string TurnId) : TurnEvent;

/// <summary>What Aura is doing now, in words.</summary>
public sealed record StatusLine(string Text) : TurnEvent;

/// <summary>A piece of the reply. A reply arrives in any number of pieces.</summary>
public sealed record ReplyText(string Text) : TurnEvent;

/// <summary>The turn stops at a card. Nothing has run; the stream ends, and the turn goes on only
/// when the card is answered.</summary>
public sealed record CardRaised(Card Card) : TurnEvent;

/// <summary>The turn failed, and this is why, in words for the person (contract/v1/: chat-failed).
/// The stream still ends with <see cref="Done"/>.</summary>
public sealed record TurnFailed(string Message) : TurnEvent;

/// <summary>The turn was stopped (contract/v1/: chat-stopped). Partial: something had already run
/// or been said.</summary>
public sealed record TurnStopped(bool Partial = false) : TurnEvent;

/// <summary>The stream's end.</summary>
public sealed record Done : TurnEvent;

/// <summary>An event this app has no type for, kept as it came. The app passes over it; the
/// contract's own examples hold none.</summary>
public sealed record Unknown(string Name, string Data) : TurnEvent;

/// <summary>An event that couldn't be read: a line that is none of the stream's, or data its type
/// can't take. It may have been a card, so a stream that held one is never taken as whole
/// (<see cref="CardRules.AfterTheStream"/>). Only <see cref="TurnReader"/> gives one. Why is one of
/// the library's own sentences, and never text from the stream.</summary>
public sealed record Unreadable(string Why) : TurnEvent;

/// <summary>Reads one turn's stream from its first line to wherever it stops, and says how it ended.
/// The app feeds it every line as it comes, and asks for <see cref="End"/> when the connection
/// closes, however it closed. An event that can't be read doesn't stop the reading: it comes back
/// as <see cref="Unreadable"/>, and the end says the stream was not whole.</summary>
public sealed class TurnReader
{
    private readonly EventStreamParser parser = new();
    private readonly List<Card> cards = [];
    private bool done;
    private bool failed;
    private bool stopped;
    private bool broken;

    /// <summary>Takes the next line, without its line ending. Returns an event when the line ends one.</summary>
    public TurnEvent? Feed(string line)
    {
        TurnEvent? read;
        try
        {
            read = parser.Feed(line);
        }
        catch (FormatException error)
        {
            broken = true;
            return new Unreadable(error.Message);
        }
        catch (JsonException)
        {
            broken = true;
            return new Unreadable("An event's data is not what its kind of event holds.");
        }
        catch
        {
            broken = true;  // whatever it was, the event is lost: a caller that reads on still ends at "ask"
            throw;
        }
        if (read is null)
        {
            return null;
        }
        if (done)
        {
            broken = true;  // nothing follows the stream's end
        }
        switch (read)
        {
            case Done:
                done = true;
                break;
            case CardRaised raised:
                cards.Add(raised.Card);
                break;
            case TurnFailed:
                failed = true;
                break;
            case TurnStopped:
                stopped = true;
                break;
        }
        return read;
    }

    /// <summary>How the stream ended, from what was fed so far. Asked before `done`, or in the middle
    /// of an event, it says the stream was not whole.</summary>
    public StreamEnd End() => new(done && !broken && !parser.Unfinished, failed, stopped, [.. cards]);
}

/// <summary>Reads a turn's event stream a line at a time. An event is one `event:` line and one
/// `data:` line, ended by an empty line. A line that begins with a colon is a comment, which the
/// server sends to keep the connection open, and is passed over.</summary>
public sealed class EventStreamParser
{
    private string? name;
    private string? data;

    /// <summary>Takes the next line, without its line ending. Returns an event when the line ends one.</summary>
    public TurnEvent? Feed(string line)
    {
        // The server ends its lines with a line feed alone. A reader that splits on line feeds and is
        // handed lines ending in a carriage return as well must not lose every event to that.
        if (line.EndsWith('\r'))
        {
            line = line[..^1];
        }
        if (line.StartsWith(':'))
        {
            return null;
        }
        if (line.Length == 0)
        {
            if (name is null && data is null)
            {
                return null;  // the end of a comment, or a second empty line
            }
            // The event is taken out before it is read: one that can't be read is an error for that
            // event, and the next one is read as if it had never come.
            var (kind, body) = (name, data);
            (name, data) = (null, null);
            if (kind is null || body is null)
            {
                throw new FormatException("An event is one event line and one data line.");
            }
            return Read(kind, body);
        }
        if (line.StartsWith("event:", StringComparison.Ordinal))
        {
            name = name is null ? line["event:".Length..].Trim() : throw Broken("An event has one event line.");
            return null;
        }
        if (line.StartsWith("data:", StringComparison.Ordinal))
        {
            data = data is null ? line["data:".Length..].TrimStart() : throw Broken("An event has one data line.");
            return null;
        }
        throw Broken("A line of the stream is an event line, a data line, a comment or empty.");
    }

    /// <summary>The event in hand is dropped with the error, so the parser starts clean at the next line.</summary>
    private FormatException Broken(string why)
    {
        (name, data) = (null, null);
        return new FormatException(why);
    }

    /// <summary>Whether the stream stopped in the middle of an event.</summary>
    public bool Unfinished => name is not null || data is not null;

    private static TurnEvent Read(string name, string data) => name switch
    {
        "model" => Wire.Read<ModelNamed>(data),
        "thinking" => Wire.Read<Thinking>(data),
        "status" => Wire.Read<StatusLine>(data),
        "text" => Wire.Read<ReplyText>(data),
        "approval" => new CardRaised(Wire.Read<Card>(data)),
        "error" => Wire.Read<TurnFailed>(data),
        "stopped" => Wire.Read<TurnStopped>(data),
        "done" => Parsed(data) is { ValueKind: JsonValueKind.Object } ? new Done() : throw new FormatException("The stream's end carries an object."),
        _ => new Unknown(name, data),
    };

    private static JsonElement Parsed(string data)
    {
        using var parsed = JsonDocument.Parse(data);
        return parsed.RootElement.Clone();
    }
}
