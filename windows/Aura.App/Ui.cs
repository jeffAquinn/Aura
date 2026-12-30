using System.IO;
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

    /// <summary>Windows' own icons (Segoe Fluent Icons on Windows 11, Segoe MDL2 Assets before it).</summary>
    public static readonly FontFamily Icons = new("Segoe Fluent Icons, Segoe MDL2 Assets");

    public const string IconSend = "\uE74A", IconStop = "\uE71A", IconCompose = "\uE70F", IconMore = "\uE712", IconList = "\uE8FD",
        IconModel = "\uE950", IconChat = "\uE8BD", IconOpen = "\uE73E", IconFolder = "\uE8B7", IconArchive = "\uE7B8", IconRestore = "\uE7A7", IconDelete = "\uE74D",
        IconMemory = "\uE964", IconPerson = "\uE77B", IconCopy = "\uE8C8", IconOffline = "\uE945";

    public static Brush Accent => Paint("AccentFillColorDefaultBrush", SystemColors.HighlightBrush);

    public static Brush Primary => Paint("TextFillColorPrimaryBrush", SystemColors.ControlTextBrush);

    public static Brush Surface => Paint("CardBackgroundFillColorDefaultBrush", Brushes.Transparent);

    /// <summary>The colours of the Mac app's bubbles, as it ships them: the person's in indigo and
    /// Aura's in violet, each a quarter solid, so the text keeps the theme's own colour.</summary>
    public static readonly Brush UserBubble = Frozen(Color.FromArgb(0x40, 0x4F, 0x46, 0xE5));
    public static readonly Brush AuraBubble = Frozen(Color.FromArgb(0x40, 0x7C, 0x4D, 0xFF));
    public static readonly Brush Go = Frozen(Color.FromRgb(0x2E, 0xA0, 0x43));
    public static readonly Brush Wait = Frozen(Color.FromRgb(0xE0, 0x8A, 0x00));
    public static readonly Brush Faint = Frozen(Color.FromArgb(0x59, 0x80, 0x80, 0x80));

    private static SolidColorBrush Frozen(Color color)
    {
        var brush = new SolidColorBrush(color);
        brush.Freeze();
        return brush;
    }

    public static TextBlock Glyph(string icon, double size = 15) => new()
    {
        Text = icon,
        FontFamily = Icons,
        FontSize = size,
        HorizontalAlignment = HorizontalAlignment.Center,
        VerticalAlignment = VerticalAlignment.Center,
    };

    /// <summary>A button drawn as its content alone, on a background of its own with rounded corners.</summary>
    private static ControlTemplate Bare(double radius)
    {
        var border = new FrameworkElementFactory(typeof(Border));
        border.SetValue(Border.CornerRadiusProperty, new CornerRadius(radius));
        border.SetBinding(Border.BackgroundProperty, new System.Windows.Data.Binding("Background") { RelativeSource = System.Windows.Data.RelativeSource.TemplatedParent });
        border.SetBinding(Border.PaddingProperty, new System.Windows.Data.Binding("Padding") { RelativeSource = System.Windows.Data.RelativeSource.TemplatedParent });
        var content = new FrameworkElementFactory(typeof(ContentPresenter));
        content.SetBinding(FrameworkElement.HorizontalAlignmentProperty, new System.Windows.Data.Binding("HorizontalContentAlignment") { RelativeSource = System.Windows.Data.RelativeSource.TemplatedParent });
        content.SetValue(FrameworkElement.VerticalAlignmentProperty, VerticalAlignment.Center);
        border.AppendChild(content);
        return new ControlTemplate(typeof(Button)) { VisualTree = border };
    }

    /// <summary>A button with no frame: its content, a faint background under the pointer, and
    /// fainter content while it can't be pressed.</summary>
    public static Button Plain(object content, string tip, Action pressed, double radius = 6)
    {
        var button = new Button
        {
            Content = content,
            ToolTip = tip,
            Template = Bare(radius),
            Background = Brushes.Transparent,
            Foreground = Primary,
            Padding = new Thickness(0),
            HorizontalContentAlignment = HorizontalAlignment.Center,
            Cursor = System.Windows.Input.Cursors.Hand,
            FocusVisualStyle = null,
        };
        System.Windows.Automation.AutomationProperties.SetName(button, tip);
        button.Click += (_, _) => pressed();
        button.MouseEnter += (_, _) => button.Background = Faint;
        button.MouseLeave += (_, _) => button.Background = Brushes.Transparent;
        button.IsEnabledChanged += (_, _) => button.Opacity = button.IsEnabled ? 1 : 0.4;
        return button;
    }

    /// <summary>One of the header's controls: every icon the same size and weight, as on the Mac.</summary>
    public static Button HeaderIcon(string icon, string tip, Action pressed)
    {
        var glyph = Glyph(icon);
        glyph.Opacity = 0.72;
        var button = Plain(glyph, tip, pressed);
        (button.Width, button.Height) = (28, 28);
        return button;
    }

    /// <summary>The chat box's round buttons: a white icon on the accent colour, grey while it can't be pressed.</summary>
    public static Button Round(string icon, string tip, Action pressed)
    {
        var glyph = Glyph(icon, 12);
        glyph.Foreground = Brushes.White;
        glyph.FontWeight = FontWeights.Bold;
        var button = new Button
        {
            Content = glyph,
            ToolTip = tip,
            Template = Bare(14),
            Background = Accent,
            Width = 28,
            Height = 28,
            Margin = new Thickness(3, 0, 3, 0),
            Padding = new Thickness(0),
            HorizontalContentAlignment = HorizontalAlignment.Center,
            VerticalAlignment = VerticalAlignment.Bottom,
            Cursor = System.Windows.Input.Cursors.Hand,
        };
        System.Windows.Automation.AutomationProperties.SetName(button, tip);
        button.Click += (_, _) => pressed();
        button.IsEnabledChanged += (_, _) => button.Background = button.IsEnabled ? Accent : Faint;
        return button;
    }

    /// <summary>Put text on the clipboard. Another program can be holding the clipboard open, and
    /// Windows then refuses: that is said, and is never the app's end.</summary>
    public static void Copy(string text)
    {
        try
        {
            Clipboard.SetDataObject(text, copy: true);
        }
        catch (Exception fault) when (fault is System.Runtime.InteropServices.ExternalException)
        {
            MessageBox.Show(Application.Current.MainWindow, "Windows didn't let Aura use the clipboard just now: another program is holding it. Try again.", "Aura", MessageBoxButton.OK, MessageBoxImage.Information);
        }
    }

    /// <summary>The artwork the Mac app is built with (assets/ at the top of the checkout), found from
    /// where the app runs. The app is run from its checkout today, so the pictures are read from
    /// there and not copied into the build; where the folder isn't found, every picture has a drawn
    /// stand-in.</summary>
    private static readonly string? Assets = FindAssets();

    private static string? FindAssets()
    {
        for (var folder = new DirectoryInfo(AppContext.BaseDirectory); folder is not null; folder = folder.Parent)
        {
            var assets = Path.Combine(folder.FullName, "assets");
            if (File.Exists(Path.Combine(assets, "Aura.png")) && Directory.Exists(Path.Combine(folder.FullName, "windows", "Aura.App")))  // Aura's own checkout, not any folder beside a "windows"
            {
                return assets;
            }
        }
        return null;
    }

    private static readonly Dictionary<string, ImageSource?> Pictures = [];

    /// <summary>One of the pictures, read once at the width asked for, or null where it isn't there
    /// or isn't a picture. The file is read whole and closed: nothing is left open in the checkout.</summary>
    public static ImageSource? Picture(string name, int width)
    {
        var key = $"{name}@{width}";
        if (Pictures.TryGetValue(key, out var held))
        {
            return held;
        }
        ImageSource? read = null;
        try
        {
            if (Assets is not null && File.Exists(Path.Combine(Assets, name)))
            {
                var picture = new System.Windows.Media.Imaging.BitmapImage();
                picture.BeginInit();
                picture.UriSource = new Uri(Path.Combine(Assets, name));
                picture.DecodePixelWidth = width;
                picture.CacheOption = System.Windows.Media.Imaging.BitmapCacheOption.OnLoad;
                picture.EndInit();
                picture.Freeze();
                read = picture;
            }
        }
        catch (Exception fault) when (fault is IOException or NotSupportedException or UnauthorizedAccessException or System.Runtime.InteropServices.COMException or ArgumentException)
        {
        }
        return Pictures[key] = read;
    }

    /// <summary>Aura's portrait, as the Mac app's avatar: 256 points across is enough for every circle here.</summary>
    public static ImageSource? Avatar => Picture("Aura.png", 256);

    /// <summary>Aura's name written in stars, for the centre of the header.</summary>
    public static ImageSource? Wordmark => Picture("Header.png", 480);

    /// <summary>A portrait's place: a circle. Aura's holds her picture; without the picture, and for
    /// the person, a mark stands in (her sparkle, as on the Mac where no picture is set).</summary>
    public static Border Portrait(double size, bool aura)
    {
        if (aura && Avatar is { } picture)
        {
            return new Border
            {
                Width = size,
                Height = size,
                CornerRadius = new CornerRadius(size / 2),
                Background = new ImageBrush(picture) { Stretch = Stretch.UniformToFill },
                VerticalAlignment = VerticalAlignment.Center,
            };
        }
        if (!aura && Look.Now.Picture() is { } own)
        {
            return new Border
            {
                Width = size,
                Height = size,
                CornerRadius = new CornerRadius(size / 2),
                Background = new ImageBrush(own) { Stretch = Stretch.UniformToFill },
                VerticalAlignment = VerticalAlignment.Center,
            };
        }
        var mark = aura
            ? new TextBlock { Text = "✦", FontSize = size * 0.56, HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center, Foreground = Brushes.White }
            : Glyph(IconPerson, size * 0.5);
        if (!aura)
        {
            mark.Foreground = Brushes.White;
        }
        return new Border
        {
            Width = size,
            Height = size,
            CornerRadius = new CornerRadius(size / 2),
            Background = aura ? Frozen(Color.FromRgb(0x7C, 0x4D, 0xFF)) : Frozen(Color.FromRgb(0x4F, 0x46, 0xE5)),
            Child = mark,
            VerticalAlignment = VerticalAlignment.Center,
        };
    }

    /// <summary>A section of a form, as the Mac's grouped forms: a small heading over a rounded card.</summary>
    public static StackPanel Section(string title, params UIElement?[] body)
    {
        var inside = new StackPanel();
        foreach (var one in body)
        {
            if (one is not null)
            {
                inside.Children.Add(one);
            }
        }
        var all = new StackPanel { Margin = new Thickness(0, 0, 0, 18) };
        var head = Text(title, 12.5, dim: true, bold: true);
        head.Margin = new Thickness(4, 0, 0, 6);
        all.Children.Add(head);
        all.Children.Add(new Border { Child = inside, Padding = new Thickness(14, 10, 14, 12), CornerRadius = new CornerRadius(10), Background = Surface, BorderBrush = Line, BorderThickness = new Thickness(1) });
        return all;
    }

    /// <summary>The card's inner panel, to add rows to later.</summary>
    public static StackPanel Body(StackPanel section) => (StackPanel)((Border)section.Children[1]).Child;

    /// <summary>One row of a form: what it is at the left, its control at the right, and a note under both.</summary>
    public static FrameworkElement Row(string label, UIElement? control, string? note = null)
    {
        var line = new DockPanel { LastChildFill = true };
        if (control is FrameworkElement right)
        {
            right.VerticalAlignment = VerticalAlignment.Center;
            DockPanel.SetDock(right, Dock.Right);
            line.Children.Add(right);
        }
        var name = Text(label, 13.5);
        name.VerticalAlignment = VerticalAlignment.Center;
        name.Margin = new Thickness(0, 0, 12, 0);
        line.Children.Add(name);
        var all = new StackPanel { Margin = new Thickness(0, 5, 0, 5) };
        all.Children.Add(line);
        if (note is { Length: > 0 })
        {
            all.Children.Add(Note(note));
        }
        return all;
    }

    public static TextBlock Note(string text)
    {
        var note = Text(text, 12, dim: true);
        note.Margin = new Thickness(0, 3, 0, 3);
        return note;
    }

    /// <summary>A line that says something needs the person's attention.</summary>
    public static TextBlock Warn(string text)
    {
        var note = Text(text, 12.5);
        note.Foreground = Wait;
        note.Margin = new Thickness(0, 3, 0, 3);
        return note;
    }

    /// <summary>A small button for a row of a form.</summary>
    public static Button Small(string text, Action pressed)
    {
        var button = new Button { Content = text, Padding = new Thickness(10, 3, 10, 3), Margin = new Thickness(6, 0, 0, 0), FontSize = 12.5 };
        button.Click += (_, _) => pressed();
        return button;
    }

    /// <summary>A thin line between two rows of one card.</summary>
    public static Border Rule() => new() { Height = 1, Background = Line, Margin = new Thickness(0, 6, 0, 6) };

    /// <summary>A slider with its value written beside it, as the Mac's. The change is told once the
    /// person lets go or steps it with the keys, not at every point on the way.</summary>
    public static FrameworkElement Slide(double least, double most, double step, double now, Func<double, string> written, Action<double> changed)
    {
        var value = Text(written(now), 12, dim: true);
        value.Width = 46;
        value.TextAlignment = TextAlignment.Right;
        value.VerticalAlignment = VerticalAlignment.Center;
        var slider = new Slider { Minimum = least, Maximum = most, TickFrequency = step, IsSnapToTickEnabled = true, SmallChange = step, LargeChange = step, Value = now, Width = 170, VerticalAlignment = VerticalAlignment.Center };
        var told = now;
        void Tell()
        {
            if (slider.Value != told)
            {
                told = slider.Value;
                changed(told);
            }
        }
        slider.ValueChanged += (_, _) =>
        {
            value.Text = written(slider.Value);
            if (!slider.IsMouseCaptureWithin)
            {
                Tell();
            }
        };
        slider.LostMouseCapture += (_, _) => Tell();
        var all = new StackPanel { Orientation = Orientation.Horizontal };
        all.Children.Add(slider);
        all.Children.Add(value);
        return all;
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
