using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using Aura.Client;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The top of the panel, laid out as the Mac app's header: Aura's name at the exact
/// centre; the status lights and the current stage in the left half, against the left edge; the
/// panel's controls (the chats, and the ⋯ menu of Aura's other windows) in the right half.</summary>
internal sealed class HeaderView : Border
{
    private readonly ConversationStore conversation;
    private readonly Light connection = new();
    private readonly Light model = new();
    private readonly Light safeguards = new();
    private readonly TextBlock stage = Ui.Text("", 11.5, dim: true);
    private readonly ProgressBar progress = new() { IsIndeterminate = true, Height = 3, Width = 120, HorizontalAlignment = HorizontalAlignment.Left, Margin = new Thickness(0, 3, 0, 0), Visibility = Visibility.Collapsed };
    private Health? health;
    private bool active;
    private bool stale;

    /// <summary>One entry of the ⋯ menu: its name and what it opens. A null entry is a dividing line.</summary>
    public sealed record Entry(string Name, Action Open);

    public HeaderView(ConversationStore conversation, ChatsStore chats, Action showChats, IReadOnlyList<Entry?> more, Func<Task<string>> unload)
    {
        this.conversation = conversation;
        Padding = new Thickness(16, 10, 16, 10);
        BorderBrush = Ui.Line;
        BorderThickness = new Thickness(0, 0, 0, 1);

        var all = new Grid();
        all.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        all.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        all.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

        // One line when there is room; otherwise one light on each line, their dots aligned.
        var lights = new WrapPanel { Orientation = Orientation.Horizontal };
        lights.Children.Add(connection);
        lights.Children.Add(model);
        lights.Children.Add(safeguards);
        stage.TextWrapping = TextWrapping.NoWrap;
        stage.TextTrimming = TextTrimming.CharacterEllipsis;
        stage.Margin = new Thickness(0, 5, 0, 0);
        var status = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
        status.Children.Add(lights);
        status.Children.Add(stage);
        status.Children.Add(progress);
        all.Children.Add(status);

        var name = Ui.Text("Aura", 15, bold: true);
        name.VerticalAlignment = VerticalAlignment.Center;
        name.Margin = new Thickness(7, 0, 0, 0);
        var title = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(10, 0, 10, 0) };
        if (Ui.Wordmark is { } wordmark)
        {
            // Aura's name written in stars, as at the centre of the Mac's header (56 points high, about 2:1).
            title.Children.Add(new Image { Source = wordmark, Height = 56, Stretch = Stretch.Uniform });
        }
        else
        {
            title.Children.Add(Ui.Portrait(26, aura: true));
            title.Children.Add(name);
        }
        System.Windows.Automation.AutomationProperties.SetName(title, "Aura");
        Grid.SetColumn(title, 1);
        all.Children.Add(title);

