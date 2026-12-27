using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Aura.Client;

namespace Aura.Core.Tests;

/// <summary>A store of secrets in memory, standing in for the app's: what was asked of it is kept.</summary>
internal sealed class MemorySecrets : ISecretStore
{
    public Dictionary<string, string> Kept { get; } = new(StringComparer.Ordinal);
    public List<string> Asked { get; } = [];
    public bool Broken { get; set; }

    public string? Get(string name) => Note("get", name) ? Kept.GetValueOrDefault(name) : null;

    public void Set(string name, string value)
    {
        Note("set", name);
        Kept[name] = value;
    }

    public bool Delete(string name) => Note("delete", name) && Kept.Remove(name);

    private bool Note(string op, string name)
    {
        Asked.Add($"{op} {name}");
        return !Broken ? true : throw new InvalidOperationException("the store is locked");
    }
}

/// <summary>Aura's keys on the app's side of its pipe (the Windows design, section 5): the frames,
/// the names the app answers for, and the store that keeps a value whole in entries as small as
/// Credential Manager's. The frames and the names are held to contract/pipe/v1.json, which the
/// server's own tests read too (tests/test_app_pipe.py). No value here is a key.</summary>
[TestClass]
public sealed class PipeTests
{
    private static readonly JsonElement Recorded = JsonDocument.Parse(File.ReadAllText(Path.Combine(Contract.Folder, "..", "pipe", "v1.json"))).RootElement;

    private sealed class SmallEntries(int entryBytes) : IEntries
    {
        public SortedDictionary<string, byte[]> Held { get; } = new(StringComparer.Ordinal);
        public int EntryBytes => entryBytes;
        public byte[]? Read(string target) => Held.TryGetValue(target, out var blob) ? [.. blob] : null;

        public void Write(string target, byte[] blob) =>
            Held[target] = blob.Length <= entryBytes ? [.. blob] : throw new ArgumentException("more than one entry holds");

        public bool Delete(string target) => Held.Remove(target);
    }

    private static bool Same(JsonElement one, JsonElement other) => JsonNode.DeepEquals(JsonNode.Parse(one.GetRawText()), JsonNode.Parse(other.GetRawText()));

    [TestMethod]
    public void AFrameIsReadAsTheServerWritesItAndNothingElseIsOne()
    {
        var frames = Recorded.GetProperty("frames").EnumerateArray().ToList();
        Assert.IsTrue(frames.Count > 0);
        foreach (var example in frames)
        {
            var line = example.GetProperty("line").GetString()!;
            var read = Frames.Read(line);
            Assert.IsNotNull(read, line);
            Assert.AreEqual(example.GetProperty("kind").GetString(), read.Kind);
            Assert.IsTrue(Same(example.GetProperty("payload"), read.Payload), line);
        }
        foreach (var line in Recorded.GetProperty("not_frames").EnumerateArray().Select(line => line.GetString()!))
        {
            Assert.IsNull(Frames.Read(line), line);
        }
        Assert.IsNull(Frames.Read("AURA_FRAME ask 9 {\"a\":\"é\"}"), "the JSON is ASCII: anything else is escaped by the writer");
        Assert.AreEqual(Frames.MaxBytes, Recorded.GetProperty("max_frame_bytes").GetInt32());
        Assert.ThrowsExactly<ArgumentException>(() => Frames.Write("note", _ => { }));
        Assert.ThrowsExactly<ArgumentException>(() => Frames.Write(Frames.Answer, writer => writer.WriteString("value", new string('x', Frames.MaxBytes))));
        // What the app writes is one line of plain ASCII, whatever the value holds.
        var odd = Frames.Write(Frames.Answer, writer => writer.WriteString("value", "a\nAURA_FRAME ask 2 {}\r\n\u00e9\u2028\"<+"));
        Assert.IsTrue(Ascii.IsValid(odd) && !odd.Contains('\n') && !odd.Contains('\r'), odd);
        Assert.AreEqual("a\nAURA_FRAME ask 2 {}\r\n\u00e9\u2028\"<+", Frames.Read(odd)!.Payload.GetProperty("value").GetString());
    }

    [TestMethod]
    public void TheAppAnswersAsRecordedAndTheServerReadsThoseLines()
    {
        // Each recorded answer is what the app writes for that ask with that store, to the byte: the
        // server's tests read the same lines, so neither end can change them alone.
        var examples = Recorded.GetProperty("app_answers").EnumerateArray().ToList();
        var written = new List<string>();
        foreach (var (ask, kept) in Asks())
        {
            var store = new MemorySecrets();
            foreach (var (name, value) in kept)
            {
                store.Kept[name] = value;
            }
            written.Add(SecretDesk.Answer(ask, store) ?? "(no answer)");
        }
        var recorded = examples.Select(example => example.GetProperty("line").GetString()!).ToList();
        CollectionAssert.AreEqual(recorded, written, "contract/pipe/v1.json app_answers should be:\n" + string.Join("\n", written.Select(line =>
            JsonSerializer.Serialize(new { payload = JsonNode.Parse(Frames.Read(line)!.Payload.GetRawText()), line }))));
        foreach (var example in examples)
        {
            Assert.IsTrue(Same(example.GetProperty("payload"), Frames.Read(example.GetProperty("line").GetString()!)!.Payload));
        }
    }

