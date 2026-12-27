using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>What Aura and her agents changed in the Vault: the list, one change with the file before
/// and now, marking one as wrong, and undoing one. An undo over a later change is sent a second
/// time only after the person has seen what the file holds now and said yes (the core's rule).</summary>
internal sealed class ChangesView : Grid
{
    private readonly Server server;
    private readonly ListBox list = new() { BorderThickness = new Thickness(0) };
    private readonly TextBlock head = Ui.Text("Choose a change to see it.", 14, bold: true);
    private readonly TextBlock said = Ui.Text("", 13);
    private readonly TextBox earlier = Ui.Shown();
    private readonly TextBox current = Ui.Shown();
    private readonly TextBox note = new() { MinWidth = 260, Margin = new Thickness(0, 0, 8, 0) };
    private readonly StackPanel acts = new() { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 8, 0, 8), IsEnabled = false };
    private Change? chosen;

    public ChangesView(Server server)
    {
        this.server = server;
        ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(380) });
        ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

        var left = new DockPanel { Margin = new Thickness(12) };
        var refresh = Ui.Button("Refresh", async () => await Load());
        refresh.HorizontalAlignment = HorizontalAlignment.Left;
        refresh.Margin = new Thickness(0, 0, 0, 8);
        DockPanel.SetDock(refresh, Dock.Top);
        left.Children.Add(refresh);
        left.Children.Add(list);
        Children.Add(left);

        var right = new Grid { Margin = new Thickness(8, 12, 16, 12) };
        foreach (var height in new[] { GridLength.Auto, GridLength.Auto, GridLength.Auto, GridLength.Auto, new GridLength(1, GridUnitType.Star), GridLength.Auto, new GridLength(1, GridUnitType.Star) })
        {
            right.RowDefinitions.Add(new RowDefinition { Height = height });
        }
        acts.Children.Add(Ui.Button("Undo this change", Undo));
        acts.Children.Add(note);
        acts.Children.Add(Ui.Button("Mark as wrong, with this note", Flag));
        var before = Ui.Text("The file before the change", 12.5, dim: true);
        var now = Ui.Text("The file now", 12.5, dim: true);
        now.Margin = new Thickness(0, 8, 0, 0);
        foreach (var (part, row) in new (UIElement, int)[] { (head, 0), (said, 1), (acts, 2), (before, 3), (earlier, 4), (now, 5), (current, 6) })
        {
            SetRow(part, row);
            right.Children.Add(part);
        }
        SetColumn(right, 1);
        Children.Add(right);

        list.SelectionChanged += async (_, _) => await Show();
        IsVisibleChanged += async (_, _) =>
        {
            if (IsVisible)
            {
                await Load();
            }
        };
    }

    private async Task Load()
    {
        var (changes, trouble) = await server.Read<ChangeList>(() => server.Asks.Get("/v1/changes"));
        list.Items.Clear();
        (chosen, acts.IsEnabled) = (null, false);
        if (changes is null)
        {
            said.Text = trouble ?? "";
            return;
        }
        foreach (var change in changes.Changes)
        {
            var row = new StackPanel { Margin = new Thickness(2, 3, 2, 3) };
            var path = Ui.Text($"{change.Kind}  {change.Path}", 13.5);
            path.TextWrapping = TextWrapping.NoWrap;
            path.TextTrimming = TextTrimming.CharacterEllipsis;
            row.Children.Add(path);
            row.Children.Add(Ui.Text($"{Ui.When(change.Ts)} · {change.Actor}"
                + (change.By is { Length: > 0 } by ? $" · approved by {by}" : "")
                + (change.Flag is { Length: > 0 } ? " · marked as wrong" : "")
                + (change.FollowedBy is { Length: > 0 } then ? $" · {then}" : ""), 11.5, dim: true));
            list.Items.Add(new ListBoxItem { Content = row, Tag = change, ToolTip = change.Path });
        }
        if (changes.Changes.Count == 0)
        {
            said.Text = "Nothing has been changed in the Vault yet.";
        }
    }

    private async Task Show()
    {
        if (list.SelectedItem is not ListBoxItem { Tag: Change change })
        {
            return;
        }
        var (detail, trouble) = await server.Read<ChangeDetail>(() => server.Asks.Change(change.Id));
        if (list.SelectedItem is not ListBoxItem { Tag: Change now } || !ReferenceEquals(now, change))
        {
            return;  // another change was chosen while this one was read: its own answer is on its way
        }
        if (detail is null)
        {
            (chosen, acts.IsEnabled, said.Text) = (null, false, trouble ?? "");
            return;
        }
        (chosen, acts.IsEnabled) = (detail.Change, true);
        head.Text = $"{detail.Change.Kind}  {detail.Change.Path}";
        said.Text = detail.Change.Flag is { Length: > 0 } flag ? $"Marked as wrong: {flag}" : "";
        earlier.Text = detail.Earlier ?? (detail.EarlierExpired == true ? "(the earlier content is no longer kept)" : "(there was no file before, or it wasn't text)");
        current.Text = detail.Current ?? "(the file isn't there now, or isn't text)";
    }

    private async void Flag()
    {
        if (chosen is not { } change || note.Text.Trim().Length == 0)
        {
            said.Text = "Write a note that says what is wrong first.";
            return;
        }
        var words = note.Text.Trim();
        var (answer, trouble) = await server.Send(() => server.Asks.FlagChange(change.Id, words));
        said.Text = answer is null ? trouble ?? "" : answer.Succeeded ? "Marked as wrong." : Refusal.Read(answer.Status, answer.Body).Sentence;
        if (answer is { Succeeded: true })
        {
            note.Clear();
        }
    }

    private async void Undo()
    {
        if (chosen is not { } change)
        {
            return;
        }
        var (answer, trouble) = await server.Send(() => server.Asks.UndoChange(change.Id));
        if (answer is { Status: 409 })
        {
            ChangeConflict conflict;
            try
            {
                conflict = Wire.Read<ChangeConflict>(answer.Body);
            }
            catch (JsonException)
            {
                said.Text = Refusal.Read(answer.Status, answer.Body).Sentence;
                return;
            }
            if (conflict.CurrentSha256 is not { } seen)
            {
                said.Text = conflict.Error;
                return;
            }
            var holds = conflict.Current is null ? "(the file isn't there now, or isn't text)" : conflict.Current.Length > 1500 ? conflict.Current[..1500] + "\n…" : conflict.Current;
            current.Text = conflict.Current ?? holds;
            var asked = MessageBox.Show(Window.GetWindow(this), $"{conflict.Error}\n\nThe file now holds:\n\n{holds}\n\nUndo the change over that?", "Aura",
                MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No);
            if (asked != MessageBoxResult.Yes)
            {
                said.Text = "Nothing was undone.";
                return;
            }
            (answer, trouble) = await server.Send(() => server.Asks.UndoChange(change.Id, seen));
        }
        if (answer is null)
        {
            said.Text = trouble ?? "";
            return;
        }
        if (!answer.Succeeded)
        {
            said.Text = Refusal.Read(answer.Status, answer.Body).Sentence;
            return;
        }
        var done = "Undone.";
        try
        {
            done = Wire.Read<ChangeDone>(answer.Body).Output;
        }
        catch (JsonException)
        {
        }
        await Load();
        said.Text = done;
    }
}

