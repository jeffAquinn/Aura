using System.Text;
using System.Text.Json;

namespace Aura.Core;

/// <summary>One event of a turn's stream (contract/v1/: chat-turn, chat-failed, chat-stopped, chat-stopped-said,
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

/// <summary>Cuts a turn's raw stream into its lines. The server ends every line with a line feed and
/// with nothing else. Some readers take other characters for the end of a line (U+2028, U+2029,
/// U+0085). The server wrote those into a line's JSON as they are until 2026-12-26 and writes them
/// escaped since (`sse` in server.py); a carriage return ends no line. .NET's own ways of reading
/// lines cut at some of those, which would cut one event in two (Aura's review, 2026-12-25). So the library does the cutting itself, on the bytes as they come, however
/// they were cut up on the way: a line feed is one byte and is part of no other character, so a
/// character that arrives in two pieces is whole again by the time its line is read. A line may be
/// only so long: one that goes on past that is not kept, so a stream with no line feed in it can't
/// fill the app's memory (code review, 2026-12-26).</summary>
public sealed class StreamLines(int longest = StreamLines.Longest)
{
    /// <summary>The longest line taken, in bytes, unless another limit is given. The longest lines
    /// the server writes are cards that carry a file's content.</summary>
    public const int Longest = 16 * 1024 * 1024;

    private static readonly UTF8Encoding Text = new(encoderShouldEmitUTF8Identifier: false, throwOnInvalidBytes: true);
    private readonly int longest = longest > 0 ? longest : throw new ArgumentOutOfRangeException(nameof(longest), "A line may be at least one byte long.");
    private readonly List<byte> line = [];
    private bool over;

    /// <summary>Takes the next bytes. Returns the lines they complete, each without its line feed. A
    /// line that can't be read comes back as null: one whose bytes are not text, for which nothing
    /// is made up, and one longer than the limit, of which nothing is kept.</summary>
    public IReadOnlyList<string?> Take(ReadOnlySpan<byte> bytes)
    {
        var lines = new List<string?>();
        foreach (var one in bytes)
        {
            if (one == (byte)'\n')
            {
                lines.Add(over ? null : Read());
                line.Clear();
                over = false;
            }
            else if (!over && line.Count < longest)
            {
                line.Add(one);
            }
            else if (!over)
            {
                over = true;  // too long: what there is of it is let go, and the rest is passed over to its end
                line.Clear();
            }
        }
        return lines;
    }

    /// <summary>Whether the stream stopped inside a line.</summary>
    public bool Unfinished => over || line.Count > 0;

    private string? Read()
    {
        try
        {
            return Text.GetString([.. line]);
        }
        catch (DecoderFallbackException)
        {
            return null;
        }
    }
}

/// <summary>Reads one turn's stream from its first byte to wherever it stops, and says how it ended.
/// The app hands it the stream as it comes (<see cref="Take"/>), and asks for <see cref="End"/> when
/// the connection closes, however it closed. An event that can't be read doesn't stop the reading:
/// it comes back as <see cref="Unreadable"/>, and the end says the stream was not whole.</summary>
public sealed class TurnReader(int longestLine = StreamLines.Longest)
{
    private readonly EventStreamParser parser = new();
    private readonly StreamLines lines = new(longestLine);
    private readonly List<Card> cards = [];
    private bool done;
    private bool failed;
    private bool stopped;
    private bool broken;

    /// <summary>Takes the next bytes of the stream, as the connection gave them. Returns the events
    /// they complete. This is the only way in: the lines are cut here, at line feeds alone, so no
    /// reader's own idea of a line can cut an event in two or make one up.</summary>
    public IReadOnlyList<TurnEvent> Take(ReadOnlySpan<byte> bytes)
    {
        var events = new List<TurnEvent>();
        try
        {
            foreach (var text in lines.Take(bytes))
            {
                if ((text is null ? NotRead() : Feed(text)) is { } read)
                {
                    events.Add(read);
                }
            }
        }
        catch
        {
            broken = true;  // whatever it was, part of the stream is lost: an app that reads on still ends at "ask"
            throw;
        }
        return events;
    }

    private Unreadable NotRead()
    {
        parser.Drop();
        broken = true;
        return new Unreadable("A line of the stream is not text, or is longer than a line may be.");
    }

    /// <summary>Takes the next line, without its line ending. Returns an event when the line ends one.</summary>
    private TurnEvent? Feed(string line)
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
    public StreamEnd End() => new(done && !broken && !parser.Unfinished && !lines.Unfinished, failed, stopped, [.. cards]);
}

/// <summary>Reads a turn's event stream a line at a time. An event is one `event:` line and one
/// `data:` line, ended by an empty line. A line that begins with a colon is a comment, which the
/// server sends to keep the connection open, and is passed over.</summary>
internal sealed class EventStreamParser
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

    /// <summary>Drops the event in hand: a line of it couldn't be read at all.</summary>
    internal void Drop() => (name, data) = (null, null);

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
