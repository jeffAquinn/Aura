using System.Text.Json;
using Aura.Core;

namespace Aura.Client;

/// <summary>One line of the conversation as the app shows it. Kind is "user", "aura", "status" (what
/// Aura is doing, or that a turn was stopped) or "trouble" (a refusal or a failure, in a sentence).</summary>
public sealed record Shown(string Kind, string Text);

/// <summary>The conversation as the Windows app shows it: its lines, the turn in progress and the
/// card that waits. It keeps the rules that span more than one request, which the core can't keep by
/// itself (the Windows client design, 2026-12-26; the numbers are the design's):
/// <list type="bullet">
/// <item>1. One turn at a time. While a turn's stream is open, no message and no answer is sent.</item>
/// <item>2. After an answer to a card, nothing is taken as decided until the server says so. The card
/// stops being answerable the moment its answer is sent, and a card is answerable again only when a
/// stream read whole raised one or the server was asked what waits.</item>
/// <item>3. The card shown is the server's: after asking what waits it is the card the server
/// returned, or none, and never one kept from a stream.</item>
/// <item>4. Allow is offered only where the core says it may be (<see cref="MayAllow"/>).</item>
/// <item>An answer names the card the person was shown. If another card waits by the time the answer
/// is given, nothing is sent: a press on a card that has gone from the screen never answers the next one.</item>
/// <item>5. A card closed without an answer is denied (<see cref="Close"/>).</item>
/// <item>6. A stop names its turn, and after every stopped turn the store asks what waits.</item>
/// <item>9. Nothing is sent a second time by itself, a message and an answer included.</item>
/// <item>10. The only card that can be answered is one this store's own turn raised in a stream read
/// whole, or one the server returned when asked. A card seen anywhere else is never answerable.</item>
/// </list>
/// It has no network of its own: every request goes through the link, built by the core.</summary>
public sealed class ConversationStore(ServerLink link, Requests asks)
{
    private readonly Lock gate = new();
    private readonly List<Shown> lines = [];
    private Card? waiting;
    private bool running;
    private bool unsure;
    private bool replacing;  // a saved chat is being opened or deleted: this conversation is about to be another
    private string? turnId;
    private int reply = -1;  // the line the running turn's reply is growing in
    private int moves;  // goes up whenever a turn begins or the conversation is replaced

    /// <summary>Something the app shows has changed. It may come from any thread.</summary>
    public event Action? Changed;

    public IReadOnlyList<Shown> Lines
    {
        get
        {
            lock (gate)
            {
                return [.. lines];
            }
        }
    }

    /// <summary>A turn's stream is open.</summary>
    public bool Running
    {
        get
        {
            lock (gate)
            {
                return running;
            }
        }
    }

    /// <summary>The card that waits and can be answered now, or none. None while a turn runs, and
    /// none while what waits is not known (<see cref="Unsure"/>).</summary>
    public Card? Waiting
    {
        get
        {
            lock (gate)
            {
                return running || replacing || unsure ? null : waiting;
            }
        }
    }

    /// <summary>What waits is not known: an answer was sent, or a turn did not end as one read whole,
    /// and the server has not been asked since (or could not be). <see cref="AskWhatWaits"/> settles it.</summary>
    public bool Unsure
    {
        get
        {
            lock (gate)
            {
                return unsure;
            }
        }
    }

    /// <summary>Whether Allow may be offered for the card that waits. Deny always may.</summary>
    public bool MayAllow => Waiting is { } card && CardRules.MayAllow(card);

    /// <summary>Show the conversation as the server keeps it, with the card that waits there.</summary>
    public async Task<bool> Load()
    {
        int asked;
        lock (gate)
        {
            if (running || replacing)
            {
                return false;
            }
            asked = moves;
        }
        if (await Ask(asks.Get("/v1/conversation")) is not { } body)
        {
            return false;
        }
        Conversation kept;
        try
        {
            kept = Wire.Read<Conversation>(body);
        }
        catch (JsonException)
        {
            Trouble("The server's conversation couldn't be read.");
            return false;
        }
        bool again;
        lock (gate)
        {
            if (running || replacing || asked != moves)
            {
                return false;  // a turn began meanwhile: its own stream says what is so, and this answer is let go
            }
            again = Put(kept);
        }
        Changed?.Invoke();
        if (again)
        {
            await AskWhatWaits();
        }
        return true;
    }