    private const string Id = "0123456789abcdef";

    private static string Ask(string op, string name, string? value = null) => Frames.Write(Frames.Ask, writer =>
    {
        writer.WriteString("op", op);
        writer.WriteString("name", name);
        if (value is not null)
        {
            writer.WriteString("value", value);
        }
        writer.WriteString("id", Id);
    });

    private static IEnumerable<(string Ask, (string Name, string Value)[] Kept)> Asks() =>
    [
        (Ask("get", "anthropic_api_key"), [("anthropic_api_key", "example-value-not-a-key")]),
        (Ask("get", "google_tokens"), [("google_tokens", "{\"a\": \"line\nbreak, a quote \\\" and \u00e9\u2028 <+&'\"}")]),
        (Ask("get", "tavily_api_key"), []),
        (Ask("set", "tavily_api_key", "example-value-not-a-key"), []),
        (Ask("delete", "conn.notes.token"), [("conn.notes.token", "example-value-not-a-key")]),
        (Ask("delete", "conn.notes.token"), []),
        (Ask("get", "someone_elses_entry"), []),
        (Ask("list", "anthropic_api_key"), []),
    ];

    [TestMethod]
    public void TheAppAnswersOnlyForAurasOwnNames()
    {
        var names = Recorded.GetProperty("names").EnumerateArray().Select(name => name.GetString()!).ToArray();
        CollectionAssert.AreEqual(names, SecretNames.Known.Order(StringComparer.Ordinal).ToArray(), "the server's list of names and the app's");
        Assert.AreEqual(SecretNames.ConnectionTokenPattern, Recorded.GetProperty("connection_token_pattern").GetString());
        var settable = Recorded.GetProperty("settable_keys").EnumerateArray().Select(key => new SettableKey(
            key.GetProperty("name").GetString()!, key.GetProperty("label").GetString()!, key.GetProperty("prefix").GetString()!, key.GetProperty("min_length").GetInt32())).ToArray();
        CollectionAssert.AreEqual(settable, SecretNames.Settable.ToArray(), "the keys a person pastes, and the shape each is held to");
        Assert.IsTrue(SecretNames.Settable.All(key => SecretNames.Known.Contains(key.Name)));

        Assert.IsTrue(SecretNames.IsAuras("anthropic_api_key") && SecretNames.IsAuras("conn.notes.token") && SecretNames.IsAuras("conn.a.token"));
        var store = new MemorySecrets();
        store.Kept["anthropic_api_key"] = "example-value-not-a-key";
        foreach (var name in new[] { "", "Anthropic_Api_Key", "anthropic_api_key ", "../anthropic_api_key", "MicrosoftAccount:user", "git:https://github.com", "conn..token",
                                     "conn.Notes.token", "conn.notes.token.x", "conn.notes", "x conn.notes.token", "conn.abcdefghijklmnopq.token", "conn.notes.token\n", "*" })
        {
            Assert.IsFalse(SecretNames.IsAuras(name), name);
            foreach (var op in new[] { "get", "set", "delete" })
            {
                var answer = Frames.Read(SecretDesk.Answer(Ask(op, name, "some-value-here"), store)!)!;
                Assert.IsFalse(answer.Payload.GetProperty("ok").GetBoolean(), $"{op} {name}");
                Assert.IsFalse(answer.Payload.TryGetProperty("value", out _));
            }
        }
        Assert.AreEqual(0, store.Asked.Count, "a name that isn't Aura's never reaches the store");
    }