        var controls = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, VerticalAlignment = VerticalAlignment.Center };
        // The Mac's first header control: free the memory the models hold. What happened is said in its tooltip's place.
        const string Frees = "Unload the models in memory to free it. Nothing else changes; the next message loads its model again.";
        Button? free = null;
        free = Ui.HeaderIcon(Ui.IconMemory, Frees, async () =>
        {
            free!.IsEnabled = false;
            var said = await unload();
            free.IsEnabled = true;
            var tip = new ToolTip { Content = said, PlacementTarget = free, Placement = System.Windows.Controls.Primitives.PlacementMode.Bottom, IsOpen = true };
            await Task.Delay(TimeSpan.FromSeconds(4));
            tip.IsOpen = false;
        });
        free.Margin = new Thickness(0, 0, 6, 0);
        controls.Children.Add(free);
        var chatsMenu = new ChatsMenu(chats, conversation, showChats);
        Button? chatsButton = null;
        chatsButton = Ui.HeaderIcon(Ui.IconCompose, "New chat, or manage recent chats", () => chatsMenu.Show(chatsButton!));
        controls.Children.Add(chatsButton);
        // Items here have no "…" at the end, including ones added later (the user, 2026-12-21).
        var menu = new ContextMenu();
        foreach (var entry in more)
        {
            if (entry is null)
            {
                menu.Items.Add(new Separator());
                continue;
            }
            var item = new MenuItem { Header = entry.Name };
            item.Click += (_, _) => entry.Open();
            menu.Items.Add(item);
        }
        Button? moreButton = null;
        moreButton = Ui.HeaderIcon(Ui.IconMore, "Open settings and Aura panels", () =>
        {
            menu.PlacementTarget = moreButton;
            menu.Placement = System.Windows.Controls.Primitives.PlacementMode.Bottom;
            menu.IsOpen = true;
        });
        moreButton.Margin = new Thickness(6, 0, 0, 0);
        controls.Children.Add(moreButton);
        Grid.SetColumn(controls, 2);
        all.Children.Add(controls);

        Child = all;
        conversation.Changed += () => Dispatcher.BeginInvoke(Draw);
        Show(null, null);
    }

    /// <summary>What the server last said of itself, or why it didn't answer.</summary>
    public void Show(Health? now, string? trouble)
    {
        (health, stale) = (now, false);
        if (now is null)
        {
            connection.Set(trouble is null ? "Starting" : "Offline", trouble is null ? Ui.Wait : Ui.Trouble, trouble is null ? "Aura Server is starting." : $"Aura Server is unavailable: {trouble}");
            model.Set("Checking", Ui.Dim, "The model hasn't been checked yet.");
            safeguards.Set("Checking", Ui.Dim, "Aura's safeguards haven't been checked yet.");
        }
        else
        {
            connection.Set("Connected", Ui.Go, $"Aura Server is connected.\nVault: {now.Vault}\nSearch: {now.SearchMode}");
            var detail = now.RuntimeHealth is { } runtime ? $"{runtime.Model}: {runtime.Detail}" : $"{now.Model}: the model hasn't been checked yet.";
            var (word, colour) = now.RuntimeHealth?.State switch
            {
                "loaded" => ("Model ready", Ui.Go),
                "loading" => ("Model loading", Ui.Wait),
                "idle" => ("Model idle", Ui.Dim),  // normal: it loads with the next message
                "unavailable" => ("No model", Ui.Trouble),
                "unknown" => ("Cloud model", Ui.Accent),
                _ => ("Checking", Ui.Dim),
            };
            model.Set(word, colour, detail);
            if (now.GovernanceHealth is { } governance)
            {
                var attention = governance.OptionalConnectionAttention;
                var said = attention.Count == 0 ? governance.Agent.Detail : $"Optional connection attention: {string.Join(", ", attention)}. {governance.Agent.Detail}";
                safeguards.Set(governance.State == "attention" ? "Review needed" : "Safeguards on", governance.State == "attention" ? Ui.Wait : Ui.Go, said);
            }
            else
            {
                safeguards.Set("Checking", Ui.Dim, "Aura's safeguards haven't been checked yet.");
            }
        }
        Draw();
    }

    /// <summary>Where the current turn is, under the lights: nothing when nothing is happening.</summary>
    private void Draw()
    {
        // What the server last said is a few seconds old. Once this window's own turn has ended or its
        // card is answered, that is newer: the server's word counts again from its next answer.
        var mine = conversation.Running || conversation.Waiting is not null;
        if (active && !mine)
        {
            stale = true;
        }
        active = mine;
        var waits = conversation.Waiting is not null || (!stale && health?.AwaitingApproval == true);
        var working = conversation.Running || (!stale && health?.Busy == true);
        stage.Text = waits ? "Waiting for your answer" : working ? "Working" : "";
        stage.Foreground = waits ? Ui.Wait : Ui.Dim;
        stage.Visibility = stage.Text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        progress.Visibility = working && !waits ? Visibility.Visible : Visibility.Collapsed;
    }

    /// <summary>One status light: a small dot and a short word, with the full detail on hover.</summary>
    private sealed class Light : StackPanel
    {
        private readonly System.Windows.Shapes.Ellipse dot = new() { Width = 6, Height = 6, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 1, 4, 0) };
        private readonly TextBlock word = new() { FontSize = 11, FontWeight = FontWeights.Medium, Foreground = Ui.Dim, TextWrapping = TextWrapping.NoWrap };

        public Light()
        {
            Orientation = Orientation.Horizontal;
            Margin = new Thickness(0, 0, 10, 2);
            Children.Add(dot);
            Children.Add(word);
        }

        public void Set(string label, Brush colour, string detail)
        {
            (word.Text, dot.Fill, ToolTip) = (label, colour, detail);
            System.Windows.Automation.AutomationProperties.SetName(this, $"{label}: {detail}");
        }
    }
}
