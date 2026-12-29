using System.Globalization;
using System.Text.RegularExpressions;

namespace Aura.Core;

/// <summary>New lines and lists in the chat box, as the Mac app makes them (ComposerText.swift). Each
/// edit is given as a range to replace, so the box's own editor makes it and undo goes on as with
/// typing. Places are counted as the text's own (UTF-16), in text whose lines end with a line feed.</summary>
public static class ComposerText
{
    /// <summary>Replace <see cref="Length"/> characters from <see cref="Start"/> with <see cref="Text"/>.</summary>
    public readonly record struct Edit(int Start, int Length, string Text);

    public enum ListKind
    {
        Bullets,
        Numbers,
    }

    private static readonly Regex Item = new(@"^([ \t]*)(?:([-*•])|([0-9]{1,3})([.)]))[ \t]+", RegexOptions.CultureInvariant);

    /// <summary>A new line at the caret. In a list it starts the next item; on an empty item it ends the list.</summary>
    public static Edit NewLine(string text, int start, int length)
    {
        var (lineStart, lineLength) = Lines(text, start, 0);
        var content = text.Substring(lineStart, lineLength).Trim('\n');
        var mark = Item.Match(content);
        if (!mark.Success || start < lineStart + mark.Length)
        {
            return new Edit(start, length, "\n");
        }
        if (string.IsNullOrWhiteSpace(content[mark.Length..]))
        {
            return new Edit(lineStart, content.Length, "");
        }
        var indent = mark.Groups[1].Value;
        if (mark.Groups[2].Success)
        {
            return new Edit(start, length, $"\n{indent}{mark.Groups[2].Value} ");
        }
        var next = int.Parse(mark.Groups[3].Value, CultureInfo.InvariantCulture) + 1;
        return new Edit(start, length, $"\n{indent}{next.ToString(CultureInfo.InvariantCulture)}{mark.Groups[4].Value} ");
    }

    /// <summary>An empty line at the caret, never more than one.</summary>
    public static Edit NewParagraph(string text, int start, int length)
    {
        var have = start == 0 ? 2 : text[..start].Reverse().TakeWhile(letter => letter == '\n').Count();
        return new Edit(start, length, new string('\n', Math.Max(0, 2 - have)));
    }

    /// <summary>Makes the selected lines (or the caret's line) a list. Lines already in that kind of list leave it.</summary>
    public static Edit List(ListKind kind, string text, int start, int length)
    {
        var (from, count) = Lines(text, start, length);
        if (count > 0 && text[from + count - 1] == '\n')
        {
            count--;
        }
        var lines = text.Substring(from, count).Split('\n');
        var group = kind == ListKind.Bullets ? 2 : 3;
        var filled = lines.Where(line => !string.IsNullOrWhiteSpace(line)).ToArray();
        var leaving = filled.Length > 0 && filled.All(line => Item.Match(line) is { Success: true } found && found.Groups[group].Success);
        var numbers = new List<(string Indent, int Last)>();  // one count for each level of a nested list
        var made = lines.Select(line =>
        {
            if (string.IsNullOrWhiteSpace(line) && lines.Length > 1)
            {
                return line;
            }
            var found = Item.Match(line);
            var bare = found.Success ? line[found.Length..] : line;
            var indent = found.Success ? found.Groups[1].Value : "";
            if (leaving)
            {
                return indent + bare;
            }
            if (kind == ListKind.Bullets)
            {
                return $"{indent}- {bare}";
            }
            while (numbers.Count > 0 && numbers[^1].Indent.Length > indent.Length)
            {
                numbers.RemoveAt(numbers.Count - 1);
            }
            if (numbers.Count == 0 || numbers[^1].Indent.Length != indent.Length)
            {
                numbers.Add((indent, 0));
            }
            numbers[^1] = (numbers[^1].Indent, numbers[^1].Last + 1);
            return $"{indent}{numbers[^1].Last.ToString(CultureInfo.InvariantCulture)}. {bare}";
        });
        return new Edit(from, count, string.Join('\n', made));
    }

    public static string Applying(Edit edit, string text) => string.Concat(text.AsSpan(0, edit.Start), edit.Text, text.AsSpan(edit.Start + edit.Length));

    /// <summary>A box's text with line feeds alone where it has a return and a line feed, and a place
    /// in the box's text as a place in that. A place between the two is the one before them.</summary>
    public static (int Place, string Text) Plain(string raw, int place)
    {
        var before = raw[..Math.Clamp(place, 0, raw.Length)];
        var cut = before.EndsWith('\r') && place < raw.Length && raw[place] == '\n' ? 1 : 0;
        return (before.Replace("\r\n", "\n", StringComparison.Ordinal).Length - cut, raw.Replace("\r\n", "\n", StringComparison.Ordinal));
    }

    /// <summary>A place in the plain text, as a place in the box's own.</summary>
    public static int Raw(string raw, int plain)
    {
        var (at, seen) = (0, 0);
        while (at < raw.Length && seen < plain)
        {
            at += raw[at] == '\r' && at + 1 < raw.Length && raw[at + 1] == '\n' ? 2 : 1;
            seen++;
        }
        return at;
    }

    /// <summary>The whole lines a range touches, each with the line feed that ends it.</summary>
    private static (int Start, int Length) Lines(string text, int start, int length)
    {
        var from = start == 0 ? 0 : text.LastIndexOf('\n', start - 1) + 1;
        var last = length > 0 ? start + length - 1 : start;
        var end = last < text.Length ? text.IndexOf('\n', last) : -1;
        return (from, (end < 0 ? text.Length : end + 1) - from);
    }
}
