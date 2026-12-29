using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>What Aura may use, as the Mac app's Permissions page: each capability with the
/// person's own setting. Off: Aura doesn't have the tool. Ask: a card before each use. Allowed: it
/// runs. A choice the server doesn't offer isn't shown, and the row says why. A change is sent and
/// the server's answer is what is shown: nothing is assumed to have worked. Only the person changes
/// a setting here; Aura has no tool for it.</summary>
internal sealed class PermissionsView : DockPanel
{
    private readonly Server server;
    private readonly StackPanel notes = new();
    private readonly StackPanel rows = new() { Margin = new Thickness(16, 0, 16, 12) };
    private readonly TextBlock summary = Ui.Text("", 12, dim: true);
    private readonly Button everything;
    private Permissions? list;
    private string? trouble;
    private bool busy;

    public PermissionsView(Server server)
    {
        this.server = server;
        var head = new StackPanel { Margin = new Thickness(16, 14, 16, 12) };
        head.Children.Add(Ui.Text("What Aura may use", 18, bold: true));
        var how = Ui.Text("Off: Aura doesn't have the tool. Ask: Aura shows you a card before each use. Allowed: it runs. "
            + "Anything that writes, sends, creates, deletes or runs code always asks first and can't be set to Allowed.", 12.5, dim: true);
        how.Margin = new Thickness(0, 4, 0, 0);
        head.Children.Add(how);
        head.Children.Add(notes);
        SetDock(head, Dock.Top);
        Children.Add(head);

        everything = Ui.Button("Reset Everything to the Defaults", async () => await Send(() => server.Asks.ResetPermissions("all")));
        var foot = new DockPanel { Margin = new Thickness(16, 8, 16, 12) };
        SetDock(everything, Dock.Right);
        foot.Children.Add(everything);
        summary.VerticalAlignment = VerticalAlignment.Center;
        summary.Margin = new Thickness(0, 0, 12, 0);
        foot.Children.Add(summary);
        SetDock(foot, Dock.Bottom);
        Children.Add(foot);

        Children.Add(new ScrollViewer { Content = rows, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
        Loaded += async (_, _) => await Load();
    }

    private static string Label(string setting) => setting switch { "off" => "Off", "ask" => "Ask", "allowed" => "Allowed", _ => setting };

    private async Task Load()
    {
        var (read, why) = await server.Read<Permissions>(() => server.Asks.Get("/v1/permissions"));
        (list, trouble) = (read ?? list, read is null ? why ?? "The permissions couldn't be loaded." : null);
        Draw();
    }

    /// <summary>One change. A refusal is shown in the server's own words (a floor, a hold, a turn in
    /// progress), and the list stays as the server last gave it.</summary>
    private async Task Send(Func<Request> build)
    {
        if (busy)
        {
            return;
        }
        busy = true;
        Draw();
        var (changed, why) = await server.Read<Permissions>(build);
        busy = false;
        (list, trouble) = (changed ?? list, changed is null ? why ?? "The setting couldn't be changed. Nothing was changed." : null);
        Draw();
    }

    private void Draw()
    {
        notes.Children.Clear();
        rows.Children.Clear();
        void Note(string text, bool bad)
        {
            var said = Ui.Text(text, 12.5);
            said.Foreground = bad ? Ui.Trouble : Ui.Wait;
            said.Margin = new Thickness(0, 6, 0, 0);
            notes.Children.Add(said);
        }
        if (list is null)
        {
            rows.Children.Add(Ui.Text(trouble ?? "Loading the permissions.", 13, dim: true));
            everything.IsEnabled = false;
            return;
        }
        var all = list.Families.SelectMany(family => family.Rows).ToList();
        var changedRows = all.Where(row => row.Setting != row.Default).ToList();
        var off = changedRows.Count(row => row.Setting == "off");
        var asking = changedRows.Count(row => row.Setting == "ask");
        var parts = new List<string>();
        if (off > 0)
        {
            parts.Add($"{off} turned off");
        }
        if (asking > 0)
        {
            parts.Add($"{asking} {(asking == 1 ? "asks" : "ask")} first by your setting");
        }
        var said = list.State == "unreadable"
            ? "Your settings couldn't be read, so every capability without a card of its own asks first. Set them again."
            : parts.Count == 0 ? "Everything is at its default." : string.Join(", ", parts) + ".";
        const string Restored = "Your settings file couldn't be read, so the last saved version is in use.";
        if (list.State is "unreadable" or "restored")
        {
            Note(list.State == "restored" ? Restored : said, bad: false);
        }
        if (list.Held)
        {
            Note("A security hold is active. You can tighten a setting now, and loosen it again once the hold is released.", bad: false);
        }
        if (trouble is not null)
        {
            Note(trouble, bad: true);
        }
        summary.Text = list.Note.Length == 0 ? said : $"{said} {list.Note}";
        everything.IsEnabled = !busy && (changedRows.Count > 0 || list.State != "ok");

        foreach (var family in list.Families)
        {
            var head = new DockPanel { Margin = new Thickness(0, 14, 0, 4) };
            if (family.Family != "Skills" && family.Rows.Any(row => row.Setting != row.Default))
            {
                var reset = Ui.Button("Reset", async () => await Send(() => server.Asks.ResetPermissions(family.Family)));
                reset.IsEnabled = !busy;
                System.Windows.Automation.AutomationProperties.SetName(reset, $"Reset {family.Family}");
                SetDock(reset, Dock.Right);
                head.Children.Add(reset);
            }
            var names = new StackPanel();
            names.Children.Add(Ui.Text(family.Family, 14.5, bold: true));
            if (family.Summary.Length > 0)
            {
                names.Children.Add(Ui.Text(family.Summary, 12, dim: true));
            }
            head.Children.Add(names);
            rows.Children.Add(head);
            foreach (var row in family.Rows)
            {
                rows.Children.Add(Row(row));
            }
        }
    }

    /// <summary>One capability: its name, why a choice is missing if one is, and the choices the server offers.</summary>
    private Border Row(PermissionRow row)
    {
        var line = new DockPanel();
        // One choice, or a row someone else owns (a skill, a connection): shown, not chosen.
        if (row.Choices.Count <= 1 || !row.Choices.Contains(row.Setting))
        {
            var only = Ui.Text(Label(row.Setting), 13, dim: true);
            only.VerticalAlignment = VerticalAlignment.Center;
            SetDock(only, Dock.Right);
            line.Children.Add(only);
        }
        else
        {
            var choices = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            foreach (var choice in row.Choices)
            {
                var pick = new ToggleButton { Content = Label(choice), IsChecked = choice == row.Setting, IsEnabled = !busy, MinWidth = 64, Padding = new Thickness(10, 3, 10, 3), Margin = new Thickness(2, 0, 0, 0) };
                System.Windows.Automation.AutomationProperties.SetName(pick, $"{Label(choice)} for {row.Capability}");
                pick.Click += async (_, _) =>
                {
                    pick.IsChecked = choice == row.Setting;  // what is shown is the server's answer, never the press
                    if (choice != row.Setting)
                    {
                        await Send(() => server.Asks.ChangePermission(row.Capability, choice));
                    }
                };
                choices.Children.Add(pick);
            }
            SetDock(choices, Dock.Right);
            line.Children.Add(choices);
        }
        var names = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 12, 0) };
        var name = Ui.Text(row.Capability, 13);
        name.FontFamily = Ui.Mono;
        names.Children.Add(name);
        if (row.Locked.Length > 0)
        {
            names.Children.Add(Ui.Text(row.Locked, 11.5, dim: true));
        }
        line.Children.Add(names);
        return new Border { Child = line, Padding = new Thickness(0, 5, 0, 5), BorderBrush = Ui.Line, BorderThickness = new Thickness(0, 0, 0, 1) };
    }
}
