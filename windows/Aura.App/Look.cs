using System.IO;
using System.Text.Json;
using System.Windows.Media;

namespace Aura.Desktop;

/// <summary>How the chat looks, as the person set it in Settings: the Mac app's Appearance and
/// Your Profile. It is kept on this PC only, in the person's own app-data folder, and is never
/// sent to the server or a model. A file that can't be read is the defaults.</summary>
internal sealed record Look
{
    public string Font { get; init; } = "system";
    public double TextSize { get; init; } = 15;
    public double Padding { get; init; } = 14;
    public string UserBubble { get; init; } = "#4F46E5";
    public string AuraBubble { get; init; } = "#7C4DFF";
    /// <summary>Empty: the Windows theme's own text colour.</summary>
    public string UserText { get; init; } = "";
    public string AuraText { get; init; } = "";
    public double BubbleTransparency { get; init; } = 0.75;
    public double TextTransparency { get; init; }
    public string Avatar { get; init; } = "small";
    /// <summary>The person's picture, copied into the app's own folder, or empty.</summary>
    public string AvatarFile { get; init; } = "";

    public static readonly (string Id, string Name, string Family)[] Fonts =
    [
        ("system", "System", "Segoe UI Variable Text, Segoe UI"), ("serif", "Serif (Cambria)", "Cambria"), ("mono", "Monospaced", "Cascadia Mono, Consolas"),
        ("georgia", "Georgia", "Georgia"), ("calibri", "Calibri", "Calibri"), ("verdana", "Verdana", "Verdana"),
    ];

    /// <summary>The Mac's ten swatches, by name. The first stands for the usual colour of the row it is in.</summary>
    public static readonly (string Name, string Hex)[] Swatches =
    [
        ("Usual", ""), ("White", "#FFFFFF"), ("Black", "#000000"), ("Violet", "#7C4DFF"), ("Indigo", "#4F46E5"), ("Teal", "#0E7C7E"),
        ("Green", "#1F7A3D"), ("Orange", "#B35400"), ("Pink", "#D6336C"), ("Graphite", "#5B6270"),
    ];

    public static Look Now { get; private set; } = Read();

    public static event Action? Changed;

    private static string Folder => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Aura");

    private static string Kept => Path.Combine(Folder, "look.json");

    /// <summary>Make one change, keep it, and tell the windows that show it. A change that can't be
    /// written to disk still shows until the app closes.</summary>
    public static void Set(Func<Look, Look> change)
    {
        Now = change(Now).Checked();
        try
        {
            Directory.CreateDirectory(Folder);
            File.WriteAllText(Kept, JsonSerializer.Serialize(Now));
        }
        catch (Exception fault) when (fault is IOException or UnauthorizedAccessException)
        {
        }
        Changed?.Invoke();
    }

    private static Look Read()
    {
        try
        {
            return File.Exists(Kept) ? (JsonSerializer.Deserialize<Look>(File.ReadAllText(Kept)) ?? new Look()).Checked() : new Look();
        }
        catch (Exception fault) when (fault is IOException or UnauthorizedAccessException or JsonException or NotSupportedException)
        {
            return new Look();
        }
    }

    /// <summary>Every value inside what Settings offers, whatever the file held.</summary>
    private Look Checked() => this with
    {
        Font = Fonts.Any(font => font.Id == Font) ? Font : "system",
        TextSize = Within(TextSize, 11, 22, 15),
        Padding = Within(Padding, 8, 28, 14),
        UserBubble = Colour(UserBubble) is null ? "#4F46E5" : UserBubble,
        AuraBubble = Colour(AuraBubble) is null ? "#7C4DFF" : AuraBubble,
        UserText = Colour(UserText) is null ? "" : UserText,
        AuraText = Colour(AuraText) is null ? "" : AuraText,
        BubbleTransparency = Within(BubbleTransparency, 0, 1, 0.75),
        TextTransparency = Within(TextTransparency, 0, 0.9, 0),
        Avatar = Avatar is "small" or "medium" or "large" ? Avatar : "small",
        AvatarFile = AvatarFile ?? "",
    };

    private static double Within(double value, double least, double most, double otherwise) =>
        double.IsFinite(value) ? Math.Clamp(value, least, most) : otherwise;

    /// <summary>A colour written as #RRGGBB, or nothing.</summary>
    public static Color? Colour(string? hex) =>
        hex is { Length: 7 } && hex[0] == '#' && hex[1..].All(char.IsAsciiHexDigit)
            ? Color.FromRgb(Convert.ToByte(hex[1..3], 16), Convert.ToByte(hex[3..5], 16), Convert.ToByte(hex[5..7], 16))
            : null;