/// <summary>The sites the person approved for reading, and taking an approval back.</summary>
internal sealed class SitesView : DockPanel
{
    private readonly Server server;
    private readonly ListBox hosts = new() { BorderThickness = new Thickness(0) };
    private readonly TextBlock said = Ui.Text("", 13);
    private readonly TextBox waiting = Ui.Shown();

    public SitesView(Server server)
    {
        this.server = server;
        Margin = new Thickness(16, 12, 16, 12);
        var top = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 8) };
        top.Children.Add(Ui.Button("Refresh", async () => await Load()));
        top.Children.Add(Ui.Button("Take back the chosen site's approval", Remove));
        SetDock(top, Dock.Top);
        Children.Add(top);
        said.Margin = new Thickness(0, 0, 0, 8);
        SetDock(said, Dock.Top);
        Children.Add(said);
        waiting.MaxHeight = 220;
        waiting.Visibility = Visibility.Collapsed;
        SetDock(waiting, Dock.Bottom);
        Children.Add(waiting);
        Children.Add(hosts);
        IsVisibleChanged += async (_, _) =>
        {
            if (IsVisible)
            {
                await Load();
            }
        };
    }

    private async Task Load()
    {
        var (sites, trouble) = await server.Read<ApprovedSites>(() => server.Asks.Get("/v1/web/sites"));
        hosts.Items.Clear();
        if (sites is null)
        {
            said.Text = trouble ?? "";
            return;
        }
        foreach (var host in sites.Hosts)
        {
            hosts.Items.Add(new ListBoxItem { Content = host, Tag = host });
        }
        said.Text = sites.Hosts.Count == 0 ? "No site is approved for reading." : $"{sites.Hosts.Count} approved for reading.";
        // A request to read a site is shown as it came. It isn't answered from here yet: the contract
        // holds no example of one, so the app has no type that reads its id.
        waiting.Visibility = sites.Pending.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
        waiting.Text = sites.Pending.Count > 0
            ? $"{sites.Pending.Count} request(s) to read a site wait. They can't be answered from this app yet:\n" + string.Join("\n", sites.Pending.Select(Ui.Pretty))
            : "";
    }

    private async void Remove()
    {
        if (hosts.SelectedItem is not ListBoxItem { Tag: string host })
        {
            said.Text = "Choose a site first.";
            return;
        }
        var asked = MessageBox.Show(Window.GetWindow(this), $"Take back the approval to read {host}?", "Aura", MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No);
        if (asked != MessageBoxResult.Yes)
        {
            return;
        }
        var (answer, trouble) = await server.Send(() => server.Asks.RemoveSite(host));
        if (answer is { Succeeded: true })
        {
            await Load();
            return;
        }
        said.Text = answer is null ? trouble ?? "" : Refusal.Read(answer.Status, answer.Body).Sentence;
    }
}