    [TestMethod]
    public void WhatIsNotAnAskIsIgnoredAndWhatCannotBeDoneIsRefused()
    {
        var store = new MemorySecrets();
        var answer = Frames.Write(Frames.Answer, writer =>
        {
            writer.WriteString("op", "get");
            writer.WriteString("name", "anthropic_api_key");
            writer.WriteString("id", Id);
        });
        var noId = Frames.Write(Frames.Ask, writer =>
        {
            writer.WriteString("op", "get");
            writer.WriteString("name", "anthropic_api_key");
        });
        var oddId = Frames.Write(Frames.Ask, writer =>
        {
            writer.WriteString("op", "get");
            writer.WriteString("name", "anthropic_api_key");
            writer.WriteString("id", "a b\"c");
        });
        foreach (var line in new[] { "", "AURA_READY port=8123", "listening", answer, noId, oddId, Ask("get", "anthropic_api_key")[..^1] })
        {
            Assert.IsNull(SecretDesk.Answer(line, store), line);
        }
        // Text that is no text (half of a pair of surrogates) in the id or the name: not answered, or refused, and never thrown.
        Assert.IsNull(SecretDesk.Answer("AURA_FRAME ask 50 {\"op\":\"get\",\"name\":\"tavily_api_key\",\"id\":\"\\ud800\"}", store));
        var half = SecretDesk.Answer("AURA_FRAME ask 44 {\"op\":\"get\",\"name\":\"\\ud800\",\"id\":\"abcdef01\"}", store);
        Assert.IsFalse(Frames.Read(half!)!.Payload.GetProperty("ok").GetBoolean());
        Assert.AreEqual(0, store.Asked.Count);

        static bool Ok(string? line) => Frames.Read(line!)!.Payload.GetProperty("ok").GetBoolean();
        Assert.IsFalse(Ok(SecretDesk.Answer(Ask("set", "tavily_api_key"), store)), "a set with no value");
        Assert.IsFalse(Ok(SecretDesk.Answer(Ask("set", "tavily_api_key", ""), store)), "a set with an empty value");
        Assert.AreEqual(0, store.Kept.Count);
        // A value too large for a frame is refused, not cut short.
        store.Kept["google_tokens"] = new string('x', Frames.MaxBytes);
        Assert.IsFalse(Ok(SecretDesk.Answer(Ask("get", "google_tokens"), store)));
        // A store that can't be used is a refusal for each ask, and the answer says nothing more.
        store.Broken = true;
        foreach (var op in new[] { "get", "set", "delete" })
        {
            var refused = SecretDesk.Answer(Ask(op, "anthropic_api_key", "some-value-here"), store)!;
            Assert.IsFalse(Ok(refused));
            Assert.IsFalse(refused.Contains("locked", StringComparison.Ordinal), "the reason stays in the app");
        }
    }