    public FontFamily Family => new(Fonts.First(font => font.Id == Font).Family);

    /// <summary>The Mac's three portrait sizes.</summary>
    public double AvatarPoints => Avatar switch { "large" => 46, "medium" => 38, _ => 30 };

    public Brush Bubble(bool mine)
    {
        var colour = Colour(mine ? UserBubble : AuraBubble) ?? Colors.SlateBlue;
        var brush = new SolidColorBrush(Color.FromArgb((byte)Math.Round(255 * (1 - BubbleTransparency)), colour.R, colour.G, colour.B));
        brush.Freeze();
        return brush;
    }

    /// <summary>The text's own colour where one is set, otherwise the theme's; either way as faint as Text transparency says.</summary>
    public Brush Text(bool mine) => OwnText(mine) ?? Ui.Primary;

    /// <summary>The text's colour where Settings gives it one, or nothing: the text then follows the
    /// Windows theme by itself, through a change of light and dark too.</summary>
    public Brush? OwnText(bool mine)
    {
        if (Colour(mine ? UserText : AuraText) is not { } colour)
        {
            if (TextTransparency <= 0 || Ui.Primary is not SolidColorBrush theme)
            {
                return null;
            }
            colour = theme.Color;
        }
        var brush = new SolidColorBrush(Color.FromArgb((byte)Math.Round(255 * (1 - TextTransparency)), colour.R, colour.G, colour.B));
        brush.Freeze();
        return brush;
    }

    /// <summary>The person's picture, read whole and closed, or nothing where none is set or it can't be read.</summary>
    public ImageSource? Picture()
    {
        if (AvatarFile.Length == 0)
        {
            return null;
        }
        if (read.File != AvatarFile)
        {
            read = (AvatarFile, Decode(AvatarFile));  // once for each file, not once for each bubble
        }
        return read.Picture;
    }

    private static (string File, ImageSource? Picture) read = ("", null);

    /// <summary>A picture file decoded, or nothing where it isn't there or isn't a picture Windows can read.</summary>
    private static ImageSource? Decode(string file)
    {
        try
        {
            if (!File.Exists(file))
            {
                return null;
            }
            var picture = new System.Windows.Media.Imaging.BitmapImage();
            picture.BeginInit();
            picture.UriSource = new Uri(file);
            picture.DecodePixelWidth = 256;
            picture.CacheOption = System.Windows.Media.Imaging.BitmapCacheOption.OnLoad;
            picture.CreateOptions = System.Windows.Media.Imaging.BitmapCreateOptions.IgnoreImageCache;
            picture.EndInit();
            picture.Freeze();
            return picture;
        }
        catch (Exception fault) when (fault is not OutOfMemoryException)
        {
            return null;  // a damaged picture throws many kinds of fault: none of them is the chat's end
        }
    }

    /// <summary>Copy a picture the person chose into the app's own folder and use it. 20 MB at most,
    /// as on the Mac. Returns why not, or nothing.</summary>
    public static string? ChooseAvatar(string from)
    {
        try
        {
            if (new FileInfo(from).Length > 20 * 1024 * 1024)
            {
                return "Choose an image smaller than 20 MB.";
            }
            var kind = Path.GetExtension(from).ToLowerInvariant();
            if (kind is not (".png" or ".jpg" or ".jpeg" or ".gif" or ".bmp" or ".tif" or ".tiff"))
            {
                return "That file is not a supported image.";
            }
            Directory.CreateDirectory(Path.Combine(Folder, "Profile"));
            var to = Path.Combine(Folder, "Profile", $"avatar-{DateTime.UtcNow.Ticks}{kind}");  // a new name each time, so the picture shown is never an older one
            File.Copy(from, to, overwrite: true);
            if (Decode(to) is null)
            {
                File.Delete(to);  // nothing was changed: the picture the person had stays
                return "That file is not a supported image.";
            }
            var earlier = Now.AvatarFile;
            Set(look => look with { AvatarFile = to });
            Forget(earlier);
            return null;
        }
        catch (Exception fault) when (fault is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        {
            return $"Windows couldn't copy the picture: {fault.Message}";
        }
    }

    public static void RemoveAvatar()
    {
        var earlier = Now.AvatarFile;
        Set(look => look with { AvatarFile = "" });
        Forget(earlier);
    }

    /// <summary>Delete a picture the app copied, and only one inside its own Profile folder.</summary>
    private static void Forget(string file)
    {
        try
        {
            if (file.Length > 0 && Path.GetDirectoryName(Path.GetFullPath(file)) == Path.Combine(Folder, "Profile"))
            {
                File.Delete(file);
            }
        }
        catch (Exception fault) when (fault is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        {
        }
    }
}