    /// <summary>The conversation as the server returned it, in place of what was shown. Under the lock.
    /// Returns whether the server must still be asked what waits: it named a card this app couldn't read.</summary>
    private bool Put(Conversation kept)
    {
        moves++;
        lines.Clear();
        lines.AddRange(kept.Messages.Select(message => new Shown(message.Role == "user" ? "user" : "aura", message.Text)));
        if (kept.RecoveryNote is { Length: > 0 } note)
        {
            lines.Add(new Shown("status", note));  // what a restart cut short, in the server's words
        }
        reply = -1;
        waiting = kept.WaitingCard();
        return unsure = kept.AskWhatWaits;
    }

    /// <summary>A saved chat is about to be opened or deleted: from here until <see cref="Release"/> no
    /// turn begins, no card can be answered and nothing else replaces the conversation, so the chat
    /// the server ends up in and the one shown can't come apart (code review, 2026-12-26). False,
    /// with nothing held, while a turn runs.</summary>
    internal bool Hold()
    {
        lock (gate)
        {
            if (running || replacing)
            {
                return false;
            }
            replacing = true;
            moves++;  // an answer about the conversation as it was is let go
        }
        try
        {
            Changed?.Invoke();
        }
        catch
        {
            // A listener that throws here is outside the caller's own care for the hold: it is given up, or
            // the store would refuse everything from now on (the re-check of 2026-12-26).
            lock (gate)
            {
                replacing = false;
            }
            throw;
        }
        return true;
    }

    /// <summary>The end of a <see cref="Hold"/>: with the conversation the server returned, which is
    /// shown, or with none, which leaves what was shown. Returns whether the server must still be
    /// asked what waits.</summary>
    internal bool Release(Conversation? kept)
    {
        bool again;
        lock (gate)
        {
            replacing = false;
            again = kept is not null && Put(kept);
        }
        Changed?.Invoke();
        return again;
    }

    /// <summary>The server may be in another conversation than the one shown (a chat was opened or
    /// deleted and its answer was lost or unreadable): no card is answerable until the conversation
    /// has been read again, or the server has said what waits.</summary>
    internal async Task Reload()
    {
        lock (gate)
        {
            if (running || replacing)
            {
                return;  // the turn's own end settles it
            }
            unsure = true;
        }
        Changed?.Invoke();
        await Load();
    }

    /// <summary>Send a message and read its turn. False when it was not sent: a turn is running.</summary>
    public Task<bool> Say(string text) => Turn(() => asks.Chat(text), text, answered: false);

    /// <summary>Allow every action of the card that was shown. False, with nothing sent, when that card
    /// is not the one that waits now, or when Allow may not be offered for it.</summary>
    public Task<bool> Allow(Card shown) => Answer(shown, card => CardRules.Allow(card));

    public Task<bool> Deny(Card shown) => Answer(shown, card => CardRules.Deny(card));

    /// <summary>One decision for each action of the card that was shown.</summary>
    public Task<bool> Answer(Card shown, IReadOnlyList<bool> decisions) => Answer(shown, card => CardRules.Answer(card, decisions));

    /// <summary>The card was closed without an answer (its window, or the app): that is a Deny. Nothing
    /// is ever allowed by default, by a timeout or by a window closing.</summary>
    public Task<bool> Close(Card shown) => Answer(shown, card => CardRules.WhenNoneIsGiven(card));

    private Task<bool> Answer(Card shown, Func<Card, CardAnswer> decide) => Turn(() =>
    {
        // Under the store's lock: the card that waits now is the one answered, and only if it is the
        // one the person was shown. The answer is built from the store's own card, never from the caller's.
        var card = running || replacing || unsure ? null : waiting;
        return card is null || card.ApprovalId != shown.ApprovalId ? null : asks.Answer(decide(card));
    }, said: null, answered: true);

    /// <summary>Stop the turn that runs, by its id. Its stream goes on to its own end, which says it was
    /// stopped, and the store then asks what waits. False when there is no turn to name yet.</summary>
    public async Task<bool> Stop()
    {
        string? id;
        lock (gate)
        {
            id = running ? turnId : null;
        }
        if (id is null)
        {
            return false;
        }
        try
        {
            return (await link.Send(asks.Stop(id))).Succeeded;
        }
        catch (LinkException)
        {
            return false;
        }
    }

