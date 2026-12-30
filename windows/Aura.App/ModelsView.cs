using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The Models window, as the Mac app's: pages down the left, the page at the right. Roles
/// is which model each kind of request uses; a choice saves itself a moment after it is made, and
/// every role is sent, as the server asks. Cloud is the Anthropic key and the Claude models the
/// account may use. Of the Mac's Model settings page, the model and effort of Claude Code and
/// Codex are on Roles; its Local page and each model's own settings aren't here yet: the Windows
/// client has no route for them.</summary>
internal sealed class ModelsView : DockPanel
{
    private static readonly (string Id, string Name)[] Providers =
        [("ollama", "Ollama (local)"), ("llamacpp", "llama.cpp (local)"), ("mlx", "MLX (local)"), ("omlx", "oMLX (local)"), ("anthropic", "Anthropic (cloud)")];

    /// <summary>The order the Mac shows the roles in. The old coding role is kept and sent, and not shown.</summary>
    private static readonly string[] Shown = ["startup", "chat", "web_search", "deep_research"];

    private readonly Server server;
    private readonly ISecretStore keys;
    private readonly ListBox pages = new() { BorderThickness = new Thickness(0), Width = 180, Background = System.Windows.Media.Brushes.Transparent, Padding = new Thickness(6, 12, 6, 12) };
    private readonly StackPanel page = new() { Margin = new Thickness(24), MaxWidth = 640, HorizontalAlignment = HorizontalAlignment.Left };
    private readonly TextBlock saving = Ui.Text("Model choices save automatically.", 12, dim: true);
    private readonly DispatcherTimer soon = new() { Interval = TimeSpan.FromMilliseconds(350) };
    private readonly Dictionary<string, ModelChoice> chosen = [];
    private Models? models;
    private Developers? developers;
    private string? coding;
    private string? trouble;
    private bool busy;
    private bool unsent;
    private KeysView? key;

    public static string Provider(string id) => Providers.FirstOrDefault(one => one.Id == id).Name ?? id;

