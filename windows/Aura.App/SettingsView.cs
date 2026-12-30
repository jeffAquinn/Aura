using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>Settings, as the Mac app's: one scrolling form, a section for each thing. Appearance
/// and Your Profile are kept on this PC alone. Web sites, Connections, Permissions and Models show
/// what the server holds and open the window that changes it. Keys go to Windows Credential
/// Manager. The Mac's Voice and Aura Audio sections aren't here yet: the Windows app doesn't
/// speak or listen.</summary>
internal sealed class SettingsView : ScrollViewer
{
    /// <summary>The windows a section opens.</summary>
    public sealed record Opens(Action Models, Action Connections, Action Permissions, Action OwnerCheck);

    private readonly Server server;
    private readonly Opens opens;
    private readonly StackPanel all = new() { Margin = new Thickness(18, 16, 18, 16) };
    private readonly StackPanel appearance = new();
    private readonly StackPanel profile = new();
    private readonly StackPanel models = new();
    private readonly StackPanel persona = new();
    private readonly StackPanel developers = new();
    private bool checking;
    private readonly StackPanel sites = new();
    private readonly StackPanel connections = new();
    private readonly StackPanel permissions = new();
    private readonly StackPanel about = new();

    public SettingsView(Server server, ISecretStore keys, Opens opens)
    {
        (this.server, this.opens) = (server, opens);
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
        Content = all;
        all.Children.Add(Ui.Section("Appearance", appearance));
        all.Children.Add(Ui.Section("Your Profile", profile));
        all.Children.Add(Ui.Section("Persona", persona));
        all.Children.Add(Ui.Section("Models", models));
        all.Children.Add(Ui.Section("Claude Code & Codex", developers));
        all.Children.Add(Ui.Section("Web sites", sites));
        all.Children.Add(Ui.Section("Connections", connections));
        all.Children.Add(Ui.Section("Permissions", permissions));
        all.Children.Add(Ui.Section("Keys", new KeysView(keys)));
        all.Children.Add(Ui.Section("Owner check and lost-key recovery",
            Ui.Row("This PC's owner key", Ui.Small("Manage", opens.OwnerCheck),
                "The key in Windows Hello that proves a hold or a release is yours, and the recovery code for a lost key.")));
        all.Children.Add(Ui.Section("Aura's server", about));
        Appearance();
        Profile();
        Loading(persona, models, developers, sites, connections, permissions, about);
        Loaded += async (_, _) => await Load();
    }

    private static void Loading(params StackPanel[] sections)
    {
        foreach (var section in sections)
        {
            section.Children.Clear();
            section.Children.Add(Ui.Note("Loading…"));
        }
    }

    public async Task Load() => await Task.WhenAll(Persona(), Models(), Developers(), Sites(), Connections(), Permissions(), About());

    private async Task Persona(Func<Request>? ask = null)
    {
        var (who, trouble) = await server.Read<Persona>(ask ?? (() => server.Asks.Get("/v1/persona")));
        persona.Children.Clear();
        if (who is null)
        {
            persona.Children.Add(Ui.Warn(trouble ?? "Aura is offline."));
            return;
        }
        persona.Children.Add(Ui.Row("Name", Ui.Text(who.Name, 13, dim: true)));
        if (who.Tone.Length > 0)
        {
            var tone = Ui.Note(who.Tone);
            tone.MaxHeight = 54;
            tone.TextTrimming = TextTrimming.CharacterEllipsis;
            tone.ToolTip = who.Tone;
            persona.Children.Add(tone);
        }
        foreach (var constraint in who.Constraints)
        {
            persona.Children.Add(Ui.Text($"✓  {constraint}", 12.5));
        }
        if (who.Error is { Length: > 0 } error)
        {
            persona.Children.Add(Ui.Warn(error));
        }
        var reset = Ui.Small("Reset to default", async () =>
        {
            if (MessageBox.Show(Window.GetWindow(this), $"Reset {who.Name}'s persona to the default?", "Aura", MessageBoxButton.OKCancel, MessageBoxImage.Question, MessageBoxResult.Cancel) == MessageBoxResult.OK)
            {
                await Persona(server.Asks.ResetPersona);
            }
        });
        reset.IsEnabled = who.History > 0;
        persona.Children.Add(Ui.Row(who.History == 1 ? "1 change so far" : $"{who.History} changes so far", reset));
        persona.Children.Add(Ui.Note($"Ask {who.Name} to change its tone, brevity or style; you approve each change."));
    }