/// <summary>Which model each of Aura's roles uses, and changing it. The choices offered are the ones
/// the server lists: the local models it found, and the cloud models where a key is set. A change
/// names every role, and what is shown afterwards is the list as the server then has it.</summary>
internal sealed class ModelsView : DockPanel
{
    private readonly Server server;
    private readonly StackPanel rows = new();
    private readonly TextBlock said = Ui.Text("", 13);
    private readonly ComboBox every = new() { MinWidth = 280, Margin = new Thickness(0, 0, 8, 0) };
    private readonly Dictionary<string, ComboBox> picks = [];

    public ModelsView(Server server)
    {
        this.server = server;
        Margin = new Thickness(16, 12, 16, 12);
        var top = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 10) };
        top.Children.Add(Ui.Button("Refresh", async () => await Load()));
        top.Children.Add(every);
        top.Children.Add(Ui.Button("Use it for every role", () =>
        {
            foreach (var pick in picks.Values)
            {
                pick.SelectedIndex = every.SelectedIndex;
            }
        }));
        top.Children.Add(Ui.Button("Save", Save));
        SetDock(top, Dock.Top);
        Children.Add(top);
        said.Margin = new Thickness(0, 0, 0, 10);
        SetDock(said, Dock.Top);
        Children.Add(said);
        Children.Add(new ScrollViewer { Content = rows, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
        IsVisibleChanged += async (_, _) =>
        {
            if (IsVisible)
            {
                await Load();
            }
        };
    }

    private async Task Load()
    {
        var (models, trouble) = await server.Read<Models>(() => server.Asks.Get("/v1/models"));
        if (models is null)
        {
            said.Text = trouble ?? "";
            return;
        }
        Draw(models);
    }

    private void Draw(Models models)
    {
        var offered = models.OllamaModels.Select(model => new ModelChoice { Provider = "ollama", Model = model }).ToList();
        if (models.AnthropicKeySet)
        {
            offered.AddRange(models.AnthropicModels.Select(model => new ModelChoice { Provider = "anthropic", Model = model }));
        }
        rows.Children.Clear();
        picks.Clear();
        every.Items.Clear();
        foreach (var choice in offered)
        {
            every.Items.Add(new ComboBoxItem { Content = $"{choice.Model}  ({choice.Provider})", Tag = choice });
        }
        every.SelectedIndex = offered.Count > 0 ? 0 : -1;
        foreach (var (role, now) in models.Roles)
        {
            var pick = new ComboBox { MinWidth = 320 };
            foreach (var choice in offered)
            {
                pick.Items.Add(new ComboBoxItem { Content = $"{choice.Model}  ({choice.Provider})", Tag = choice });
            }
            var at = offered.FindIndex(choice => choice.Provider == now.Provider && choice.Model == now.Model);
            if (at < 0)
            {
                // What the role has now is not among the ones offered (not installed, or no key): it is
                // kept as it is unless the person picks another.
                pick.Items.Add(new ComboBoxItem { Content = $"{now.Model}  ({now.Provider}; not available here)", Tag = now });
                at = pick.Items.Count - 1;
            }
            pick.SelectedIndex = at;
            picks[role] = pick;
            var row = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 8) };
            var label = Ui.Text(models.RoleLabels.GetValueOrDefault(role, role));
            label.Width = 220;
            label.VerticalAlignment = VerticalAlignment.Center;
            row.Children.Add(label);
            row.Children.Add(pick);
            rows.Children.Add(row);
        }
        said.Text = models.StartupModelProblem is { Length: > 0 } problem ? problem
            : offered.Count == 0 ? "The server found no local model. Install one in the distro (ollama pull), then refresh." : "";
        said.Foreground = models.StartupModelProblem is { Length: > 0 } ? Ui.Trouble : Ui.Dim;
    }

    private async void Save()
    {
        var chosen = picks.Where(pick => pick.Value.SelectedItem is ComboBoxItem { Tag: ModelChoice })
            .ToDictionary(pick => pick.Key, pick => (ModelChoice)((ComboBoxItem)pick.Value.SelectedItem).Tag);
        if (chosen.Count == 0 || chosen.Count != picks.Count)
        {
            said.Text = "Every role needs a model.";
            return;
        }
        var (models, trouble) = await server.Read<Models>(() => server.Asks.ChooseModels(chosen));
        if (models is null)
        {
            (said.Text, said.Foreground) = (trouble ?? "", Ui.Trouble);
            return;
        }
        Draw(models);
        if (said.Text.Length == 0)
        {
            said.Text = "Saved.";
        }
    }
}

