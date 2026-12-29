using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Aura.Core.Tests;

// Synthetic examples only. Never construct an app approval from these decisions.
[TestClass]
public sealed class CreationFactsTests
{
    private static bool Text(string? value) => !string.IsNullOrWhiteSpace(value)
        && value.All(c => c is >= ' ' and <= '~' and not '"' and not '\\');

    private static string? Canonical(string raw)
    {
        using var doc = JsonDocument.Parse(raw);
        var fields = doc.RootElement;
        string[] names = ["cost_cents", "currency", "data", "destination", "function", "recovery", "version"];
        // Comparing the entire key sequence also rejects repeated fields.
        if (fields.ValueKind != JsonValueKind.Object ||
            !fields.EnumerateObject().Select(p => p.Name).SequenceEqual(names)) return null;
        var cost = fields.GetProperty("cost_cents");
        if (fields.GetProperty("version").GetRawText() != "1" ||
            fields.GetProperty("currency").GetRawText() != "\"USD\"" ||
            cost.ValueKind != JsonValueKind.Number || !cost.TryGetInt64(out long cents) ||
            cents is < 0 or >= (1L << 53) || cost.GetRawText() != cents.ToString()) return null;
        foreach (var key in new[] { "data", "destination", "function", "recovery" })
        {
            var field = fields.GetProperty(key);
            if (field.ValueKind != JsonValueKind.String || !Text(field.GetString())) return null;
        }
        var canonical = JsonSerializer.Serialize(fields, new JsonSerializerOptions
        {
            Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping
        });
        return raw == canonical ? canonical : null;
    }

    [TestMethod]
    public void SyntheticVectorsMatch()
    {
        var file = Path.Combine(Contract.Folder, "..", "creation", "vectors.json");
        using var vectors = JsonDocument.Parse(File.ReadAllBytes(file));
        Assert.AreEqual(22, vectors.RootElement.GetArrayLength());
        foreach (var v in vectors.RootElement.EnumerateArray())
        {
            var name = v.GetProperty("name").GetString();
            var canonical = Canonical(v.GetProperty("input").GetString()!);
            Assert.AreEqual(v.GetProperty("canonical").GetString(), canonical, name);
            var digest = canonical is null ? null : Convert.ToHexStringLower(
                SHA256.HashData(Encoding.UTF8.GetBytes("aura.synthetic.v1\n" + canonical)));
            Assert.AreEqual(v.GetProperty("digest").GetString(), digest, name);
            var d = v.GetProperty("decision");
            var id = v.GetProperty("request_id").GetString();
            bool allow = v.GetProperty("scope").GetString() == "synthetic" && digest != null && Text(id)
                && d.EnumerateObject().Count() == 4 && d.GetProperty("request_id").GetString() == id
                && d.GetProperty("digest").GetString() == digest
                && d.GetProperty("understood").ValueKind == JsonValueKind.True
                && d.GetProperty("consent").GetString() == "allow once";
            Assert.AreEqual(v.GetProperty("expected").GetString(), allow ? "would grant" : "refuse", name);
        }
    }
}