    private async Task Developers(DeveloperEngine? checkedNow = null, string? trouble = null)
    {
        var (listed, why) = await server.Read<Developers>(() => server.Asks.Get("/v1/developer"));
        developers.Children.Clear();
        developers.Children.Add(Ui.Note("Coding requests use your connected Claude Code or Codex account in Aura's isolated Developer container. Cloud chat models are not used here."));
        if (listed is null)
        {
            developers.Children.Add(Ui.Warn(why ?? "Aura is offline."));
            return;
        }
        foreach (var engine in listed.Engines)
        {
            developers.Children.Add(Ui.Rule());
            var check = Ui.Small(checking ? "Checking…" : "Check account", async () =>
            {
                checking = true;
                await Developers();
                var (answer, failed) = await server.Read<DeveloperEngine>(() => server.Asks.CheckDeveloper(engine.Name));
                checking = false;
                await Developers(answer, answer is null ? failed : null);
            });
            check.IsEnabled = !checking && engine.Problem is null;
            developers.Children.Add(Ui.Row(engine.Label, check, engine.Name == "claude" ? "your Claude plan" : "your ChatGPT plan"));
            if (engine.Problem is { Length: > 0 } problem)
            {
                developers.Children.Add(Ui.Warn(Here(problem)));
            }
            else if (engine.CheckMessage is { Length: > 0 } message)
            {
                var said = Ui.Text((engine.CheckState == "verified" ? "✓  " : "⚠  ") + message, 12.5);
                said.Foreground = engine.CheckState == "verified" ? Ui.Go : Ui.Wait;
                developers.Children.Add(said);
            }
            else
            {
                developers.Children.Add(Ui.Note("Configured; run Check account to verify current plan access."));
            }
        }
        if (checking)
        {
            developers.Children.Add(Ui.Note("The first check on this PC builds Aura's Developer container first, which can take several minutes."));
        }
        if (trouble is not null)
        {
            developers.Children.Add(Ui.Warn(trouble));
        }
    }

    /// <summary>The server's advice is written for the Mac. The same advice for this PC, where the
    /// server's words are the ones known; anything else is shown as it came.</summary>
    public static string Here(string problem) => problem switch
    {
        "Start Docker Desktop." => "Docker isn't running in the WSL distro Aura's server runs in.",
        "Docker isn't responding. Restart Docker Desktop." => "Docker isn't responding in the WSL distro Aura's server runs in.",
        "Docker isn't installed." => "Docker isn't installed in the WSL distro Aura's server runs in.",
        "Sign in with your Claude plan in Settings → Keys (run `claude setup-token` in Terminal)." => "Add your Claude sign-in token under Keys below (run \"claude setup-token\" in a terminal to get it).",
        "Sign in to Codex first (run `codex login` in Terminal)." => "Sign in to Codex inside the WSL distro first (run \"codex login\" there).",
        _ => problem,
    };

    // Appearance: every control changes the chat at once.

