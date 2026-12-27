using System.ComponentModel;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.Cryptography;
using System.Text;
using Aura.Core;

namespace Aura.Client;

/// <summary>A store of small named entries, as Credential Manager is one: each holds a few
/// thousand bytes at most.</summary>
public interface IEntries
{
    /// <summary>The most one entry holds, in bytes.</summary>
    int EntryBytes { get; }

    /// <summary>An entry's bytes, or nothing where there is none of that name.</summary>
    byte[]? Read(string target);

    void Write(string target, byte[] blob);

    /// <summary>Whether there was one to delete.</summary>
    bool Delete(string target);
}

/// <summary>A secret that couldn't be read back whole: a part is missing or isn't the one that was
/// written. It is reported as a failure, never as a shorter value.</summary>
public sealed class SecretDamagedException(string name) : Exception($"The secret kept under {name} can't be read back whole.");

/// <summary>Aura's secrets in a store of small entries. A value larger than one entry is kept in
/// several (a sign-in's tokens are: the Windows design, section 5, "stored whole"). The first entry
/// says how many parts there are, how many bytes in all and a digest of them, so a value is read
/// back whole or not at all. Every entry is under `Aura/secret/`: this never reads or writes an
/// entry that isn't Aura's, whatever name it is asked for.</summary>
public sealed class ChunkedSecrets(IEntries entries) : ISecretStore
{
    private const string Place = "Aura/secret/";
    private const string Mark = "aura1";

    /// <summary>The most parts one value is kept in. In Credential Manager that is 163,840 bytes, more
    /// than twice what a frame carries.</summary>
    public const int MaxParts = 64;
    private readonly Lock gate = new();

    private static string Target(string name, int part) => SecretNames.IsAuras(name)
        ? Place + name + (part == 1 ? "" : "#" + part.ToString(CultureInfo.InvariantCulture))
        : throw new ArgumentException("That isn't a name Aura keeps a secret under.", nameof(name));

    public string? Get(string name)
    {
        lock (gate)
        {
            if (entries.Read(Target(name, 1)) is not { } first)
            {
                return null;
            }
            var (parts, bytes, digest, rest) = Head(name, first);
            var whole = new byte[bytes];
            try
            {
                var at = Take(name, rest, whole, 0);
                for (var part = 2; part <= parts; part++)
                {
                    var more = entries.Read(Target(name, part)) ?? throw new SecretDamagedException(name);
                    at = Take(name, more, whole, at);
                    CryptographicOperations.ZeroMemory(more);
                }
                if (at != bytes || !Digest(whole).Equals(digest, StringComparison.Ordinal))
                {
                    throw new SecretDamagedException(name);
                }
                return Encoding.UTF8.GetString(whole);
            }
            finally
            {
                CryptographicOperations.ZeroMemory(whole);
                CryptographicOperations.ZeroMemory(first);
            }
        }
    }

    public void Set(string name, string value)
    {
        lock (gate)
        {
            var whole = Encoding.UTF8.GetBytes(value);
            try
            {
                var before = Parts(name);
                var digest = Digest(whole);
                // The head's own length depends on the count of parts, which depends on the head's length: a few rounds at most.
                var parts = 1;
                byte[] headed;
                while (true)
                {
                    headed = Encoding.ASCII.GetBytes(string.Create(CultureInfo.InvariantCulture, $"{Mark} {parts} {whole.Length} {digest}\n"));
                    var room = entries.EntryBytes - headed.Length;
                    if (room < 1)
                    {
                        throw new InvalidOperationException("An entry is too small to hold a secret's first part.");
                    }
                    var needed = whole.Length <= room ? 1 : 1 + (whole.Length - room + entries.EntryBytes - 1) / entries.EntryBytes;
                    if (needed > MaxParts)
                    {
                        throw new ArgumentException("That is larger than a secret Aura keeps.", nameof(value));  // before anything is written
                    }
                    if (needed == parts)
                    {
                        break;
                    }
                    parts = needed;
                }
                var first = Math.Min(whole.Length, entries.EntryBytes - headed.Length);
                // The later parts first and the head last: a write that stops half-way leaves a head that
                // doesn't fit its parts, which is read as damage and never as another value.
                for (var part = parts; part >= 2; part--)
                {
                    var from = first + (part - 2) * entries.EntryBytes;
                    entries.Write(Target(name, part), whole[from..Math.Min(whole.Length, from + entries.EntryBytes)]);
                }
                entries.Write(Target(name, 1), [.. headed, .. whole[..first]]);
                Sweep(name, parts + 1);  // what a longer value left
            }
            finally
            {
                CryptographicOperations.ZeroMemory(whole);
            }
        }
    }

    public bool Delete(string name)
    {
        lock (gate)
        {
            var parts = Parts(name);
            var found = entries.Delete(Target(name, 1));  // the head first: from here there is no value
            Sweep(name, 2);
            return found;
        }
    }

