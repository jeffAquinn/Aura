using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using Aura.Client;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The conversation: its lines, the card that waits, and the box the person writes in. It
/// shows what the conversation's store holds and decides nothing itself: whether a card can be
/// answered, and whether Allow may be offered, are the store's and the core's to say.</summary>
internal sealed class ChatView : Grid
{
    private readonly ConversationStore store;
    private readonly Server server;
    private readonly Action turnEnded;
    private readonly StackPanel lines = new() { Margin = new Thickness(20, 12, 20, 12) };
    private readonly ScrollViewer scroll = new() { VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
    private readonly List<(Shown Line, TextBlock Text)> shown = [];
    private readonly Border cardPlace = new() { Margin = new Thickness(20, 0, 20, 8) };
    private readonly StackPanel unsure = new() { Orientation = Orientation.Horizontal, Margin = new Thickness(20, 0, 20, 8), Visibility = Visibility.Collapsed };
    private readonly TextBox input = new() { AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, MinHeight = 38, MaxHeight = 160, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, FontSize = 14 };
    private readonly Button send;
    private readonly Button stop;
    private readonly TextBlock room = Ui.Text("", 12, dim: true);
    private string? cardShown;
    private bool wasRunning;
    private bool drawing;
    private bool read;
    private ChatCapacity? capacity;

    public ChatView(ConversationStore store, Server server, Action turnEnded)
    {
        (this.store, this.server, this.turnEnded) = (store, server, turnEnded);
        RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

        scroll.Content = lines;
        Children.Add(scroll);

        unsure.Children.Add(Ui.Text("Aura may be waiting for an answer. Asking the server what waits…", 13, dim: true));
        var ask = Ui.Button("Ask again", async () => await store.AskWhatWaits());
        ask.Margin = new Thickness(12, 0, 0, 0);
        unsure.Children.Add(ask);
        SetRow(unsure, 1);
        Children.Add(unsure);

        SetRow(cardPlace, 2);
        Children.Add(cardPlace);

        send = Ui.Button("Send", Say);
        stop = Ui.Button("Stop", async () => await store.Stop());
        stop.Visibility = Visibility.Collapsed;
        input.PreviewKeyDown += (_, key) =>
        {
            // Enter sends; Shift+Enter is a new line.
            if (key.Key == Key.Enter && (Keyboard.Modifiers & ModifierKeys.Shift) == 0)
            {
                key.Handled = true;
                Say();
            }
        };
        input.TextChanged += (_, _) => Buttons();
        var row = new Grid { Margin = new Thickness(20, 0, 20, 14) };
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        row.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        row.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        row.Children.Add(input);
        var buttons = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Bottom, Margin = new Thickness(10, 0, 0, 0) };
        buttons.Children.Add(send);
        buttons.Children.Add(stop);
        SetColumn(buttons, 1);
        row.Children.Add(buttons);
        room.Margin = new Thickness(2, 4, 0, 0);
        SetRow(room, 1);
        row.Children.Add(room);
        SetRow(row, 3);
        Children.Add(row);

        // The view listens for as long as its store lives, shown or not. A tab's content is unloaded
        // each time another tab is shown and loaded again on the way back, so a view that stopped
        // listening when it was unloaded would never show the next line, or the card that waits.
        store.Changed += Changed;
        Loaded += async (_, _) =>
        {
            Draw();
            if (!read)
            {
                read = true;
                await store.Load();
            }
            await Room();
            input.Focus();
        };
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

    private async void Say()
    {
        var text = input.Text.Trim();
        if (text.Length == 0 || store.Running || store.Waiting is not null || store.Unsure)
        {
            return;
        }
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
        unsure.Visibility = store.Unsure && !running ? Visibility.Visible : Visibility.Collapsed;
        stop.Visibility = running ? Visibility.Visible : Visibility.Collapsed;
        send.Visibility = running ? Visibility.Collapsed : Visibility.Visible;
        input.IsEnabled = card is null;
        Buttons();
        RoomText();
        if (wasRunning && !running)
        {
            turnEnded();
            _ = Room();
        }
        wasRunning = running;
    }

    private void Buttons() => send.IsEnabled = !store.Running && store.Waiting is null && !store.Unsure && input.Text.Trim().Length > 0;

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

    /// <summary>The line under the box: the room last counted, and whether a card waits now.</summary>
    private void RoomText()
    {
        if (capacity is null)
        {
            return;
        }
        var most = Math.Min(capacity.MaxCharacters ?? capacity.TransportMaxCharacters, capacity.TransportMaxCharacters);
        input.MaxLength = Math.Max(0, most);  // none where the server counts no room: the person can still write, and the server says why it won't take it
        room.Text = most > 0
            ? $"{capacity.Model} · up to {most:N0} characters in a message" + (store.Waiting is null ? "" : " · answer the request above before writing")
            : $"{capacity.Model} · the server counts no room for a message with this model: its context is too small for Aura. Choose another under Models.";
    }

    private static (FrameworkElement Box, TextBlock Text) Bubble(Shown line)
    {
        var text = new TextBlock { Text = line.Text.TrimEnd(), TextWrapping = TextWrapping.Wrap, FontSize = 14 };  // a model often ends on blank lines
        var box = new Border { Child = text, Padding = new Thickness(12, 8, 12, 8), CornerRadius = new CornerRadius(8), Margin = new Thickness(0, 4, 0, 4), MaxWidth = 760, HorizontalAlignment = HorizontalAlignment.Left };
        switch (line.Kind)
        {
            case "user":
                box.HorizontalAlignment = HorizontalAlignment.Right;
                box.Background = Ui.Paint("AccentFillColorDefaultBrush", SystemColors.HighlightBrush);
                text.Foreground = Ui.Paint("TextOnAccentFillColorPrimaryBrush", SystemColors.HighlightTextBrush);
                break;
            case "aura":
                box.Background = Ui.Paint("CardBackgroundFillColorDefaultBrush", Brushes.Transparent);
                box.BorderBrush = Ui.Line;
                box.BorderThickness = new Thickness(1);
                break;
            case "trouble":
                text.Foreground = Ui.Trouble;
                box.BorderBrush = Ui.Trouble;
                box.BorderThickness = new Thickness(1);
                break;
            default:  // status: what Aura is doing
                text.Foreground = Ui.Dim;
                text.FontSize = 12.5;
                box.Padding = new Thickness(12, 2, 12, 2);
                box.Margin = new Thickness(0, 1, 0, 1);
                break;
        }
        var copy = new MenuItem { Header = "Copy" };
        copy.Click += (_, _) => Clipboard.SetText(text.Text);
        box.ContextMenu = new ContextMenu { Items = { copy } };
        return (box, text);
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
        var buttons = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 12, 0, 0) };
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
            Child = new ScrollViewer { Content = all, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, MaxHeight = 420 },
            Padding = new Thickness(16, 12, 16, 14),
            CornerRadius = new CornerRadius(8),
            BorderThickness = new Thickness(2),
            BorderBrush = Ui.Paint("SystemFillColorCautionBrush", Brushes.DarkOrange),
            Background = Ui.Paint("CardBackgroundFillColorDefaultBrush", Brushes.Transparent),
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
