namespace Aura.Core.Tests;

/// <summary>New lines and lists in the chat box, as the Mac app makes them (ComposerTextTests.swift:
/// the same cases). "|" is the caret.</summary>
[TestClass]
public sealed class ComposerTests
{
    private static (string Text, int Caret) At(string marked) => (marked.Replace("|", "", StringComparison.Ordinal), marked.IndexOf('|', StringComparison.Ordinal));

    private static string All(ComposerText.ListKind kind, string text) => ComposerText.Applying(ComposerText.List(kind, text, 0, text.Length), text);

    [TestMethod]
    [DataRow("One.|", "One.\n")]
    [DataRow("One.| Two.", "One.\n Two.")]
    [DataRow("- milk|", "- milk\n- ")]
    [DataRow("  * milk|", "  * milk\n  * ")]
    [DataRow("1. first|", "1. first\n2. ")]
    [DataRow("a\n9) nine|", "a\n9) nine\n10) ")]
    [DataRow("- milk\n- |", "- milk\n")]
    [DataRow("1. |", "")]
    [DataRow("|- milk", "\n- milk")]
    [DataRow("-5 degrees|", "-5 degrees\n")]
    [DataRow("Café 🙂|", "Café 🙂\n")]
    public void ANewLineGoesOnWithAList(string marked, string after)
    {
        var (text, caret) = At(marked);
        Assert.AreEqual(after, ComposerText.Applying(ComposerText.NewLine(text, caret, 0), text));
    }

    [TestMethod]
    [DataRow("One.|", "One.\n\n")]
    [DataRow("One.\n|", "One.\n\n")]
    [DataRow("One.\n\n|", "One.\n\n")]
    [DataRow("|", "")]
    public void AParagraphLeavesOneEmptyLine(string marked, string after)
    {
        var (text, caret) = At(marked);
        Assert.AreEqual(after, ComposerText.Applying(ComposerText.NewParagraph(text, caret, 0), text));
    }

    [TestMethod]
    public void ANestedListKeepsItsLevels()
    {
        const string text = "- fruit\n  - apple\n  - pear\n- tea";
        Assert.AreEqual("1. fruit\n  1. apple\n  2. pear\n2. tea", All(ComposerText.ListKind.Numbers, text));
        Assert.AreEqual("fruit\n  apple\n  pear\ntea", All(ComposerText.ListKind.Bullets, text));
    }

    [TestMethod]
    public void ListsAreMadeAndUnmade()
    {
        const string text = "milk\neggs\n\ntea";
        var bullets = All(ComposerText.ListKind.Bullets, text);
        Assert.AreEqual("- milk\n- eggs\n\n- tea", bullets);
        Assert.AreEqual("1. milk\n2. eggs\n\n3. tea", All(ComposerText.ListKind.Numbers, bullets));
        Assert.AreEqual(text, All(ComposerText.ListKind.Bullets, bullets));
        Assert.AreEqual("a\n- b", ComposerText.Applying(ComposerText.List(ComposerText.ListKind.Bullets, "a\nb", 3, 0), "a\nb"));
        Assert.AreEqual("1. ", ComposerText.Applying(ComposerText.List(ComposerText.ListKind.Numbers, "", 0, 0), ""));
    }

    [TestMethod]
    public void ASelectionIsReplacedByTheNewLineAndALineEndIsNeverSplit()
    {
        // What is selected goes, as when typing over it.
        Assert.AreEqual("One\nThree", ComposerText.Applying(ComposerText.NewLine("One Two Three", 3, 5), "One Two Three"));
        // The box on Windows ends its lines with a return and a line feed: the app gives the text
        // with line feeds alone, and counts the caret in that text.
        Assert.AreEqual((4, "a\nb\n"), ComposerText.Plain("a\r\nb\r\n", 6));
        Assert.AreEqual(6, ComposerText.Raw("a\r\nb\r\n", 4));
        Assert.AreEqual(1, ComposerText.Raw("a\r\nb", 1));
        Assert.AreEqual((1, "a\nb"), ComposerText.Plain("a\r\nb", 2));  // between the two: before the line's end
    }
}
