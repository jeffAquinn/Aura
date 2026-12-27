using System.Text.Json;
using Aura.Core;

namespace Aura.Client;

/// <summary>The saved chats as the Windows app shows them: the list, one chat's messages, and opening,
/// archiving and deleting one. It keeps rule 7 of the client design: an id the core won't write into
/// a request is shown as a refusal, and is not sent some other way. Opening or deleting a chat
/// changes the conversation, so those two hold the conversation's store while they are asked and
/// hand it the server's answer, and neither is asked for while a turn runs there.</summary>
public sealed class ChatsStore(ServerLink link, Requests asks, ConversationStore conversation)
{
    private readonly Lock gate = new();
    private IReadOnlyList<SavedChat> chats = [];
    private string? current;
    private bool lost;  // the last request got no answer: whether the server acted on it is not known

    public event Action? Changed;

    /// <summary>The saved chats, newest first, as the server last listed them.</summary>
    public IReadOnlyList<SavedChat> Chats
    {
        get
        {
            lock (gate)
            {
                return chats;
            }
        }
    }

    /// <summary>The id of the chat that is the conversation now.</summary>
    public string? Current
    {
        get
        {
            lock (gate)
            {
                return current;
            }
        }
    }

    /// <summary>The trouble the last request met, in a sentence, or none.</summary>
    public string? Trouble { get; private set; }

    public async Task<bool> Load() => Listed(await Ask(() => asks.Get("/v1/chats")));

    /// <summary>A saved chat's messages, read without opening it. None when it could not be read.</summary>
    public async Task<IReadOnlyList<Message>?> Messages(string id)
    {
        if (await Ask(() => asks.ChatMessages(id)) is not { } body)
        {
            return null;
        }
        try
        {
            return Wire.Read<ChatMessages>(body).Messages;
        }
        catch (JsonException)
        {
            return Fail<IReadOnlyList<Message>>("The server's answer couldn't be read.");
        }
    }

    /// <summary>Archive a saved chat, or bring it back.</summary>
    public async Task<bool> Archive(string id, bool archived) => Listed(await Ask(() => asks.ArchiveChat(id, archived)));

    /// <summary>Start a new conversation; the one being left is saved by the server first. The
    /// server answers with a status alone, so the conversation is read from it afterwards, and no
    /// card is answerable until it has been. The conversation's store is held while it is asked, as
    /// for opening a chat. Where the request got no answer the server may have started one all the
    /// same, and the conversation is read again just so.</summary>
    public async Task<bool> New()
    {
        if (!conversation.Hold())
        {
            return No("Aura is answering. Wait for the turn to end, or stop it, first.");
        }
        string? body;
        bool unknown;
        try
        {
            body = await Ask(() => asks.NewConversation());
            unknown = body is null && lost;
        }
        finally
        {
            conversation.Release(null);
        }
        if (body is null && !unknown)
        {
            // The server refused, in its own words: nothing changed (see Replace).
            if (conversation.Unsure)
            {
                await conversation.AskWhatWaits();
            }
            return false;
        }
        var said = Trouble;
        Forget();
        await conversation.Reload();
        if (body is null)
        {
            Trouble = said;
            Changed?.Invoke();
            return false;
        }
        if (!await Load())
        {
            Forget();
        }
        return true;
    }

    /// <summary>Make a saved chat the conversation again.</summary>
    public Task<bool> Open(string id) => Replace(() => asks.OpenChat(id));

    /// <summary>Delete a saved chat. Deleting the one that is open starts a new conversation, which
    /// takes its place here; deleting any other leaves the conversation as it is shown. The server
    /// answers both with a conversation, and for a chat that isn't open that answer is a shortened
    /// view of the open one, which must not replace it (code review, 2026-12-26).</summary>
    public async Task<bool> Delete(string id)
    {
        if (Current is null && !await Load())
        {
            return false;  // which chat is open is not known, so what a delete would do to the conversation isn't either
        }
        if (id == Current)
        {
            return await Replace(() => asks.DeleteChat(id));
        }
        var open = Current;
        if (await Ask(() => asks.DeleteChat(id)) is null)
        {
            return false;
        }
        // The chat that is open may have changed since the list was read (it was opened on the Mac, or
        // the deleted chat was the open one after all, and the server began a new conversation): the
        // list says so, and the conversation is then read again (Aura's review, 2026-12-26).
        if (!await Load() || Current != open)
        {
            Forget();
            await conversation.Reload();
            await Load();
        }
        return true;
    }

    /// <summary>A request whose answer is the conversation the server is in afterwards. The
    /// conversation's store is held from before the request until its answer is in place, so no
    /// message and no answer to a card can go out in between. Where the request got no answer, or
    /// one that can't be read, the server may have switched all the same: the conversation is read
    /// again, and no card is answerable until it has been.</summary>
    private async Task<bool> Replace(Func<Request> build)
    {
        if (!conversation.Hold())
        {
            return No("Aura is answering. Wait for the turn to end, or stop it, first.");
        }
        Conversation? kept = null;
        var unknown = false;
        var again = false;
        try
        {
            if (await Ask(build) is not { } body)
            {
                unknown = lost;
            }
            else
            {
                try
                {
                    kept = Wire.Read<Conversation>(body);
                }
                catch (JsonException)
                {
                    unknown = true;
                    No("The server's answer couldn't be read.");
                }
            }
        }
        finally
        {
            again = conversation.Release(kept);
        }
        if (unknown)
        {
            var said = Trouble;
            Forget();  // which chat is open is not known now: the list is read before the next delete
            await conversation.Reload();
            Trouble = said;
            Changed?.Invoke();
            return false;
        }
        if (kept is null)
        {
            // The server refused, in its own words: nothing changed. The hold let go of any answer about
            // what waits that was on its way, so if that was still owed it is asked for again.
            if (conversation.Unsure)
            {
                await conversation.AskWhatWaits();
            }
            return false;
        }
        if (again)
        {
            await conversation.AskWhatWaits();
        }
        if (!await Load())  // the list, and which chat is open, as they are now
        {
            Forget();
        }
        return true;
    }

    private void Forget()
    {
        lock (gate)
        {
            current = null;
        }
    }

    private bool Listed(string? body)
    {
        if (body is null)
        {
            return false;
        }
        SavedChats listed;
        try
        {
            listed = Wire.Read<SavedChats>(body);
        }
        catch (JsonException)
        {
            return No("The server's list of chats couldn't be read.");
        }
        lock (gate)
        {
            (chats, current) = (listed.Chats, listed.Current);
        }
        Changed?.Invoke();
        return true;
    }

    /// <summary>One request with a JSON answer. `build` may refuse: an id that is no id is no request.</summary>
    private async Task<string?> Ask(Func<Request> build)
    {
        Trouble = null;
        lost = false;
        try
        {
            var answer = await link.Send(build());
            return answer.Succeeded ? answer.Body : Fail<string>(Refusal.Read(answer.Status, answer.Body).Sentence);
        }
        catch (ArgumentException refusal)
        {
            return Fail<string>(refusal.Message);  // the core would not write it into a request: nothing was sent
        }
        catch (LinkException fault)
        {
            lost = fault.Fault != LinkFault.Refused;
            return Fail<string>(fault.Message);
        }
    }

    private bool No(string sentence) => Fail<string>(sentence) is not null;

    private T? Fail<T>(string sentence) where T : class
    {
        Trouble = sentence;
        Changed?.Invoke();
        return null;
    }
}