    [TestMethod]
    public void AValueLargerThanOneEntryIsKeptWholeOrNotAtAll()
    {
        foreach (var entryBytes in new[] { 64, 100, 2560 })
        {
            var entries = new SmallEntries(entryBytes);
            var secrets = new ChunkedSecrets(entries);
            Assert.IsNull(secrets.Get("google_tokens"));
            Assert.IsFalse(secrets.Delete("google_tokens"));
            foreach (var value in new[] { "x", "example-value-not-a-key", new string('k', entryBytes - 40), new string('k', entryBytes), new string('k', entryBytes + 1),
                                          string.Concat(Enumerable.Range(0, entryBytes * 2).Select(at => $"{at}\u00e9\u4e16\n")), "short again" })
            {
                secrets.Set("google_tokens", value);
                Assert.AreEqual(value, secrets.Get("google_tokens"), $"{value.Length} characters in entries of {entryBytes}");
                Assert.IsTrue(entries.Held.Keys.All(target => target.StartsWith("Aura/secret/google_tokens", StringComparison.Ordinal)));
                Assert.IsTrue(entries.Held.Values.All(blob => blob.Length <= entryBytes));
            }
            Assert.AreEqual(1, entries.Held.Count, "a shorter value leaves none of a longer one's parts");
            // More than the store keeps is refused before anything is written: the value there stays.
            Assert.ThrowsExactly<ArgumentException>(() => secrets.Set("google_tokens", new string('k', entryBytes * ChunkedSecrets.MaxParts)));
            Assert.AreEqual("short again", secrets.Get("google_tokens"));
            Assert.AreEqual(1, entries.Held.Count);
            // Another name's value is another set of entries.
            secrets.Set("conn.notes.token", new string('t', entryBytes * 3));
            Assert.AreEqual("short again", secrets.Get("google_tokens"));
            var parts = entries.Held.Keys.Where(target => target.StartsWith("Aura/secret/conn.notes.token", StringComparison.Ordinal)).ToList();
            Assert.IsTrue(parts.Count >= 4, string.Join(", ", parts));

            // A part that is gone, or isn't the one that was written, is damage: never a shorter or another value.
            var kept = entries.Held[parts[^1]];
            entries.Held.Remove(parts[^1]);
            Assert.ThrowsExactly<SecretDamagedException>(() => secrets.Get("conn.notes.token"));
            entries.Held[parts[^1]] = [.. kept[..^1], (byte)'u'];
            Assert.ThrowsExactly<SecretDamagedException>(() => secrets.Get("conn.notes.token"));
            entries.Held[parts[0]] = Encoding.ASCII.GetBytes("not a head");
            Assert.ThrowsExactly<SecretDamagedException>(() => secrets.Get("conn.notes.token"));
            // It can still be set again, and deleted with every part it had.
            secrets.Set("conn.notes.token", "a new one, long enough");
            Assert.AreEqual("a new one, long enough", secrets.Get("conn.notes.token"));
            secrets.Set("conn.notes.token", new string('t', entryBytes * 3));
            Assert.IsTrue(secrets.Delete("conn.notes.token"));
            Assert.IsFalse(entries.Held.Keys.Any(target => target.Contains("conn.notes", StringComparison.Ordinal)), string.Join(", ", entries.Held.Keys));
            Assert.IsNull(secrets.Get("conn.notes.token"));
            // Parts left behind with no head (a delete or a write that stopped half-way) go with the next set or delete.
            entries.Held["Aura/secret/conn.notes.token#2"] = [1, 2, 3];
            entries.Held["Aura/secret/conn.notes.token#3"] = [4, 5, 6];
            Assert.IsNull(secrets.Get("conn.notes.token"));
            secrets.Set("conn.notes.token", "x");
            Assert.AreEqual("x", secrets.Get("conn.notes.token"));
            Assert.AreEqual(1, entries.Held.Keys.Count(target => target.Contains("conn.notes", StringComparison.Ordinal)));
            entries.Held["Aura/secret/conn.notes.token#2"] = [1, 2, 3];
            Assert.IsTrue(secrets.Delete("conn.notes.token"));
            Assert.IsFalse(entries.Held.Keys.Any(target => target.Contains("conn.notes", StringComparison.Ordinal)));
            // With gaps, as each leaves them: a delete stopped after parts 1 to 4 of 8, a write stopped after parts 8 to 5.
            foreach (var part in new[] { 5, 6, 7, 8, ChunkedSecrets.MaxParts })
            {
                entries.Held[$"Aura/secret/conn.notes.token#{part}"] = [7];
            }
            Assert.IsFalse(secrets.Delete("conn.notes.token"), "there was no value");
            Assert.IsFalse(entries.Held.Keys.Any(target => target.Contains("conn.notes", StringComparison.Ordinal)));
            entries.Held["Aura/secret/conn.notes.token#6"] = [7];
            secrets.Set("conn.notes.token", "y");
            Assert.AreEqual(1, entries.Held.Keys.Count(target => target.Contains("conn.notes", StringComparison.Ordinal)));
            Assert.IsTrue(secrets.Delete("conn.notes.token"));

            // A name that isn't Aura's is refused before any entry is touched.
            var before = entries.Held.Count;
            Assert.ThrowsExactly<ArgumentException>(() => secrets.Get("MicrosoftAccount:user"));
            Assert.ThrowsExactly<ArgumentException>(() => secrets.Set("../x", "value"));
            Assert.ThrowsExactly<ArgumentException>(() => secrets.Delete("git:https://github.com"));
            Assert.AreEqual(before, entries.Held.Count);
        }
    }

    [TestMethod]
    public void OnWindowsAValueIsKeptInCredentialManagerAndReadBackWhole()
    {
        if (!OperatingSystem.IsWindows())
        {
            Assert.Inconclusive("Credential Manager is Windows' own: this runs on the PC and on GitHub's Windows machine.");
            return;
        }
        // A custom server's token under an id made for this run: no real entry has this name.
        var name = $"conn.t{Guid.NewGuid():N}"[..20] + ".token";
        var entries = new CredentialManager();
        var secrets = new ChunkedSecrets(entries);
        try
        {
            Assert.IsNull(secrets.Get(name));
            Assert.IsFalse(secrets.Delete(name));
            secrets.Set(name, "example-value-not-a-key");
            Assert.AreEqual("example-value-not-a-key", secrets.Get(name));
            // A sign-in's tokens are larger than one entry (2,560 bytes): several entries, read back whole.
            var large = "{\"access\":\"" + new string('a', 9000) + "\",\"refresh\":\"" + new string('r', 9000) + "\",\"note\":\"\u00e9\u4e16\"}";
            secrets.Set(name, large);
            Assert.AreEqual(large, new ChunkedSecrets(new CredentialManager()).Get(name), "read by another store object, as after a restart");
            Assert.IsNotNull(entries.Read($"Aura/secret/{name}#2"));
            Assert.IsNotNull(entries.Read($"Aura/secret/{name}#8"));
            secrets.Set(name, "short again");
            Assert.AreEqual("short again", secrets.Get(name));
            Assert.IsNull(entries.Read($"Aura/secret/{name}#2"));
            Assert.IsTrue(secrets.Delete(name));
            Assert.IsNull(secrets.Get(name));
            Assert.IsNull(entries.Read($"Aura/secret/{name}"));
        }
        finally
        {
            secrets.Delete(name);
        }
    }
}