    private void Appearance()
    {
        var look = Look.Now;
        appearance.Children.Clear();
        dots.Clear();
        var font = new ComboBox { MinWidth = 180 };
        foreach (var (id, name, family) in Look.Fonts)
        {
            font.Items.Add(new ComboBoxItem { Content = name, Tag = id, FontFamily = new FontFamily(family) });
        }
        font.SelectedIndex = Math.Max(0, Array.FindIndex(Look.Fonts, one => one.Id == look.Font));
        font.SelectionChanged += (_, _) => Change(now => now with { Font = (string)((ComboBoxItem)font.SelectedItem).Tag });
        appearance.Children.Add(Ui.Row("Font", font));
        appearance.Children.Add(Ui.Row("Text size", Ui.Slide(11, 22, 1, look.TextSize, value => $"{value:0} pt", value => Change(now => now with { TextSize = value }))));
        appearance.Children.Add(Ui.Row("Message text padding", Ui.Slide(8, 28, 1, look.Padding, value => $"{value:0} pt", value => Change(now => now with { Padding = value }))));
        appearance.Children.Add(Ui.Rule());
        appearance.Children.Add(Ui.Row("Your bubbles", Swatches(look.UserBubble, "#4F46E5", hex => Change(now => now with { UserBubble = hex }))));
        appearance.Children.Add(Ui.Row("Aura's bubbles", Swatches(look.AuraBubble, "#7C4DFF", hex => Change(now => now with { AuraBubble = hex }))));
        appearance.Children.Add(Ui.Row("Your text color", Swatches(look.UserText, "", hex => Change(now => now with { UserText = hex }))));
        appearance.Children.Add(Ui.Row("Aura's text color", Swatches(look.AuraText, "", hex => Change(now => now with { AuraText = hex }))));
        appearance.Children.Add(Ui.Row("Bubble transparency", Ui.Slide(0, 100, 5, Math.Round(look.BubbleTransparency * 100), value => $"{value:0}%", value => Change(now => now with { BubbleTransparency = value / 100 }))));
        appearance.Children.Add(Ui.Row("Text transparency", Ui.Slide(0, 90, 5, Math.Round(look.TextTransparency * 100), value => $"{value:0}%", value => Change(now => now with { TextTransparency = value / 100 }))));
        var avatar = new ComboBox { MinWidth = 120 };
        foreach (var size in new[] { "Small", "Medium", "Large" })
        {
            avatar.Items.Add(new ComboBoxItem { Content = size, Tag = size.ToLowerInvariant() });
        }
        avatar.SelectedIndex = look.Avatar switch { "large" => 2, "medium" => 1, _ => 0 };
        avatar.SelectionChanged += (_, _) => Change(now => now with { Avatar = (string)((ComboBoxItem)avatar.SelectedItem).Tag });
        appearance.Children.Add(Ui.Row("Chat avatar size", avatar));
        appearance.Children.Add(Preview());
        var reset = Ui.Small("Reset Chat Appearance", () =>
        {
            Look.Set(now => new Look { AvatarFile = now.AvatarFile });
            Appearance();
            Profile();
        });
        reset.HorizontalAlignment = HorizontalAlignment.Right;
        appearance.Children.Add(reset);
        appearance.Children.Add(Ui.Note("Kept on this PC only. The window's light or dark colours follow Windows."));
    }

    private Border? preview;

    private void Change(Func<Look, Look> change)
    {
        Look.Set(change);
        if (preview is not null)
        {
            var at = appearance.Children.IndexOf(preview);
            appearance.Children.RemoveAt(at);
            appearance.Children.Insert(at, Preview());
        }
        Mark();
    }

    /// <summary>Two bubbles in the look as it is now, with the Mac preview's own words.</summary>
    private Border Preview()
    {
        var look = Look.Now;
        Border Bubble(string said, bool mine) => new()
        {
            Child = new TextBlock { Text = said, TextWrapping = TextWrapping.Wrap, FontSize = look.TextSize, FontFamily = look.Family, Foreground = look.Text(mine) },
            Padding = new Thickness(look.Padding, Math.Max(6, look.Padding - 5), look.Padding, Math.Max(6, look.Padding - 5)),
            CornerRadius = new CornerRadius(14),
            Background = look.Bubble(mine),
            MaxWidth = 280,
        };
        DockPanel Line(string said, bool mine)
        {
            var row = new DockPanel { Margin = new Thickness(0, 4, 0, 4), HorizontalAlignment = mine ? HorizontalAlignment.Right : HorizontalAlignment.Left };
            var portrait = Ui.Portrait(look.AvatarPoints, aura: !mine);
            portrait.Margin = mine ? new Thickness(8, 0, 0, 0) : new Thickness(0, 0, 8, 0);
            DockPanel.SetDock(portrait, mine ? Dock.Right : Dock.Left);
            row.Children.Add(portrait);
            row.Children.Add(Bubble(said, mine));
            return row;
        }
        var lines = new StackPanel();
        lines.Children.Add(Line("Hi Aura, can you summarise my notes?", mine: true));
        lines.Children.Add(Line("Of course. Your notes cover three things:", mine: false));
        return preview = new Border { Child = lines, Padding = new Thickness(10), Margin = new Thickness(0, 8, 0, 8), CornerRadius = new CornerRadius(8), BorderBrush = Ui.Line, BorderThickness = new Thickness(1) };
    }

    private readonly List<(Button Dot, string Hex, Func<string> Chosen)> dots = [];

