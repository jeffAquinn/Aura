using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using Aura.Client;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The conversation, laid out as the Mac app's panel: the welcome or the transcript, the
/// card that waits, and the chat box. It shows what the conversation's store holds and decides
/// nothing itself: whether a card can be answered, and whether Allow may be offered, are the
/// store's and the core's to say.</summary>
internal sealed class ChatView : Grid
{
    /// <summary>The chat's text size, and the most lines the box shows before it scrolls (the Mac's 15).</summary>
    private static double TextSize => Look.Now.TextSize;
    private const int MaxLines = 15;

    private readonly ConversationStore store;
    private readonly Server server;
    private readonly Action turnEnded;
    private readonly Action openModels;
    private readonly Action<string?> openHol;
    private readonly StackPanel lines = new() { Margin = new Thickness(14, 12, 14, 12) };
    private readonly ScrollViewer scroll = new() { VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
    private readonly FrameworkElement welcome = Welcome();
    private readonly List<(Shown Line, TextBlock Text)> shown = [];
    private readonly Border cardPlace = new() { Margin = new Thickness(12, 0, 12, 0) };
    private readonly StackPanel unsure = new() { Orientation = Orientation.Horizontal, Margin = new Thickness(16, 0, 16, 8), Visibility = Visibility.Collapsed };
    private readonly TextBox input = new()
    {
        AcceptsReturn = true,
        TextWrapping = TextWrapping.Wrap,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        FontSize = TextSize,
        Background = Brushes.Transparent,
        BorderThickness = new Thickness(0),
        Padding = new Thickness(0, 6, 0, 6),
        MaxHeight = TextSize * 1.35 * MaxLines + 12,
        VerticalAlignment = VerticalAlignment.Center,
        SpellCheck = { IsEnabled = true },  // Windows' own, on this machine: nothing is sent until Send
    };
    private readonly TextBlock placeholder = new() { FontSize = TextSize, Foreground = Ui.Dim, IsHitTestVisible = false, VerticalAlignment = VerticalAlignment.Center, TextTrimming = TextTrimming.CharacterEllipsis };
    private readonly TextBlock count = new() { FontSize = 11, FontFamily = Ui.Mono, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(6, 0, 6, 0), Visibility = Visibility.Collapsed };
    private readonly TextBlock noRoom = Ui.Text("", 12.5);
    private readonly TextBlock modelName = new() { FontSize = 11, FontWeight = FontWeights.SemiBold, TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(3, 0, 0, 0) };
    private Border composerBox = new();
    private readonly Button modelChip;
    private readonly Button structure;
    private readonly Button send;
    private readonly Button stop;
    private string? cardShown;
    private bool wasRunning;
    private bool drawing;
    private bool read;
    private ChatCapacity? capacity;
    private Models? models;
    private ScrollViewer? cardScroll;

    /// <summary>How tall a card's own scroller may be: what the view has left above the chat box, so
    /// the card's buttons are never under the window's edge, however small the window.</summary>
    private double CardRoom => Math.Clamp(ActualHeight - 150, 90, 360);

    public ChatView(ConversationStore store, Server server, Action turnEnded, Action openModels, Action<string?> openHol)
    {
        (this.store, this.server, this.turnEnded, this.openModels, this.openHol) = (store, server, turnEnded, openModels, openHol);
        RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

        scroll.Content = lines;
        Children.Add(scroll);
        Children.Add(welcome);

        unsure.Children.Add(Ui.Text("Aura may be waiting for an answer. Asking the server what waits…", 13, dim: true));
        var ask = Ui.Button("Ask again", async () => await store.AskWhatWaits());
        ask.Margin = new Thickness(12, 0, 0, 0);
        unsure.Children.Add(ask);
        SetRow(unsure, 1);
        Children.Add(unsure);

        SetRow(cardPlace, 2);
        Children.Add(cardPlace);

        noRoom.Foreground = Ui.Trouble;
        noRoom.Margin = new Thickness(16, 6, 16, 0);
        noRoom.Visibility = Visibility.Collapsed;
        SetRow(noRoom, 3);
        Children.Add(noRoom);

        modelChip = ModelChip();
        structure = StructureMenu();
        send = Ui.Round(Ui.IconSend, "Send", Say);
        stop = Ui.Round(Ui.IconStop, "Stop", async () => await store.Stop());
        stop.Visibility = Visibility.Collapsed;
        var composer = Composer();
        SetRow(composer, 4);
        Children.Add(composer);

        // The view listens for as long as its store lives, shown or not.
        store.Changed += Changed;
        // The look set in Settings shows at once, for as long as the view is on screen.
        Loaded += (_, _) =>
        {
            Look.Changed -= Looks;
            Look.Changed += Looks;
        };
        Unloaded += (_, _) => Look.Changed -= Looks;
        SizeChanged += (_, _) =>
        {
            if (cardScroll is not null)
            {
                cardScroll.MaxHeight = CardRoom;
            }
        };
        Loaded += async (_, _) =>
        {
            Draw();
            if (!read)
            {
                read = true;
                await store.Load();
            }
            await Task.WhenAll(Room(), LoadModels());
            input.Focus();
        };
    }

    /// <summary>The chat box, as the Mac app's: one rounded box in the colour of the person's own
    /// bubble, holding the model's chip, the text, the lists menu, the count near the limit, and the
    /// round button that sends or stops.</summary>
    private Border Composer()
    {
        // The text box draws nothing of its own: the rounded box around it is the field.
        var host = new FrameworkElementFactory(typeof(ScrollViewer), "PART_ContentHost");
        input.Template = new ControlTemplate(typeof(TextBox)) { VisualTree = host };
        input.Foreground = Look.Now.Text(mine: true);
        input.CaretBrush = Look.Now.Text(mine: true);
        System.Windows.Automation.AutomationProperties.SetName(input, "Ask Aura");
        input.PreviewKeyDown += (_, key) =>
        {
            if (key.Key != Key.Enter || (Keyboard.Modifiers & ~ModifierKeys.Shift) != 0)
            {
                return;
            }
            // Enter sends. Shift+Enter starts a new line, and the next item in a list. Held down it
            // repeats, and never sends.
            key.Handled = true;
            if ((Keyboard.Modifiers & ModifierKeys.Shift) != 0)
            {
                Change(ComposerText.NewLine);
            }
            else if (!key.IsRepeat)
            {
                Say();
            }
        };
        input.TextChanged += (_, _) => Buttons();

        var row = new Grid();
        foreach (var width in new[] { GridLength.Auto, GridLength.Auto, new GridLength(1, GridUnitType.Star), GridLength.Auto, GridLength.Auto, GridLength.Auto })
        {
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = width });
        }
        row.Children.Add(modelChip);
        var divider = new Border { Width = 1, Height = 26, Background = Ui.Primary, Opacity = 0.5, Margin = new Thickness(5, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center };
        SetColumn(divider, 1);
        row.Children.Add(divider);
        var field = new Grid();
        field.Children.Add(placeholder);
        field.Children.Add(input);
        SetColumn(field, 2);
        row.Children.Add(field);
        var tools = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Bottom };
        tools.Children.Add(DeveloperMenu());
        tools.Children.Add(structure);
        SetColumn(tools, 3);
        row.Children.Add(tools);
        SetColumn(count, 4);
        row.Children.Add(count);
        var buttons = new Grid { VerticalAlignment = VerticalAlignment.Bottom };
        buttons.Children.Add(send);
        buttons.Children.Add(stop);
        SetColumn(buttons, 5);
        row.Children.Add(buttons);

