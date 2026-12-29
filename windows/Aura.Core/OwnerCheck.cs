using System.Globalization;
using System.Security.Cryptography;
using System.Text.RegularExpressions;

namespace Aura.Core;

/// <summary>A challenge from the owner command in the distro's terminal, as the owner pasted it
/// (the Windows design, section 7; contract/owner/v1.json holds this and the server to the same
/// lines). It names the action, the case, a nonce, when it runs out, and the key that must answer.</summary>
public sealed partial record OwnerChallenge(string Line, string Action, string Subject, string Nonce, long Expires, string Signer)
{
    /// <summary>How long a challenge may be answered, in seconds: the server's own number. One
    /// that claims a later end than this from now is not one the server made.</summary>
    public const int Seconds = 300;

    public static readonly IReadOnlyList<string> Actions = ["flag", "release", "trust-records", "list", "enrol", "replace", "recovery-code", "recover"];

    // Each action is about its own kind of thing: a case's id for a release, the whole digest of a key
    // for the key's own four, and nothing for the rest. Anything else is no challenge of Aura's.
    [GeneratedRegex(@"^aura-owner-1\.(?:(flag|trust-records|list)\.(-)|(release)\.([0-9a-f]{32})|(enrol|replace|recovery-code|recover)\.([0-9a-f]{64}))\.([A-Za-z0-9_-]{22})\.([1-9][0-9]{0,11})\.([0-9a-f]{16})\z", RegexOptions.CultureInvariant)]
    private static partial Regex Shape();

    /// <summary>The challenge a pasted line is, or nothing for any other text. Blank space around
    /// the line is the clipboard's and is let go; nothing inside it is.</summary>
    public static OwnerChallenge? Read(string pasted)
    {
        var line = pasted.Trim('\r', '\n');
        return Shape().Match(line) is { Success: true } found
            ? new OwnerChallenge(line, found.Groups[1].Value + found.Groups[3].Value + found.Groups[5].Value,
                found.Groups[2].Value + found.Groups[4].Value + found.Groups[6].Value, found.Groups[7].Value,
                long.Parse(found.Groups[8].Value, CultureInfo.InvariantCulture), found.Groups[9].Value)
            : null;
    }

    /// <summary>What answering it does, in words for the owner, shown before Windows Hello asks.</summary>
    public string Says => Action switch
    {
        "flag" => "Place a hold on a file. The terminal names the file.",
        "release" => $"Release case {Subject[..8]}… ({Subject})",
        "trust-records" => "Take Aura's records of file use as complete again",
        "list" => "List the active holds",
        "enrol" => $"Enrol this PC's key ({Subject[..16]}) as the owner's key",
        "replace" => $"Replace the enrolled owner key with the key {Subject[..16]}",
        "recovery-code" => $"Make a recovery code for the owner key {Subject[..16]}. The terminal shows it once.",
        _ => $"Enrol this PC's key ({Subject[..16]}) in place of a lost owner key",
    };

    /// <summary>Why it can't be answered now, or nothing. A challenge is answered only while it
    /// runs, only by the key it names, and an enrolment only for the key this PC holds. `digest`
    /// is this PC's key's (OwnerLines.Digest), or nothing where it has none.</summary>
    public string? Problem(DateTimeOffset now, string? digest)
    {
        var fingerprint = digest?[..16];
        var left = Expires - now.ToUnixTimeSeconds();
        if (left < 0)
        {
            return "This challenge has run out by this PC's clock. Run the command again for a new one. If a new one says the same, the distro's clock is behind Windows: wsl --shutdown, then start again.";
        }
        if (left > Seconds + 60)
        {
            return "This challenge runs longer than Aura's do by this PC's clock, so it isn't one of Aura's. It was not answered. If the distro's clock is ahead of Windows: wsl --shutdown, then start again.";
        }
        if (fingerprint is null)
        {
            return "This PC has no owner key yet. Set it up first.";
        }
        if (Signer != fingerprint)
        {
            return $"This challenge is for the key {Signer}. This PC's key is {fingerprint}, so it can't answer.";
        }
        if (Action is "enrol" or "recover" && Subject != digest)
        {
            return $"This would enrol the key {Subject[..16]}, which isn't this PC's key ({fingerprint}). It was not answered.";
        }
        if (Action == "recovery-code" && Subject != digest)
        {
            return $"This would make a recovery code for the key {Subject[..16]}, which isn't this PC's key ({fingerprint}). It was not answered.";
        }
        return null;
    }

    /// <summary>What the key signs: the line's own bytes.</summary>
    public byte[] Message => System.Text.Encoding.ASCII.GetBytes(Line);
}

/// <summary>The lines the app shows for its owner key: the public half, its fingerprint, and an
/// answer. Each is as the server reads it (owner_check.py).</summary>
public static class OwnerLines
{
    /// <summary>The only public exponent the server takes: Windows Hello's.</summary>
    public const int Exponent = 65537;

    private static string Unpadded(ReadOnlySpan<byte> data) => Convert.ToBase64String(data).TrimEnd('=').Replace('+', '-').Replace('/', '_');

    private static byte[] Whole(ReadOnlySpan<byte> modulus)
    {
        var from = 0;
        while (from < modulus.Length - 1 && modulus[from] == 0)
        {
            from++;
        }
        return modulus[from..].ToArray();
    }

    /// <summary>The key line the owner pastes into `python -m aura.holds enrol`.</summary>
    public static string Key(ReadOnlySpan<byte> modulus) => "aura-owner-key-1." + Unpadded(Whole(modulus));

    /// <summary>The whole SHA-256 of the modulus: what a challenge about a key names.</summary>
    public static string Digest(ReadOnlySpan<byte> modulus) => Convert.ToHexStringLower(SHA256.HashData(Whole(modulus)));

    /// <summary>The short name both ends show for a key: the digest's first 16 digits.</summary>
    public static string Fingerprint(ReadOnlySpan<byte> modulus) => Digest(modulus)[..16];

    /// <summary>The answer the owner pastes back: the signature.</summary>
    public static string Answer(ReadOnlySpan<byte> signature) => Unpadded(signature);
}

/// <summary>The owner's key on this PC: one Windows Hello protects, so every signature is a
/// person at the PC saying yes.</summary>
public interface IOwnerKey
{
    /// <summary>The key's modulus, or nothing where this PC has no owner key.</summary>
    byte[]? Modulus();

    /// <summary>Make the key. Windows Hello asks.</summary>
    void Create(IntPtr window);

    /// <summary>The signature over a message (PKCS #1 v1.5, SHA-256). Windows Hello asks, with
    /// `what` in its window, every time.</summary>
    byte[] Sign(byte[] message, string what, IntPtr window);

    /// <summary>Remove the key from this PC, for good. False where there was none.</summary>
    bool Delete();
}
