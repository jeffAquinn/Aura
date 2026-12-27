using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using Aura.Client;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>Small things every window here uses.</summary>
internal static class Ui
{
    public static readonly FontFamily Mono = new("Cascadia Mono, Consolas");

    /// <summary>A colour of the Windows theme in use, or the one given where the theme has none by that name.</summary>
    public static Brush Paint(string key, Brush otherwise) => Application.Current.TryFindResource(key) as Brush ?? otherwise;

    public static Brush Dim => Paint("TextFillColorSecondaryBrush", SystemColors.GrayTextBrush);

    public static Brush Trouble => Paint("SystemFillColorCriticalBrush", Brushes.Firebrick);

    public static Brush Line => Paint("CardStrokeColorDefaultBrush", SystemColors.ActiveBorderBrush);

    public static TextBlock Text(string text, double size = 14, bool dim = false, bool bold = false)
    {
        var block = new TextBlock { Text = text, FontSize = size, TextWrapping = TextWrapping.Wrap };
        if (dim)
        {
            block.Foreground = Dim;
        }
        if (bold)
        {
            block.FontWeight = FontWeights.SemiBold;
        }
        return block;
    }

    public static Button Button(string text, Action pressed)
    {
        var button = new Button { Content = text, Padding = new Thickness(14, 6, 14, 6), Margin = new Thickness(0, 0, 8, 0) };
        button.Click += (_, _) => pressed();
        return button;
    }

    /// <summary>Text the person can select and copy, and can't change.</summary>
    public static TextBox Shown(string text = "") => new()
    {
        Text = text,
        IsReadOnly = true,
        TextWrapping = TextWrapping.Wrap,
        AcceptsReturn = true,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        FontFamily = Mono,
        FontSize = 13,
    };

    /// <summary>For text a person reads in a box: quotes, `&`, `<`, `+` and letters of other
    /// languages as themselves. It is never put into a page, so nothing needs escaping for one.</summary>
    private static readonly JsonSerializerOptions Readable = new() { WriteIndented = true, Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    public static string Pretty(JsonElement value)
    {
        var text = JsonSerializer.Serialize(value, Readable);
        return text.Length > 6000 ? text[..6000] + "\n…" : text;
    }

    /// <summary>A time as the server wrote it, in this machine's own hours where it can be read.</summary>
    public static string When(string written) =>
        DateTimeOffset.TryParse(written, System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.AssumeUniversal, out var at)
            ? at.ToLocalTime().ToString("yyyy-MM-dd HH:mm", System.Globalization.CultureInfo.InvariantCulture)
            : written;
}

/// <summary>The server, for the windows that ask it one thing and show the answer. Every request
/// goes through the link, built by the core, like the stores' own.</summary>
internal sealed class Server(ServerLink link, Requests asks)
{
    public Requests Asks => asks;

    /// <summary>The answer read as its type, or a sentence saying why there is none.</summary>
    public async Task<(T? Value, string? Trouble)> Read<T>(Func<Request> build) where T : class
    {
        var (answer, trouble) = await Send(build);
        if (answer is null)
        {
            return (null, trouble);
        }
        if (!answer.Succeeded)
        {
            return (null, Refusal.Read(answer.Status, answer.Body).Sentence);
        }
        try
        {
            return (Wire.Read<T>(answer.Body), null);
        }
        catch (JsonException)
        {
            return (null, "The server's answer couldn't be read.");
        }
    }

    /// <summary>The answer as it came, whatever its status, or a sentence where none came.</summary>
    public async Task<(Answer? Answer, string? Trouble)> Send(Func<Request> build)
    {
        try
        {
            return (await link.Send(build()), null);
        }
        catch (ArgumentException refusal)
        {
            return (null, refusal.Message);  // the core would not write it into a request: nothing was sent
        }
        catch (LinkException fault)
        {
            return (null, fault.Message);
        }
    }
}