    public ModelsView(Server server, ISecretStore keys, string open = "Roles")
    {
        (this.server, this.keys) = (server, keys);
        foreach (var (name, icon) in new[] { ("Roles", "\uE8FD"), ("Cloud", "\uE753") })
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal };
            var glyph = Ui.Glyph(icon, 14);
            glyph.Margin = new Thickness(2, 0, 10, 0);
            row.Children.Add(glyph);
            row.Children.Add(Ui.Text(name, 13.5));
            pages.Items.Add(new ListBoxItem { Content = row, Tag = name, Padding = new Thickness(10, 7, 10, 7) });
        }
        pages.SelectedIndex = open == "Cloud" ? 1 : 0;
        pages.SelectionChanged += (_, _) => Draw();
        var side = new Border { Child = pages, BorderBrush = Ui.Line, BorderThickness = new Thickness(0, 0, 1, 0) };
        SetDock(side, Dock.Left);
        Children.Add(side);
        Children.Add(new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
        soon.Tick += async (_, _) =>
        {
            soon.Stop();
            await Save();
        };
        // Closed, or made again, a moment after a choice: the choice is still sent.
        Unloaded += async (_, _) =>
        {
            soon.Stop();
            if (unsent)
            {
                await Save();
            }
        };
        Loaded += async (_, _) => await Load();
    }

    private async Task Load()
    {
        var (read, why) = await server.Read<Models>(() => server.Asks.Get("/v1/models"));
        (models, trouble) = (read ?? models, read is null ? why ?? "Aura is offline." : null);
        developers = (await server.Read<Developers>(() => server.Asks.Get("/v1/developer"))).Value ?? developers;
        if (read is not null && !unsent && !busy)
        {
            Take(read);
        }
        Draw();
    }

    private void Take(Models read)
    {
        chosen.Clear();
        foreach (var (role, choice) in read.Roles)
        {
            chosen[role] = choice;
        }
    }

    private void Draw()
    {
        var name = (pages.SelectedItem as ListBoxItem)?.Tag as string ?? "Roles";
        page.Children.Clear();
        page.Children.Add(Ui.Text(name, 20, bold: true));
        var summary = Ui.Note(name == "Cloud"
            ? "Cloud providers: the Anthropic key and the Claude models your account can use."
            : "The model each kind of request uses (Startup, Chat, Web Search, Deep Research) and the Developer for coding.");
        summary.Margin = new Thickness(0, 4, 0, 14);
        page.Children.Add(summary);
        if (trouble is not null)
        {
            page.Children.Add(Ui.Warn(trouble));
        }
        if (models is null)
        {
            if (trouble is null)
            {
                page.Children.Add(Ui.Note("Loading…"));
            }
            return;
        }
        if (name == "Cloud")
        {
            Cloud(models);
        }
        else
        {
            Roles(models);
        }
    }

    private static IReadOnlyList<string> Listed(Models models, string provider) => provider switch
    {
        "ollama" => models.OllamaModels,
        "llamacpp" => models.LlamacppModels,
        "mlx" => models.MlxModels,
        "omlx" => models.OmlxModels,
        "anthropic" => models.AnthropicKeySet ? models.AnthropicModels : [],
        _ => [],
    };

    private void Roles(Models models)
    {
        if (models.StartupModelProblem is { Length: > 0 } problem)
        {
            page.Children.Add(Ui.Warn(problem));
        }
        var rows = new List<UIElement?>();
        foreach (var role in Shown.Where(models.Roles.ContainsKey).Concat(models.Roles.Keys.Where(role => role != "coding" && !Shown.Contains(role))))
        {
            if (rows.Count > 0)
            {
                rows.Add(Ui.Rule());
            }
            rows.Add(Role(models, role));
        }
        var foot = new DockPanel { Margin = new Thickness(0, 10, 0, 0) };
        var now = Ui.Small("Save now", async () =>
        {
            soon.Stop();
            await Save();
        });
        SetDock(now, Dock.Right);
        foot.Children.Add(now);
        saving.VerticalAlignment = VerticalAlignment.Center;
        if (saving.Parent is Panel held)
        {
            held.Children.Remove(saving);
        }
        foot.Children.Add(saving);
        rows.Add(foot);
        page.Children.Add(Ui.Section("Roles", [.. rows]));
        page.Children.Add(Coding(models));
        if (developers is not null)
        {
            page.Children.Add(Engines(developers));
        }
        if (Providers.All(provider => Listed(models, provider.Id).Count == 0))
        {
            page.Children.Add(Ui.Warn("The server found no model. Install one inside the distro (for example: ollama pull qwen3:8b), then open this window again."));
        }
    }

    private StackPanel Coding(Models models)
    {
        var engine = new ComboBox { MinWidth = 240 };
        engine.Items.Add(new ComboBoxItem { Content = "Claude Code (your Claude plan)", Tag = "claude" });
        engine.Items.Add(new ComboBoxItem { Content = "Codex (your ChatGPT plan)", Tag = "codex" });
        engine.SelectedIndex = models.CodingEngine == "codex" ? 1 : 0;
        engine.SelectionChanged += async (_, _) =>
        {
            if (engine.SelectedItem is not ComboBoxItem { Tag: string name })
            {
                return;
            }
            var (saved, why) = await server.Read<Models>(() => server.Asks.ChooseCodingEngine(name));
            (this.models, coding) = (saved ?? this.models, saved is null ? why ?? "Aura could not save the coding developer." : null);
            Draw();
        };
        return Ui.Section("Coding",
            Ui.Row("Coding developer", engine, "Code-change requests use this connected Developer account after Aura presents its approval card. They do not use an Anthropic cloud-chat model."),
            coding is null ? null : Ui.Warn(coding));
    }

    private string? engineSaid;

    /// <summary>The model and effort Claude Code and Codex run on for the chat. Saved on a pick.</summary>
    private StackPanel Engines(Developers listed)
    {
        var rows = new List<UIElement?>();
        foreach (var engine in listed.Engines)
        {
            var model = new ComboBox { MinWidth = 180, Margin = new Thickness(0, 0, 8, 0) };
            foreach (var one in engine.Models)
            {
                model.Items.Add(new ComboBoxItem { Content = one.Label, Tag = one.Id });
            }
            model.SelectedIndex = engine.Models.ToList().FindIndex(one => one.Id == engine.Model);
            var effort = new ComboBox { MinWidth = 110 };
            foreach (var level in engine.Models.FirstOrDefault(one => one.Id == engine.Model)?.Efforts ?? [])
            {
                effort.Items.Add(new ComboBoxItem { Content = level, Tag = level });
            }
            effort.SelectedIndex = effort.Items.Cast<ComboBoxItem>().ToList().FindIndex(item => (string)item.Tag == engine.Effort);
            async Task Pick(string id, string level)
            {
                // Neither box is live while a pick is sent: the other's pick would send what was shown before it.
                model.IsEnabled = effort.IsEnabled = false;
                var (saved, why) = await server.Read<DeveloperEngine>(() => server.Asks.ChooseDeveloperModel(engine.Name, id, level, "chat"));
                engineSaid = saved is null ? why ?? "Aura could not save it." : $"{saved.Label} now runs on {saved.ModelLabel} · {saved.Effort}.";
                await Load();
            }
            model.SelectionChanged += async (_, _) =>
            {
                if (model.SelectedItem is ComboBoxItem { Tag: string id } && engine.Models.FirstOrDefault(one => one.Id == id) is { } picked)
                {
                    // The same effort where the model offers it, else medium, else its first, as on the Mac.
                    var level = picked.Efforts.Contains(engine.Effort) ? engine.Effort : picked.Efforts.Contains("medium") ? "medium" : picked.Efforts.FirstOrDefault() ?? engine.Effort;
                    await Pick(id, level);
                }
            };
            effort.SelectionChanged += async (_, _) =>
            {
                if (effort.SelectedItem is ComboBoxItem { Tag: string level })
                {
                    await Pick(engine.Model, level);
                }
            };
            var picks = new StackPanel { Orientation = Orientation.Horizontal };
            picks.Children.Add(model);
            picks.Children.Add(effort);
            rows.Add(Ui.Row(engine.Label, picks));
        }
        rows.Add(engineSaid is null ? null : Ui.Note(engineSaid));
        rows.Add(Ui.Note("The jobs Aura gives Claude Code or Codex run on these. Create's model is chosen in the HOL Terminal. Each counts against your own plan."));
        return Ui.Section("Claude Code and Codex (</>)", [.. rows]);
    }

    private StackPanel Role(Models models, string role)
    {
        var now = chosen.GetValueOrDefault(role) ?? models.Roles[role];
        var provider = new ComboBox { MinWidth = 160, Margin = new Thickness(0, 0, 8, 0) };
        foreach (var (id, name) in Providers)
        {
            provider.Items.Add(new ComboBoxItem { Content = name, Tag = id });
        }
        provider.SelectedIndex = Math.Max(0, Array.FindIndex(Providers, one => one.Id == now.Provider));
        var model = new ComboBox { MinWidth = 220 };
        var filling = false;
        void Fill(string from, string? keep)
        {
            filling = true;
            model.Items.Clear();
            var names = Listed(models, from).ToList();
            if (keep is not null && !names.Contains(keep))
            {
                model.Items.Add(new ComboBoxItem { Content = $"{keep} (not available here)", Tag = keep });  // what the role has now stays until another is picked
            }
            foreach (var name in names)
            {
                model.Items.Add(new ComboBoxItem { Content = name, Tag = name });
            }
            if (model.Items.Count == 0)
            {
                model.Items.Add(new ComboBoxItem { Content = from == "anthropic" && !models.AnthropicKeySet ? "Add the Anthropic API key first" : "No installed models", IsEnabled = false });
                model.SelectedIndex = -1;
            }
            else
            {
                model.SelectedIndex = keep is null ? 0 : Math.Max(0, model.Items.Cast<ComboBoxItem>().ToList().FindIndex(item => (string?)item.Tag == keep));
            }
            filling = false;
        }
        Fill(now.Provider, now.Model);
        void Picked()
        {
            if (filling || provider.SelectedItem is not ComboBoxItem { Tag: string from } || model.SelectedItem is not ComboBoxItem { Tag: string name })
            {
                return;
            }
            chosen[role] = new ModelChoice { Provider = from, Model = name };
            unsent = true;
            saving.Text = "Saving model choices…";
            saving.Foreground = Ui.Dim;
            soon.Stop();
            soon.Start();
        }
        provider.SelectionChanged += (_, _) =>
        {
            if (provider.SelectedItem is ComboBoxItem { Tag: string from })
            {
                Fill(from, null);  // another provider: its first model, as on the Mac
                Picked();
            }
        };
        model.SelectionChanged += (_, _) => Picked();

        var title = new StackPanel { Orientation = Orientation.Horizontal };
        var label = models.RoleLabels.GetValueOrDefault(role, role);
        title.Children.Add(Ui.Text(label.Length > 0 ? char.ToUpperInvariant(label[0]) + label[1..] : role, 13.5, bold: true));
        if (role == "startup")
        {
            var mark = Ui.Text("Launch default", 11.5);
            mark.Foreground = Ui.Accent;
            mark.Margin = new Thickness(10, 0, 0, 0);
            mark.VerticalAlignment = VerticalAlignment.Center;
            title.Children.Add(mark);
        }
        var picks = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 6, 0, 0) };
        picks.Children.Add(provider);
        picks.Children.Add(model);
        var all = new StackPanel { Margin = new Thickness(0, 4, 0, 4) };
        all.Children.Add(title);
        all.Children.Add(picks);
        return all;
    }

    private async Task Save()
    {
        if (busy || models is null)
        {
            return;  // a save is on its way: it sends again when it ends, while a choice is still unsent
        }
        busy = true;
        try
        {
            while (unsent && !soon.IsEnabled)
            {
                // Every role the server listed, the hidden one too: it refuses a change that leaves one out.
                var roles = models.Roles.ToDictionary(role => role.Key, role => chosen.GetValueOrDefault(role.Key) ?? role.Value);
                unsent = false;
                var (saved, why) = await server.Read<Models>(() => server.Asks.ChooseModels(roles));
                if (saved is null)
                {
                    (saving.Text, saving.Foreground) = (why ?? "Aura could not save the model settings.", Ui.Trouble);
                    unsent = true;  // Save now sends it again
                    return;
                }
                models = saved;
            }
            if (unsent)
            {
                return;  // another choice was made meanwhile: its own save follows
            }
            Take(models);
            (saving.Text, saving.Foreground) = ("Model choices save automatically. Saved.", Ui.Dim);
        }
        finally
        {
            busy = false;
        }
        Draw();
    }

    /// <summary>The one key row this window keeps, taken out of the page drawn before: what the
    /// person is pasting into it stays through a redraw.</summary>
    private static KeysView Held(KeysView row)
    {
        (row.Parent as Panel)?.Children.Remove(row);
        return row;
    }

    private void Cloud(Models models)
    {
        page.Children.Add(Ui.Section("Anthropic",
            Ui.Note("Choosing a Claude model for a role (on the Roles page) sends that role's prompts to Anthropic, and may incur API charges. Local models stay the default; nothing is preloaded at launch."),
            Ui.Rule(),
            Held(key ??= new KeysView(keys, ["anthropic_api_key"], async () => await Load())),
            Ui.Note(models.AnthropicKeySet ? "The server has the key." : "The server reads the key when it next needs it. If Claude models stay unavailable after you add it, restart Aura's server from the ⋯ menu.")));
        var said = Ui.Text("", 12.5);
        var sync = Ui.Small("Sync cloud models", () => { });
        sync.Margin = new Thickness(0);
        sync.Click += async (_, _) =>
        {
            (sync.IsEnabled, sync.Content) = (false, "Syncing cloud models…");
            var (synced, why) = await server.Read<Models>(server.Asks.SyncCloudModels);
            if (synced is null)
            {
                (sync.IsEnabled, sync.Content) = (true, "Sync cloud models");
                (said.Text, said.Foreground) = (why ?? "Aura is offline.", Ui.Wait);
                return;
            }
            this.models = synced;
            Draw();
        };
        var names = new TextBox { Text = string.Join(" · ", models.AnthropicModels), IsReadOnly = true, BorderThickness = new Thickness(0), Background = System.Windows.Media.Brushes.Transparent, TextWrapping = TextWrapping.Wrap, FontFamily = Ui.Mono, FontSize = 12, Margin = new Thickness(0, 6, 0, 6) };
        page.Children.Add(Ui.Section("Claude models",
            Ui.Row($"{models.AnthropicModels.Count} available", sync),
            models.AnthropicModels.Count > 0 ? names : null,
            said,
            Ui.Note("Sync checks Anthropic with your saved API key and lists the cloud models available to that account. It never exposes the key to Aura's interface.")));
    }
}
