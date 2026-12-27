using System.Security.Cryptography;
using System.Text.Json;

namespace Aura.Core.Tests;

/// <summary>The app's side of the owner check (the Windows design, section 7): reading the challenge
/// the owner pastes, saying what it is for before Windows Hello asks, and the lines the app shows.
/// Held to contract/owner/v1.json, which the server's tests read too (tests/test_owner_check.py).
/// The key there is a test key: it protects nothing. The Hello key itself is proved on the PC.</summary>
[TestClass]
public sealed class OwnerTests
{
    private static readonly JsonElement Recorded = JsonDocument.Parse(File.ReadAllText(Path.Combine(Contract.Folder, "..", "owner", "v1.json"))).RootElement;
    private static readonly byte[] Modulus = Convert.FromHexString(Recorded.GetProperty("key").GetProperty("modulus_hex").GetString()!);
    private static readonly string Fingerprint = Recorded.GetProperty("key").GetProperty("fingerprint").GetString()!;
    private static readonly string Digest = Recorded.GetProperty("key").GetProperty("digest").GetString()!;

    private static byte[] Bytes(string unpadded) => Convert.FromBase64String(unpadded.Replace('-', '+').Replace('_', '/') + new string('=', (4 - unpadded.Length % 4) % 4));

    [TestMethod]
    public void AChallengeIsReadAsTheServerMadeItAndSaysWhatItIsFor()
    {
        var examples = Recorded.GetProperty("challenges").EnumerateArray().ToList();
        CollectionAssert.AreEqual(Recorded.GetProperty("actions").EnumerateArray().Select(action => action.GetString()).ToArray(), OwnerChallenge.Actions.ToArray());
        CollectionAssert.AreEqual(OwnerChallenge.Actions.ToArray(), examples.Select(example => example.GetProperty("action").GetString()).ToArray(), "an example for each action");
        Assert.AreEqual(OwnerChallenge.Seconds, Recorded.GetProperty("seconds").GetInt32());
        foreach (var example in examples)
        {
            var line = example.GetProperty("line").GetString()!;
            var read = OwnerChallenge.Read(line);
            Assert.IsNotNull(read, line);
            Assert.AreEqual(line, read.Line);
            Assert.AreEqual(example.GetProperty("action").GetString(), read.Action);
            Assert.AreEqual(example.GetProperty("subject").GetString(), read.Subject);
            Assert.AreEqual(example.GetProperty("nonce").GetString(), read.Nonce);
            Assert.AreEqual(example.GetProperty("expires").GetInt64(), read.Expires);
            Assert.AreEqual(example.GetProperty("signer").GetString(), read.Signer);
            Assert.AreEqual(example.GetProperty("says").GetString(), read.Says);
            // The clipboard's line break is let go, and the line that is signed is the server's own.
            Assert.AreEqual(read, OwnerChallenge.Read(line + "\r\n"));
            CollectionAssert.AreEqual(System.Text.Encoding.ASCII.GetBytes(line), read.Message);
        }
        foreach (var other in Recorded.GetProperty("not_challenges").EnumerateArray().Select(line => line.GetString()!))
        {
            Assert.IsNull(OwnerChallenge.Read(other), other);
        }
    }

    [TestMethod]
    public void TheRecordedAnswerIsTheKeysSignatureByDotNetsOwnCheckToo()
    {
        // The server checks an answer with its own arithmetic (owner_check.py). .NET's check of the
        // same lines agrees, so the two ends mean the same signature: PKCS #1 v1.5 over SHA-256.
        using var key = RSA.Create(new RSAParameters { Modulus = Modulus, Exponent = [1, 0, 1] });
        Assert.AreEqual(OwnerLines.Exponent, Recorded.GetProperty("key").GetProperty("exponent").GetInt32());
        foreach (var example in Recorded.GetProperty("challenges").EnumerateArray())
        {
            var challenge = OwnerChallenge.Read(example.GetProperty("line").GetString()!)!;
            var answer = example.GetProperty("answer").GetString()!;
            var signature = Bytes(answer);
            Assert.IsTrue(key.VerifyData(challenge.Message, signature, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1), challenge.Line);
            Assert.AreEqual(answer, OwnerLines.Answer(signature), "the answer's line is the signature, as the server reads it");
            byte[] other = [.. challenge.Message, (byte)'x'];
            Assert.IsFalse(key.VerifyData(other, signature, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1));
        }
    }

    [TestMethod]
    public void TheKeyLineAndTheFingerprintAreTheServersOwn()
    {
        Assert.AreEqual(Recorded.GetProperty("key").GetProperty("line").GetString(), OwnerLines.Key(Modulus));
        Assert.AreEqual(Fingerprint, OwnerLines.Fingerprint(Modulus));
        Assert.AreEqual(Digest, OwnerLines.Digest(Modulus));
        Assert.IsTrue(Digest.Length == 64 && Digest.StartsWith(Fingerprint, StringComparison.Ordinal));
        // Windows may hand a modulus with a zero in front: the same key, the same lines.
        Assert.AreEqual(OwnerLines.Key(Modulus), OwnerLines.Key([0, .. Modulus]));
        Assert.AreEqual(Fingerprint, OwnerLines.Fingerprint([0, 0, .. Modulus]));
        Assert.IsTrue(OwnerLines.Key(Modulus).All(letter => char.IsAsciiLetterOrDigit(letter) || letter is '-' or '_' or '.'), "one line with nothing a terminal would change");
    }

    [TestMethod]
    public void AChallengeIsAnsweredOnlyWhileItRunsAndOnlyByTheKeyItNames()
    {
        var examples = Recorded.GetProperty("challenges").EnumerateArray().ToDictionary(example => example.GetProperty("action").GetString()!, example => OwnerChallenge.Read(example.GetProperty("line").GetString()!)!);
        var release = examples["release"];
        var made = DateTimeOffset.FromUnixTimeSeconds(release.Expires - OwnerChallenge.Seconds);
        Assert.IsNull(release.Problem(made, Digest));
        Assert.IsNull(release.Problem(made.AddSeconds(OwnerChallenge.Seconds), Digest), "to its last second");
        StringAssert.Contains(release.Problem(made.AddSeconds(OwnerChallenge.Seconds + 1), Digest), "run out");
        StringAssert.Contains(release.Problem(made.AddHours(-1), Digest), "isn't one of Aura's");
        StringAssert.Contains(release.Problem(made, null), "no owner key");
        StringAssert.Contains(release.Problem(made, new string('0', 64)), "can't answer");
        // An enrolment is answered only for this PC's own key, by its whole digest: never a yes to
        // enrolling somebody else's, nor a key whose digest only begins as this one's does.
        Assert.IsNull(examples["enrol"].Problem(made, Digest));
        var alike = Digest[..16] + new string('0', 48);
        var another = OwnerChallenge.Read(examples["enrol"].Line.Replace($".enrol.{Digest}.", $".enrol.{alike}."))!;
        StringAssert.Contains(another.Problem(made, Digest), "isn't this PC's key");
        // Replacing names the new key, and the key that is asked is the old one, on the PC that holds it.
        Assert.IsNull(examples["replace"].Problem(made, Digest));
        Assert.AreNotEqual(Digest, examples["replace"].Subject);
        // A release with no case, or any action about the wrong kind of thing, is no challenge: nothing to describe or sign.
        Assert.IsNull(OwnerChallenge.Read(release.Line.Replace($".{release.Subject}.", ".-.")));
        Assert.IsNull(OwnerChallenge.Read(examples["list"].Line.Replace(".list.-.", $".list.{release.Subject}.")));
    }
}