        var box = new Border
        {
            Child = row,
            Margin = new Thickness(12),
            Padding = new Thickness(8, 6, 6, 6),
            CornerRadius = new CornerRadius(18),
            Background = Look.Now.Bubble(mine: true),
            BorderBrush = Ui.Line,
            BorderThickness = new Thickness(1),
        };
        composerBox = box;
        (input.FontFamily, placeholder.FontFamily) = (Look.Now.Family, Look.Now.Family);
        // In a narrower panel the text needs the room; Shift+Enter still works.
        box.SizeChanged += (_, _) => structure.Visibility = box.ActualWidth >= 400 ? Visibility.Visible : Visibility.Collapsed;
        box.MouseLeftButtonDown += (_, _) => input.Focus();
        return box;
    }

    /// <summary>Which model answers, in the box's left lane: its name, and a menu of the models the
    /// server lists. Choosing one makes it the Chat role's model, which is what the server keeps;
    /// the Mac's choice for one conversation alone isn't in the Windows client's routes yet.</summary>
    private Button ModelChip()
    {
        var content = new DockPanel { Margin = new Thickness(7, 0, 7, 0) };
        var glyph = Ui.Glyph(Ui.IconModel, 11);
        DockPanel.SetDock(glyph, Dock.Left);
        content.Children.Add(glyph);
        content.Children.Add(modelName);
        modelName.Text = "Model";
        Button? chip = null;
        chip = Ui.Plain(content, "Choose the model for your Aura messages", () =>
        {
            var menu = ModelMenu();
            menu.PlacementTarget = chip;
            menu.Placement = System.Windows.Controls.Primitives.PlacementMode.Top;
            menu.IsOpen = true;
        }, radius: 13);
        (chip.Width, chip.Height) = (104, 26);
        chip.HorizontalContentAlignment = HorizontalAlignment.Stretch;
        chip.VerticalAlignment = VerticalAlignment.Bottom;
        chip.Margin = new Thickness(0, 0, 0, 1);
        return chip;
    }

    private static readonly (string Title, Func<Models, IReadOnlyList<string>> Listed, string Provider)[] Sections =
    [
        ("Local Ollama", models => models.OllamaModels, "ollama"), ("Local llama.cpp", models => models.LlamacppModels, "llamacpp"),
        ("Local MLX", models => models.MlxModels, "mlx"), ("Local oMLX", models => models.OmlxModels, "omlx"),
        ("Anthropic cloud", models => models.AnthropicKeySet ? models.AnthropicModels : [], "anthropic"),
    ];

    private ContextMenu ModelMenu()
    {
        var menu = new ContextMenu();
        var now = models?.Roles.GetValueOrDefault("chat");
        if (models is not null)
        {
            foreach (var (title, listed, provider) in Sections)
            {
                var names = listed(models);
                if (names.Count == 0)
                {
                    continue;
                }
                menu.Items.Add(new MenuItem { Header = title, IsEnabled = false });
                foreach (var name in names)
                {
                    var item = new MenuItem { Header = name, IsCheckable = true, IsChecked = now is not null && now.Provider == provider && now.Model == name };
                    item.Click += async (_, _) => await Choose(new ModelChoice { Provider = provider, Model = name });
                    menu.Items.Add(item);
                }
            }
            menu.Items.Add(new Separator());
        }
        var settings = new MenuItem { Header = "Model settings" };
        settings.Click += (_, _) => openModels();
        menu.Items.Add(settings);
        return menu;
    }

    /// <summary>Read again what another window may have changed: the chat model's name and the room
    /// it leaves for a message.</summary>
    public async Task Refresh()
    {
        if (IsLoaded && !store.Running)
        {
            await Task.WhenAll(Room(), LoadModels());
        }
    }

    private async Task LoadModels()
    {
        var (listed, _) = await server.Read<Models>(() => server.Asks.Get("/v1/models"));
        if (listed is not null)
        {
            ShowModels(listed);
        }
    }

    private void ShowModels(Models listed)
    {
        models = listed;
        var chat = listed.Roles.GetValueOrDefault("chat");
        modelName.Text = chat is null ? "Model" : Short(chat.Model);
        modelChip.ToolTip = chat is null ? "Choose the model for your Aura messages" : $"{chat.Model}: choose the model for your Aura messages";
    }

    /// <summary>A long model name, shortened in the middle so its family and size stay readable.</summary>
    private static string Short(string name, int length = 12)
    {
        if (name.Length <= length)
        {
            return name;
        }
        var head = (length - 1) / 2;
        return $"{name[..head]}…{name[^(length - 1 - head)..]}";
    }

    private async Task Choose(ModelChoice choice)
    {
        if (models is null || store.Running)
        {
            return;
        }
        // The roles as they are now, not as they were when this view last read them: the Models
        // window may have saved others since, and every role is sent.
        var (now, unread) = await server.Read<Models>(() => server.Asks.Get("/v1/models"));
        if (now is null)
        {
            MessageBox.Show(Window.GetWindow(this), unread ?? "The model wasn't changed.", "Aura", MessageBoxButton.OK, MessageBoxImage.Warning);
            return;
        }
        models = now;
        var roles = models.Roles.ToDictionary(role => role.Key, role => role.Key == "chat" ? choice : role.Value);
        var (saved, trouble) = await server.Read<Models>(() => server.Asks.ChooseModels(roles));
        if (saved is null)
        {
            MessageBox.Show(Window.GetWindow(this), trouble ?? "The model wasn't changed.", "Aura", MessageBoxButton.OK, MessageBoxImage.Warning);
            return;
        }
        ShowModels(saved);
        await Room();
    }

    /// <summary>New lines and lists by mouse, for the text at the caret or selected.</summary>
    private Button StructureMenu()
    {
        var menu = new ContextMenu();
        void Add(string name, Func<string, int, int, ComposerText.Edit> make)
        {
            var item = new MenuItem { Header = name };
            item.Click += (_, _) => Change(make);
            menu.Items.Add(item);
        }
        Add("New line (Shift+Enter)", ComposerText.NewLine);
        Add("New paragraph", ComposerText.NewParagraph);
        menu.Items.Add(new Separator());
        Add("Bulleted list", (text, start, length) => ComposerText.List(ComposerText.ListKind.Bullets, text, start, length));
        Add("Numbered list", (text, start, length) => ComposerText.List(ComposerText.ListKind.Numbers, text, start, length));
        Button? button = null;
        button = Ui.Plain(Ui.Glyph(Ui.IconList, 13), "New lines and lists", () =>
        {
            menu.PlacementTarget = button;
            menu.Placement = System.Windows.Controls.Primitives.PlacementMode.Top;
            menu.IsOpen = true;
        });
        (button.Width, button.Height) = (26, 26);
        button.VerticalAlignment = VerticalAlignment.Bottom;
        button.Margin = new Thickness(2, 0, 0, 1);
        return button;
    }

    /// <summary>The Mac's `</>` picker: who the work goes to. Aura is the chat as it is; Claude Code
    /// and Codex are Create, in the HOL Terminal. A Developer that can't run is shown with the reason
    /// and can't be picked. On the Mac the next message then proposes a blueprint; here the pick
    /// opens the HOL Terminal's launch card with that Developer chosen.</summary>
    private Button DeveloperMenu()
    {
        Button? button = null;
        var mark = new TextBlock { Text = "</>", FontFamily = Ui.Mono, FontSize = 11.5, FontWeight = FontWeights.SemiBold, VerticalAlignment = VerticalAlignment.Center };
        button = Ui.Plain(mark, "Send work to Aura, or to Claude Code or Codex as Create", async () =>
        {
            var menu = new ContextMenu { PlacementTarget = button, Placement = System.Windows.Controls.Primitives.PlacementMode.Top };
            menu.Items.Add(new MenuItem { Header = "Aura", IsCheckable = true, IsChecked = !HolView.Running, IsEnabled = false });
            var (listed, trouble) = await server.Read<Developers>(() => server.Asks.Get("/v1/developer"));
            foreach (var engine in listed?.Engines ?? [])
            {
                var item = new MenuItem { Header = $"{engine.Label} (Create)", IsEnabled = engine.Problem is null };
                if (engine.Problem is { } problem)
                {
                    item.ToolTip = SettingsView.Here(problem).Replace("under Keys below", "under Keys in Settings");
                    ToolTipService.SetShowOnDisabled(item, true);
                }
                item.Click += (_, _) => openHol(engine.Name);
                menu.Items.Add(item);
            }
            if (listed is null)
            {
                menu.Items.Add(new MenuItem { Header = trouble ?? "Aura is offline.", IsEnabled = false });
            }
            if (HolView.Running)
            {
                menu.Items.Add(new Separator());
                var open = new MenuItem { Header = "Open the running session" };
                open.Click += (_, _) => openHol(null);
                menu.Items.Add(open);
            }
            menu.IsOpen = true;
        });
        (button.Width, button.Height) = (32, 26);
        button.VerticalAlignment = VerticalAlignment.Bottom;
        button.Margin = new Thickness(0, 0, 0, 1);
        System.Windows.Automation.AutomationProperties.SetName(button, "Developer");
        return button;
    }

    /// <summary>Through the box's own editor, so the caret and undo follow. The box ends its lines
    /// with a return and a line feed; the edit is worked out on the text with line feeds alone.</summary>
    private void Change(Func<string, int, int, ComposerText.Edit> make)
    {
        if (!input.IsEnabled)
        {
            return;
        }
        var raw = input.Text;
        var (start, plain) = ComposerText.Plain(raw, input.SelectionStart);
        var (end, _) = ComposerText.Plain(raw, input.SelectionStart + input.SelectionLength);
        var edit = make(plain, start, end - start);
        var (from, to) = (ComposerText.Raw(raw, edit.Start), ComposerText.Raw(raw, edit.Start + edit.Length));
        var written = edit.Text.Replace("\n", "\r\n", StringComparison.Ordinal);
        input.Focus();
        input.Select(from, to - from);
        input.SelectedText = written;
        input.Select(from + written.Length, 0);
    }

    /// <summary>The store changed, on whatever thread: draw once, on the window's own.</summary>
    private void Changed()
    {
        lock (shown)
        {
            if (drawing)
            {
                return;
            }
            drawing = true;
        }
        Dispatcher.BeginInvoke(() =>
        {
            lock (shown)
            {
                drawing = false;
            }
            Draw();
        });
    }

    private string Draft => input.Text.Replace("\r\n", "\n", StringComparison.Ordinal).Trim();

    /// <summary>The most the server takes in one message with this model, or null where it keeps no limit.</summary>
    private int? Limit => capacity?.MaxCharacters;

    private bool CanSend => !store.Running && store.Waiting is null && !store.Unsure && Draft.Length > 0 && (Limit is not { } limit || input.Text.Length <= limit);

    /// <summary>Settings changed how the chat looks: every line is drawn again, and the box takes the new size.</summary>
    private void Looks()
    {
        var look = Look.Now;
        (input.FontSize, input.FontFamily, input.MaxHeight) = (look.TextSize, look.Family, look.TextSize * 1.35 * MaxLines + 12);
        (placeholder.FontSize, placeholder.FontFamily) = (look.TextSize, look.Family);
        composerBox.Background = look.Bubble(mine: true);
        (input.Foreground, input.CaretBrush) = (look.Text(mine: true), look.Text(mine: true));  // what is typed reads on the box as it does on the bubble
        lines.Children.Clear();
        shown.Clear();
        Draw();
    }

    private async void Say()
    {
        if (!CanSend)
        {
            return;
        }
        var text = Draft;
        input.Clear();
        try
        {
            if (!await store.Say(text) && !store.Lines.Any(line => line.Kind == "user" && line.Text == text))
            {
                input.Text = text;  // it was not sent: the person's words are still theirs to send
            }
        }
        catch (Exception fault) when (fault is not OutOfMemoryException)
        {
            MessageBox.Show(Window.GetWindow(this), $"The turn ended with an error in the app: {fault.Message}", "Aura");
        }
    }

    private void Draw()
    {
        var now = store.Lines;
        var atEnd = scroll.VerticalOffset >= scroll.ScrollableHeight - 40;
        var same = now.Count >= shown.Count && shown.Select((one, at) => one.Line.Kind == now[at].Kind && now[at].Text.StartsWith(one.Line.Text, StringComparison.Ordinal)).All(holds => holds);
        if (!same)
        {
            lines.Children.Clear();
            shown.Clear();
            _ = Room();  // another conversation: the room for a message is counted again
        }
        for (var at = 0; at < now.Count; at++)
        {
            if (at < shown.Count)
            {
                if (!ReferenceEquals(shown[at].Line, now[at]) && shown[at].Line.Text != now[at].Text)
                {
                    shown[at].Text.Text = now[at].Text.TrimEnd();
                    shown[at] = (now[at], shown[at].Text);
                }
                continue;
            }
            var (box, text) = Bubble(now[at]);
            lines.Children.Add(box);
            shown.Add((now[at], text));
        }
        if (atEnd)
        {
            scroll.ScrollToEnd();
        }

        var card = store.Waiting;
        if (card?.ApprovalId != cardShown)
        {
            cardShown = card?.ApprovalId;
            cardPlace.Child = card is null ? null : CardPanel(card);
            if (card is not null)
            {
                scroll.ScrollToEnd();
            }
        }
        var running = store.Running;
        // The welcome stands in for an empty conversation, as on the Mac.
        var empty = now.Count == 0 && !running && card is null;
        welcome.Visibility = empty ? Visibility.Visible : Visibility.Collapsed;
        scroll.Visibility = empty ? Visibility.Collapsed : Visibility.Visible;
        unsure.Visibility = store.Unsure && !running ? Visibility.Visible : Visibility.Collapsed;
        stop.Visibility = running ? Visibility.Visible : Visibility.Collapsed;
        send.Visibility = running ? Visibility.Collapsed : Visibility.Visible;
        input.IsEnabled = card is null;
        structure.IsEnabled = card is null;
        modelChip.IsEnabled = !running && card is null;
        Buttons();
        RoomText();
        if (wasRunning && !running)
        {
            turnEnded();
            _ = Room();
        }
        wasRunning = running;
    }

    private void Buttons()
    {
        send.IsEnabled = CanSend;
        placeholder.Text = store.Waiting is not null ? "Answer the approval request first" : "Ask Aura…";
        placeholder.Visibility = input.Text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        // Shown near the limit only, as on the Mac.
        var written = input.Text.Length;
        if (Limit is { } limit && limit > 0 && written > 0 && written >= limit * 4 / 5)
        {
            count.Text = $"{written:N0} / {limit:N0}";
            count.Foreground = written > limit ? Ui.Trouble : Ui.Dim;
            count.ToolTip = "Available input adapts to the loaded model's context window and reply headroom.";
            count.Visibility = Visibility.Visible;
        }
        else
        {
            count.Visibility = Visibility.Collapsed;
        }
    }

    /// <summary>How much the person can write in the next message, as the server counts it.</summary>
    private async Task Room()
    {
        var (counted, _) = await server.Read<ChatCapacity>(server.Asks.ChatCapacity);
        if (counted is not null)
        {
            capacity = counted;
            RoomText();
        }
    }

    /// <summary>The room last counted: the box takes no more than the transport does, and a model with
    /// no room for a message at all is said above the box.</summary>
    private void RoomText()
    {
        if (capacity is null)
        {
            return;
        }
        input.MaxLength = Math.Max(0, capacity.TransportMaxCharacters);
        var none = Math.Min(capacity.MaxCharacters ?? capacity.TransportMaxCharacters, capacity.TransportMaxCharacters) <= 0;
        noRoom.Text = none ? $"The server counts no room for a message with {capacity.Model}: its context is too small for Aura. Choose another model." : "";
        noRoom.Visibility = none ? Visibility.Visible : Visibility.Collapsed;
        Buttons();
    }

    /// <summary>Whenever the conversation is empty: Aura's portrait and a short greeting, in the
    /// Mac app's own words.</summary>
    private static FrameworkElement Welcome()
    {
        var all = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(24, 12, 24, 12) };
        var portrait = Ui.Portrait(80, aura: true);
        portrait.HorizontalAlignment = HorizontalAlignment.Center;
        all.Children.Add(portrait);
        var hello = Ui.Text("Hi, I'm Aura.", 22, bold: true);
        hello.HorizontalAlignment = HorizontalAlignment.Center;
        hello.Margin = new Thickness(0, 18, 0, 18);
        all.Children.Add(hello);
        var points = new StackPanel();
        foreach (var point in new[]
        {
            "A Framework for turning complex ideas into reality.",
            "A self-governing ecosystem where multi-agent teams navigate complex logic and sustained execution.",
            "Designed to reduce the friction of building software.",
        })
        {
            var line = Ui.Text($"•  {point}", 13.5, dim: true);
            line.TextAlignment = TextAlignment.Center;
            line.Margin = new Thickness(0, 5, 0, 5);
            points.Children.Add(line);
        }
        all.Children.Add(new Border
        {
            Child = points,
            Padding = new Thickness(20, 15, 20, 15),
            MaxWidth = 520,
            CornerRadius = new CornerRadius(18),
            Background = Ui.Surface,
            BorderBrush = Ui.Line,
            BorderThickness = new Thickness(1),
        });
        return new ScrollViewer { Content = all, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
    }

    /// <summary>One line of the conversation. The person's is at the right and Aura's at the left,
    /// each beside its portrait, in the Mac app's bubbles; what Aura is doing, and trouble, are
    /// plain lines.</summary>
    private static (FrameworkElement Box, TextBlock Text) Bubble(Shown line)
    {
        var look = Look.Now;
        var text = new TextBlock { Text = line.Text.TrimEnd(), TextWrapping = TextWrapping.Wrap, FontSize = TextSize, FontFamily = look.Family };  // a model often ends on blank lines
        var copy = new MenuItem { Header = "Copy Message" };
        copy.Click += (_, _) => Ui.Copy(text.Text);
        var menu = new ContextMenu { Items = { copy } };
        if (line.Kind is not ("user" or "aura"))
        {
            text.FontSize = line.Kind == "trouble" ? TextSize * 0.92 : 12.5;
            text.Foreground = line.Kind == "trouble" ? Ui.Wait : Ui.Dim;
            text.Margin = new Thickness(look.AvatarPoints + 8, line.Kind == "trouble" ? 6 : 1, 8, line.Kind == "trouble" ? 6 : 1);
            text.ContextMenu = menu;
            return (text, text);
        }
        var mine = line.Kind == "user";
        var bubble = new Border
        {
            Child = text,
            Padding = new Thickness(look.Padding, Math.Max(6, look.Padding - 5), look.Padding, Math.Max(6, look.Padding - 5)),
            CornerRadius = new CornerRadius(16),
            Background = look.Bubble(mine),  // no outline, as on the Mac
            ContextMenu = menu,
        };
        if (look.OwnText(mine) is { } colour)
        {
            text.Foreground = colour;  // otherwise the theme's own, which follows light and dark
        }
        var row = new DockPanel { Margin = new Thickness(0, 5, 0, 5), HorizontalAlignment = mine ? HorizontalAlignment.Right : HorizontalAlignment.Left, LastChildFill = true };
        var portrait = Ui.Portrait(look.AvatarPoints, aura: !mine);
        portrait.Margin = new Thickness(0, 0, 8, 0);
        DockPanel.SetDock(portrait, Dock.Left);
        row.Children.Add(portrait);
        if (mine)
        {
            row.Margin = new Thickness(40, 5, 0, 5);  // the person's own never reach the left edge
            row.Children.Add(bubble);
            return (row, text);
        }
        // Aura's reply can be copied with one press, shown while the pointer is over it.
        var copied = Ui.Plain(Ui.Glyph(Ui.IconCopy, 12), "Copy this reply", () => Ui.Copy(text.Text));
        (copied.Width, copied.Height) = (24, 24);
        copied.VerticalAlignment = VerticalAlignment.Bottom;
        copied.Margin = new Thickness(4, 0, 0, 0);
        copied.Opacity = 0;
        DockPanel.SetDock(copied, Dock.Right);
        row.Children.Add(copied);
        row.Children.Add(bubble);
        row.Background = Brushes.Transparent;
        row.MouseEnter += (_, _) => copied.Opacity = 1;
        row.MouseLeave += (_, _) => copied.Opacity = 0;
        return (row, text);
    }

    /// <summary>The card that waits, as the person is asked: each action in the server's own words, a
    /// plan's steps where it asks to start one, and Deny and Allow. Deny has the focus, and Allow is
    /// offered only where the core says it may be.</summary>
    private Border CardPanel(Card card)
    {
        var all = new StackPanel();
        all.Children.Add(Ui.Text("Aura asks for your approval" + (card.Origin is { Length: > 0 } origin ? $" (raised from {origin})" : ""), 15, bold: true));
        var ticks = new List<CheckBox>();
        foreach (var action in card.Actions)
        {
            var one = new StackPanel { Margin = new Thickness(0, 10, 0, 0) };
            var words = action.Description.Split('\n');
            one.Children.Add(Ui.Text($"Aura wants to {words[0]}"));
            foreach (var more in words.Skip(1).Where(word => word.Trim().Length > 0))
            {
                one.Children.Add(Ui.Text(more, 13, dim: true));
            }
            if (action.StepServed() is { } step)
            {
                one.Children.Add(Ui.Text($"Step {step.Index} of {step.Total} of the plan “{step.Goal}”: {step.Does}", 13, dim: true));
            }
            if (action.PlanAsked() is { } plan)
            {
                one.Children.Add(Ui.Text($"The plan: {plan.Goal}", 14, bold: true));
                foreach (var (planned, at) in plan.Steps.Select((planned, at) => (planned, at)))
                {
                    one.Children.Add(Ui.Text($"{at + 1}. {planned.Does}  ·  uses {planned.Tool}  ·  done when {planned.DoneWhen}"
                        + (planned.After.Count > 0 ? $"  ·  after {string.Join(", ", planned.After)}" : ""), 13));
                }
                if (plan.Replaces is { } replaced)
                {
                    one.Children.Add(Ui.Text($"It would take the place of the plan that runs now: {replaced.Goal}", 13, dim: true));
                }
            }
            var details = Ui.Shown($"{action.Tool}\n{Ui.Pretty(action.Args)}");
            details.MaxHeight = 220;
            one.Children.Add(new Expander { Header = "What it was asked to do, as it came", Content = details, Margin = new Thickness(0, 4, 0, 0) });
            if (card.Actions.Count > 1)
            {
                var tick = new CheckBox { Content = "Allow this one", Margin = new Thickness(0, 4, 0, 0) };
                ticks.Add(tick);
                one.Children.Add(tick);
            }
            all.Children.Add(one);
        }
        var may = CardRules.MayAllow(card);
        if (!may)
        {
            all.Children.Add(Ui.Text("This asks to start a plan whose steps couldn't be shown here, so it can only be denied.", 13, dim: true));
        }
        var buttons = new WrapPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 12, 0, 0) };
        var deny = Ui.Button(card.Actions.Count > 1 ? "Deny all" : "Deny", () => Answer(() => store.Deny(card)));
        var allow = Ui.Button(card.Actions.Count > 1 ? "Allow all" : "Allow", () => Answer(() => store.Allow(card)));
        allow.IsEnabled = may;
        buttons.Children.Add(deny);
        buttons.Children.Add(allow);
        if (card.Actions.Count > 1)
        {
            var some = Ui.Button("Allow only the ticked", () => Answer(() => store.Answer(card, [.. ticks.Select(tick => tick.IsChecked == true)])));
            some.IsEnabled = may;
            buttons.Children.Add(some);
        }
        all.Children.Add(buttons);
        var panel = new Border
        {
            Child = cardScroll = new ScrollViewer { Content = all, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, MaxHeight = CardRoom },
            Padding = new Thickness(16, 12, 16, 14),
            CornerRadius = new CornerRadius(16),
            BorderThickness = new Thickness(2),
            BorderBrush = Ui.Paint("SystemFillColorCautionBrush", Brushes.DarkOrange),
            Background = Ui.Surface,
        };
        panel.Loaded += (_, _) => deny.Focus();  // Enter and Space, with nothing else pressed, deny
        return panel;
    }

    private async void Answer(Func<Task<bool>> give)
    {
        try
        {
            await give();
        }
        catch (Exception fault) when (fault is not OutOfMemoryException)
        {
            MessageBox.Show(Window.GetWindow(this), $"The answer ended with an error in the app: {fault.Message}", "Aura");
        }
    }
}