    /// <summary>The Mac's row of round swatches. The first is the row's usual colour.</summary>
    private StackPanel Swatches(string now, string usual, Action<string> chosen)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal };
        var held = now;
        foreach (var (name, hex) in Look.Swatches)
        {
            var value = hex.Length == 0 ? usual : hex;
            if (hex.Length > 0 && value == usual)
            {
                continue;  // the usual colour is already the first swatch
            }
            var fill = Look.Colour(value) is { } colour ? new SolidColorBrush(colour) : Ui.Primary;
            var dot = Ui.Plain(new Border { Width = 16, Height = 16, CornerRadius = new CornerRadius(8), Background = fill, BorderBrush = Ui.Line, BorderThickness = new Thickness(1) },
                hex.Length == 0 ? (usual.Length == 0 ? "Automatic" : "Usual") : name, () => { }, radius: 11);
            (dot.Width, dot.Height, dot.Margin) = (22, 22, new Thickness(1, 0, 1, 0));
            dot.BorderThickness = new Thickness(2);
            dot.Click += (_, _) =>
            {
                held = value;
                chosen(value);
            };
            dots.Add((dot, value, () => held));
            row.Children.Add(dot);
        }
        Mark();
        return row;
    }

    /// <summary>A ring around each row's chosen swatch.</summary>
    private void Mark()
    {
        foreach (var (dot, hex, chosen) in dots)
        {
            ((Border)dot.Content).BorderBrush = chosen() == hex ? Ui.Accent : Ui.Line;
            ((Border)dot.Content).BorderThickness = new Thickness(chosen() == hex ? 2.5 : 1);
        }
    }

    private void Profile(string? trouble = null)
    {
        profile.Children.Clear();
        var buttons = new StackPanel { Orientation = Orientation.Horizontal };
        if (Look.Now.AvatarFile.Length > 0)
        {
            buttons.Children.Add(Ui.Small("Remove", () =>
            {
                Look.RemoveAvatar();
                Profile();
                Appearance();
            }));
        }
        buttons.Children.Add(Ui.Small("Choose Avatar", () =>
        {
            var pick = new Microsoft.Win32.OpenFileDialog { Title = "Choose your avatar", Filter = "Pictures|*.png;*.jpg;*.jpeg;*.gif;*.bmp;*.tif;*.tiff" };
            if (pick.ShowDialog(Window.GetWindow(this)) == true)
            {
                Profile(Look.ChooseAvatar(pick.FileName));
                Appearance();
            }
        }));
        var line = new DockPanel();
        var portrait = Ui.Portrait(44, aura: false);
        portrait.Margin = new Thickness(0, 0, 12, 0);
        DockPanel.SetDock(portrait, Dock.Left);
        line.Children.Add(portrait);
        DockPanel.SetDock(buttons, Dock.Right);
        buttons.VerticalAlignment = VerticalAlignment.Center;
        line.Children.Add(buttons);
        var label = Ui.Text("Your avatar", 13.5);
        label.VerticalAlignment = VerticalAlignment.Center;
        line.Children.Add(label);
        profile.Children.Add(line);
        if (trouble is not null)
        {
            profile.Children.Add(Ui.Warn(trouble));
        }
        profile.Children.Add(Ui.Note("The picture is copied to Aura's own folder on this PC (20 MB at most). It identifies you in the chat here; it is not sent to a model or stored in the Vault."));
    }

    // What the server holds.

    private async Task Models()
    {
        var (listed, trouble) = await server.Read<Models>(() => server.Asks.Get("/v1/models"));
        models.Children.Clear();
        models.Children.Add(Ui.Row("Model roles, local and cloud models", Ui.Small("Open Models", opens.Models)));
        if (listed is null)
        {
            models.Children.Add(Ui.Warn(trouble ?? "Aura is offline."));
            return;
        }
        if (listed.Roles.GetValueOrDefault("chat") is { } chat)
        {
            models.Children.Add(Ui.Note($"Chat uses {chat.Model} ({ModelsView.Provider(chat.Provider)})."));
        }
        if (listed.StartupModelProblem is { Length: > 0 } problem)
        {
            models.Children.Add(Ui.Warn(problem));
        }
    }

    private async Task Sites()
    {
        var (listed, trouble) = await server.Read<ApprovedSites>(() => server.Asks.Get("/v1/web/sites"));
        sites.Children.Clear();
        sites.Children.Add(Ui.Note("Aura's Web Reader reads pages only from sites you've allowed. The first read from a new site asks you."));
        if (listed is null)
        {
            sites.Children.Add(Ui.Warn(trouble ?? "Aura is offline."));
            return;
        }
        foreach (var host in listed.Hosts)
        {
            var name = Ui.Text(host, 13);
            name.FontFamily = Ui.Mono;
            var row = new DockPanel { Margin = new Thickness(0, 3, 0, 3) };
            var remove = Ui.Small("Remove", async () =>
            {
                var (answer, why) = await server.Send(() => server.Asks.RemoveSite(host));
                await Sites();
                if (answer is not { Succeeded: true })
                {
                    sites.Children.Add(Ui.Warn(answer is null ? why ?? "" : Refusal.Read(answer.Status, answer.Body).Sentence));
                }
            });
            DockPanel.SetDock(remove, Dock.Right);
            row.Children.Add(remove);
            name.VerticalAlignment = VerticalAlignment.Center;
            row.Children.Add(name);
            sites.Children.Add(row);
        }
        if (listed.Hosts.Count == 0)
        {
            sites.Children.Add(Ui.Text("No sites allowed yet.", 13, dim: true));
        }
        if (listed.Pending.Count > 0)
        {
            sites.Children.Add(Ui.Warn($"{listed.Pending.Count} request(s) to read a site wait. They can't be answered from this app yet."));
        }
    }

    private async Task Connections()
    {
        var (listed, trouble) = await server.Read<IReadOnlyList<Connection>>(() => server.Asks.Get("/v1/connections"));
        connections.Children.Clear();
        if (listed is null)
        {
            connections.Children.Add(Ui.Warn(trouble ?? "Aura is offline."));
            return;
        }
        foreach (var connection in listed)
        {
            connections.Children.Add(Ui.Row(connection.Label, Ui.Small(connection.State == "not_set_up" ? "Set Up" : "Manage", opens.Connections), ConnectionsView.Said(connection)));
        }
        if (listed.Count == 0)
        {
            connections.Children.Add(Ui.Text("No connections.", 13, dim: true));
        }
    }

    private async Task Permissions()
    {
        var (listed, trouble) = await server.Read<Permissions>(() => server.Asks.Get("/v1/permissions"));
        permissions.Children.Clear();
        var changed = listed?.Families.Sum(family => family.Rows.Count(row => row.Setting != row.Default)) ?? 0;
        permissions.Children.Add(Ui.Row("What Aura may use, tool by tool.", Ui.Small("Manage", opens.Permissions),
            listed is null ? null : changed == 0 ? "Every tool is at its default." : $"{changed} changed from the default."));
        if (listed is null)
        {
            permissions.Children.Add(Ui.Warn(trouble ?? "Aura is offline."));
        }
        else if (listed.Held)
        {
            permissions.Children.Add(Ui.Warn(listed.Note));
        }
    }

    private async Task About()
    {
        var (status, trouble) = await server.Read<Status>(() => server.Asks.Get("/v1/status"));
        about.Children.Clear();
        if (status is null)
        {
            about.Children.Add(Ui.Warn(trouble ?? "Aura is offline."));
            return;
        }
        static TextBlock Value(string text) => Ui.Text(text, 13, dim: true);
        about.Children.Add(Ui.Row("Model", Value(status.Model + (status.ModelLoaded is { } loaded ? loaded ? " (loaded)" : " (not loaded)" : ""))));
        about.Children.Add(Ui.Row("The server's memory", Value($"{status.ServerMemoryMb:N0} MB")));
        about.Children.Add(Ui.Row("Docker", Value(status.Docker ? "Running" : "Not running")));
        about.Children.Add(Ui.Row("Skills", Value($"{status.Skills.Enabled} enabled of {status.Skills.Installed} installed")));
        about.Children.Add(Ui.Row("Tasks running", Value($"{status.TasksRunning}")));
        if (status.Alerts.Count > 0)
        {
            about.Children.Add(Ui.Warn($"{status.Alerts.Count} alert(s). The Workshop, where they are answered, isn't in the Windows app yet."));
        }
        about.Children.Add(Ui.Note("The server runs inside WSL and stops when this app closes."));
    }
}