    /// <summary>Delete a name's parts from `from` on, every one a value could have: a write or a
    /// delete that stopped half-way leaves parts with gaps between them (a write goes from the last
    /// part down, a delete from the first up), so a missing part doesn't end it.</summary>
    private void Sweep(string name, int from)
    {
        for (var part = Math.Max(2, from); part <= MaxParts; part++)
        {
            entries.Delete(Target(name, part));
        }
    }

    /// <summary>How many parts a name's value has now: none where there is no value, and as many as
    /// can be found where its head can't be read.</summary>
    private int Parts(string name)
    {
        if (entries.Read(Target(name, 1)) is not { } first)
        {
            return 0;
        }
        try
        {
            return Head(name, first).Parts;
        }
        catch (SecretDamagedException)
        {
            var parts = 1;
            while (parts < MaxParts && entries.Read(Target(name, parts + 1)) is not null)
            {
                parts++;
            }
            return parts;
        }
        finally
        {
            CryptographicOperations.ZeroMemory(first);
        }
    }

    private static (int Parts, int Bytes, string Digest, byte[] Body) Head(string name, byte[] first)
    {
        var end = Array.IndexOf(first, (byte)'\n');
        var words = end < 0 ? [] : Encoding.ASCII.GetString(first, 0, end).Split(' ');
        return words.Length == 4 && words[0] == Mark
            && int.TryParse(words[1], NumberStyles.None, CultureInfo.InvariantCulture, out var parts) && parts is >= 1 and <= MaxParts
            && int.TryParse(words[2], NumberStyles.None, CultureInfo.InvariantCulture, out var bytes) && bytes <= MaxParts * 65_536
            ? (parts, bytes, words[3], first[(end + 1)..])
            : throw new SecretDamagedException(name);
    }

    private static int Take(string name, byte[] part, byte[] whole, int at)
    {
        if (part.Length > whole.Length - at)
        {
            throw new SecretDamagedException(name);
        }
        part.CopyTo(whole, at);
        return at + part.Length;
    }

    private static string Digest(byte[] whole) => Convert.ToHexStringLower(SHA256.HashData(whole))[..16];
}

/// <summary>Windows Credential Manager, as a store of entries: generic credentials kept for this
/// user on this machine (they don't roam). Windows' own calls, with no package.</summary>
[SupportedOSPlatform("windows")]
public sealed class CredentialManager : IEntries
{
    private const uint Generic = 1;
    private const uint ThisMachine = 2;
    private const int NotFound = 1168;

    /// <summary>Credential Manager's own limit for one generic credential (CRED_MAX_CREDENTIAL_BLOB_SIZE).</summary>
    public int EntryBytes => 5 * 512;

    public byte[]? Read(string target)
    {
        if (!CredReadW(target, Generic, 0, out var found))
        {
            var error = Marshal.GetLastPInvokeError();
            return error == NotFound ? null : throw new Win32Exception(error);
        }
        try
        {
            var entry = Marshal.PtrToStructure<Credential>(found);
            var blob = new byte[entry.BlobSize];
            if (blob.Length > 0)
            {
                Marshal.Copy(entry.Blob, blob, 0, blob.Length);
            }
            return blob;
        }
        finally
        {
            CredFree(found);
        }
    }

    public void Write(string target, byte[] blob)
    {
        if (blob.Length > EntryBytes)
        {
            throw new ArgumentException("That is more than one entry holds.", nameof(blob));
        }
        var held = Marshal.AllocHGlobal(Math.Max(1, blob.Length));
        try
        {
            Marshal.Copy(blob, 0, held, blob.Length);
            var entry = new Credential { Type = Generic, TargetName = target, BlobSize = (uint)blob.Length, Blob = held, Persist = ThisMachine, UserName = "Aura" };
            if (!CredWriteW(ref entry, 0))
            {
                throw new Win32Exception(Marshal.GetLastPInvokeError());
            }
        }
        finally
        {
            Marshal.Copy(new byte[Math.Max(1, blob.Length)], 0, held, Math.Max(1, blob.Length));  // not left in freed memory
            Marshal.FreeHGlobal(held);
        }
    }

    public bool Delete(string target)
    {
        if (CredDeleteW(target, Generic, 0))
        {
            return true;
        }
        var error = Marshal.GetLastPInvokeError();
        return error == NotFound ? false : throw new Win32Exception(error);
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct Credential
    {
        public uint Flags;
        public uint Type;
        public string TargetName;
        public string? Comment;
        public uint LastWrittenLow;
        public uint LastWrittenHigh;
        public uint BlobSize;
        public IntPtr Blob;
        public uint Persist;
        public uint AttributeCount;
        public IntPtr Attributes;
        public string? TargetAlias;
        public string? UserName;
    }

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CredReadW(string target, uint type, uint flags, out IntPtr credential);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CredWriteW(ref Credential credential, uint flags);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CredDeleteW(string target, uint type, uint flags);

    [DllImport("advapi32.dll")]
    [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
    private static extern void CredFree(IntPtr credential);
}