    /// <summary>Ask the server what waits, and show its answer: its card, or none. Until this has
    /// been read after an answer or a turn that did not end whole, no card can be answered.</summary>
    public async Task<bool> AskWhatWaits()
    {
        int asked;
        lock (gate)
        {
            if (running || replacing)
            {
                return false;
            }
            asked = moves;
        }
        if (await Ask(asks.WhatWaits()) is not { } body)
        {
            return false;
        }
        Card? held;
        try
        {
            held = Wire.Read<Waiting>(body).Pending;
        }
        catch (JsonException)
        {
            lock (gate)
            {
                if (!running && !replacing && asked == moves)
                {
                    waiting = null;  // the server has just said that something else waits: an older card is not shown on
                    unsure = true;
                }
            }
            Trouble("The server holds a request this app can't read. It can't be answered from here.");
            return false;
        }
        lock (gate)
        {
            if (running || replacing || asked != moves)
            {
                return false;  // a turn began meanwhile: this answer is of a conversation that has moved on
            }
            waiting = held;
            unsure = false;
        }
        Changed?.Invoke();
        return true;
    }

    /// <summary>One turn: a request that starts one, read to its end. `build` runs under the lock, so
    /// what it reads of the store is what holds when the turn begins; null means there is nothing to send.</summary>
    private async Task<bool> Turn(Func<Request?> build, string? said, bool answered)
    {
        Request? request;
        try
        {
            lock (gate)
            {
                if (running || replacing)
                {
                    return false;
                }
                request = build();
                if (request is null)
                {
                    return false;
                }
                running = true;
                moves++;
                turnId = null;
                reply = -1;
                if (answered)
                {
                    waiting = null;  // answered: it can't be answered again
                    unsure = true;  // and nothing is decided until the server says so
                }
                if (said is not null)
                {
                    lines.Add(new Shown("user", said));
                }
            }
        }
        catch (Exception refusal) when (refusal is PlanNotShownException or NoCardIdException or ArgumentException)
        {
            Trouble(refusal.Message);  // the core would not build it: nothing was sent, by any other way either
            return false;
        }
        TurnResult? result = null;
        string? trouble = null;
        try
        {
            Changed?.Invoke();
            result = await link.Run(request, Take);
        }
        catch (LinkException fault)
        {
            trouble = fault.Message;  // whether the server took it is not known, and it is not sent again
        }
        catch
        {
            // Anything else is not the link's (a listener of Changed that threw, most likely). The turn is
            // over all the same: left as running, the store would send nothing again and show no card until
            // the app was started again. What waits is not known, and whoever called gets the error.
            lock (gate)
            {
                running = false;
                turnId = null;
                unsure = true;
            }
            throw;
        }
        var after = AfterStream.AskWhatWaits;
        if (result?.Refused is { } refused)
        {
            trouble = Refusal.Read(refused.Status, refused.Body).Sentence;
        }
        else if (result is not null)
        {
            after = CardRules.AfterTheStream(result.End);
        }
        lock (gate)
        {
            running = false;
            turnId = null;
            waiting = after == AfterStream.ShowTheCard ? result!.End!.Cards[0] : after == AfterStream.NothingWaits ? null : waiting;
            unsure = after == AfterStream.AskWhatWaits;
            if (trouble is not null)
            {
                lines.Add(new Shown("trouble", trouble));
            }
        }
        Changed?.Invoke();
        if (after == AfterStream.AskWhatWaits)
        {
            await AskWhatWaits();
        }
        return result?.End is not null;
    }

    private void Take(TurnEvent one)
    {
        lock (gate)
        {
            switch (one)
            {
                case Thinking thinking:
                    turnId = thinking.TurnId;
                    return;
                case ReplyText text when reply >= 0:
                    lines[reply] = lines[reply] with { Text = lines[reply].Text + text.Text };
                    break;
                case ReplyText text:
                    lines.Add(new Shown("aura", text.Text));
                    reply = lines.Count - 1;
                    break;
                case StatusLine status:
                    lines.Add(new Shown("status", status.Text));
                    reply = -1;
                    break;
                case TurnFailed failed:
                    lines.Add(new Shown("trouble", failed.Message));
                    break;
                case TurnStopped:
                    lines.Add(new Shown("status", "Stopped."));
                    reply = -1;  // what the server says after a stop is a reply of its own (chat-stopped-said), not more of the one cut short
                    break;
                default:
                    return;  // a card is shown when the stream has ended whole, and not before
            }
        }
        Changed?.Invoke();
    }

    /// <summary>A request with a JSON answer. The body where the server said yes; otherwise a line of
    /// trouble, and null.</summary>
    private async Task<string?> Ask(Request request)
    {
        try
        {
            var answer = await link.Send(request);
            if (answer.Succeeded)
            {
                return answer.Body;
            }
            Trouble(Refusal.Read(answer.Status, answer.Body).Sentence);
        }
        catch (LinkException fault)
        {
            Trouble(fault.Message);
        }
        return null;
    }

    internal void Trouble(string sentence)
    {
        lock (gate)
        {
            lines.Add(new Shown("trouble", sentence));
        }
        Changed?.Invoke();
    }
}