/// <summary>What else the server keeps, to read: its status, the permissions, the connections, the
/// models, the custom servers and the messages from the connections. Nothing is changed from here.</summary>
internal sealed class MoreView : DockPanel
{
    private readonly Server server;
    private readonly ComboBox what = new() { MinWidth = 220, Margin = new Thickness(0, 0, 8, 0) };
    private readonly TextBox shown = Ui.Shown();

    public MoreView(Server server)
    {
        this.server = server;
        Margin = new Thickness(16, 12, 16, 12);
        foreach (var name in new[] { "Status", "Permissions", "Connections", "Models", "Custom servers", "Messages from the connections" })
        {
            what.Items.Add(name);
        }
        what.SelectedIndex = 0;
        what.SelectionChanged += async (_, _) => await Load();
        var top = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 8) };
        top.Children.Add(what);
        top.Children.Add(Ui.Button("Refresh", async () => await Load()));
        top.Children.Add(Ui.Text("These are shown to read. Changing them from Windows is not built yet.", 12.5, dim: true));
        SetDock(top, Dock.Top);
        Children.Add(top);
        Children.Add(shown);
        IsVisibleChanged += async (_, _) =>
        {
            if (IsVisible)
            {
                await Load();
            }
        };
    }

    private async Task Load()
    {
        var asked = what.SelectedIndex;
        var text = asked switch
        {
            0 => await Read<Status>("/v1/status", Status),
            1 => await Read<Permissions>("/v1/permissions", Permissions),
            2 => await Read<IReadOnlyList<Connection>>("/v1/connections", Connections),
            3 => await Read<Models>("/v1/models", Models),
            4 => await Read<CustomServers>("/v1/mcp", Servers),
            _ => await Read<RemoteMessages>("/v1/messages", Messages),
        };
        if (what.SelectedIndex == asked)
        {
            shown.Text = text;  // otherwise another was chosen meanwhile, and its own answer is shown
        }
    }

    private async Task<string> Read<T>(string path, Func<T, string> say) where T : class
    {
        var (value, trouble) = await server.Read<T>(() => server.Asks.Get(path));
        return value is null ? trouble ?? "" : say(value);
    }

    private static string Status(Status status) => string.Join('\n',
        $"Model: {status.Model}" + (status.ModelLoaded is { } loaded ? loaded ? " (loaded)" : " (not loaded)" : ""),
        $"The server's memory: {status.ServerMemoryMb:N0} MB",
        $"Docker: {(status.Docker ? "running" : "not running")}",
        $"Skills: {status.Skills.Enabled} enabled of {status.Skills.Installed} installed",
        $"Tasks running: {status.TasksRunning}",
        status.Alerts.Count == 0 ? "No alerts." : $"Alerts:\n{string.Join('\n', status.Alerts.Select(Ui.Pretty))}");

    private static string Permissions(Permissions permissions)
    {
        var text = new StringBuilder($"{permissions.State}{(permissions.Held ? " (held)" : "")}\n{permissions.Note}\n");
        foreach (var family in permissions.Families)
        {
            text.Append($"\n{family.Family}: {family.Summary}\n");
            foreach (var row in family.Rows)
            {
                text.Append($"  {row.Capability}: {row.Setting}  (usually {row.Default}; one of {string.Join(", ", row.Choices)}"
                    + (row.Floor.Length > 0 ? $"; never below {row.Floor}" : "") + (row.Locked.Length > 0 ? $"; locked: {row.Locked}" : "") + ")\n");
            }
        }
        return text.ToString();
    }

    private static string Connections(IReadOnlyList<Connection> connections)
    {
        var text = new StringBuilder();
        foreach (var connection in connections)
        {
            text.Append($"{connection.Label}: {connection.State}" + (connection.Account is { Length: > 0 } account ? $" ({account})" : "") + "\n");
            if (connection.Problem is { Length: > 0 } problem)
            {
                text.Append($"  {problem}\n");
            }
            foreach (var service in connection.Services)
            {
                text.Append($"  {service.Label}: {(service.Granted ? "granted" : "not granted")}. {service.Purpose}\n");
            }
            foreach (var credential in connection.Credentials)
            {
                text.Append($"  {credential.Label}: {(credential.Set ? "set" : "not set")}\n");  // whether it is set, never the credential
            }
            if (connection.Live is { } live)
            {
                text.Append($"  Live messages: {live.State}. {live.Detail}\n");
            }
            text.Append('\n');
        }
        return connections.Count == 0 ? "No connections." : text.ToString();
    }

    private static string Models(Models models)
    {
        var text = new StringBuilder();
        foreach (var (role, choice) in models.Roles)
        {
            text.Append($"{models.RoleLabels.GetValueOrDefault(role, role)}: {choice.Model} ({choice.Provider})\n");
        }
        text.Append($"\nCoding engine: {models.CodingEngine}\n");
        text.Append($"Sleep mode: {(models.SleepMode.Enabled ? $"on, with {models.SleepMode.Model}" : "off")}\n");
        text.Append($"Anthropic key: {(models.AnthropicKeySet ? "set" : "not set")}\n");
        if (models.StartupModelProblem is { Length: > 0 } problem)
        {
            text.Append($"\n{problem}\n");
        }
        foreach (var (name, listed) in new (string, IReadOnlyList<string>)[] { ("Ollama", models.OllamaModels), ("llama.cpp", models.LlamacppModels), ("MLX", models.MlxModels), ("oMLX", models.OmlxModels), ("Anthropic", models.AnthropicModels) })
        {
            if (listed.Count > 0)
            {
                text.Append($"\n{name}:\n  {string.Join("\n  ", listed)}\n");
            }
        }
        return text.ToString();
    }

    private static string Servers(CustomServers servers)
    {
        var text = new StringBuilder($"{servers.State}\n");
        foreach (var one in servers.Servers)
        {
            text.Append($"\n{one.Name}: {one.State}\n  {one.Url}\n  {one.Why}\n  {one.Tools.Count} tool(s)\n");
        }
        foreach (var review in servers.Reviews)
        {
            text.Append($"\nIn review: {review.Skill} ({review.Stage})\n  {review.Message}\n");
        }
        return servers.Servers.Count + servers.Reviews.Count == 0 ? $"{servers.State}\nNo custom servers." : text.ToString();
    }

    private static string Messages(RemoteMessages messages) => messages.Messages.Count == 0
        ? "No messages have come in from the connections."
        : string.Join("\n\n", messages.Messages.Select(message =>
            $"{DateTimeOffset.FromUnixTimeMilliseconds((long)(message.At * 1000)).ToLocalTime():yyyy-MM-dd HH:mm}  {message.Source} · {message.Place} · {message.Author} ({message.Kind})\n{message.Text}"));
}
