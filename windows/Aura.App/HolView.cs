using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Threading;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The HOL Terminal: an approved session started with Claude Code or Codex as Create, in
/// Aura's container. First the launch card (the session, who is Create, what is copied into the
/// container), then the session: the conversation with Create, the container's shell, and Stop.
///
/// A session is the server's and outlives this window: closing the window doesn't end it, and the
/// window shows it again when it is opened. Create's reply doesn't stream; the answer to a message
/// comes when its turn ends, so a message waits, with the time it has taken, however long that is.
///
/// Not here yet, where the Mac has them: the blueprint card before a launch, deciding Create's file
/// changes (the count is shown; they are kept for the Mac, or for when this is built), Trinity's
/// plan cards, save points, kept reviews and computer use.</summary>
internal sealed class HolView : Grid
{
    /// <summary>One line of the conversation: who said it, and what.</summary>
    private sealed record Entry(string Who, string Text);

    /// <summary>The running session, kept beside the window so that closing it loses nothing.</summary>
    private sealed class Live
    {
        public required string Terminal { get; init; }
        public required string Engine { get; init; }
        public required string Session { get; init; }
        public CreateState? Create { get; set; }
        public List<Entry> Said { get; } = [];
        public List<string> Shell { get; } = [];
        public int Next { get; set; }
        public bool Running { get; set; } = true;
        public DateTime? Asked { get; set; }
        public int Waiting { get; set; }
        /// <summary>Counts every change to what is shown, so a window draws the lines again only when they changed.</summary>
        public int Version { get; set; }

        public void Say(string who, string text)
        {
            Said.Add(new(who, text));
            Version++;
        }
    }

    private static Live? live;
    private static bool launching;  // one start at a time, whichever window asked

    /// <summary>Whether a session runs now, for whoever decides what the chat box's picker shows.</summary>
    public static bool Running => live is { Running: true };

    private readonly Server server;
    private readonly string? wanted;
    private readonly DispatcherTimer poll = new() { Interval = TimeSpan.FromSeconds(1) };
    // Made again for each session shown: a control has one parent, and a handler is added once.
    private StackPanel said = new();
    private ScrollViewer saidScroll = new();
    private TextBox shell = new();
    private TextBlock state = new();
    private TextBlock waiting = new();
    private TextBox message = new();
    private TextBox command = new();
    private Button send = new();
    private Button stop = new();
    private bool reading;
    private bool unloaded;
    private int drawn = -1;  // the session's Version the lines were last drawn at

    /// <param name="engine">Who should be Create when the launch card opens ("claude" or "codex"), where the person already chose.</param>
    public HolView(Server server, string? engine = null)
    {
        (this.server, wanted) = (server, engine);
        Margin = new Thickness(20, 16, 20, 16);
        poll.Tick += async (_, _) => await Read();
        Loaded += async (_, _) =>
        {
            unloaded = false;
            await Show();
        };
        Unloaded += (_, _) =>
        {
            unloaded = true;
            poll.Stop();
        };
    }

    private async Task Show()
    {
        Children.Clear();
        RowDefinitions.Clear();
        if (live is null)
        {
            await Launch();
            return;
        }
        Session(live);
        Draw();
        await Read();
        if (live is { Running: true })
        {
            poll.Start();
        }
    }

    // ── the launch card ─────────────────────────────────────────────────────────────────────────

    private async Task Launch(string? trouble = null)
    {
        Children.Clear();
        var all = new StackPanel();
        Children.Add(new ScrollViewer { Content = all, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
        all.Children.Add(Ui.Note("Loading…"));
        var (overview, why) = await server.Read<HolOverview>(() => server.Asks.Get("/v1/hol"));
        all.Children.Clear();
        if (overview is null)
        {
            all.Children.Add(Ui.Warn(why ?? "Aura is offline."));
            all.Children.Add(Ui.Small("Try again", async () => await Launch()));
            return;
        }
        all.Children.Add(Ui.Text("HOL Terminal", 20, bold: true));
        all.Children.Add(Ui.Note(overview.Notice));

        var sessions = new ComboBox { MinWidth = 260 };
        foreach (var one in overview.Sessions)
        {
            sessions.Items.Add(new ComboBoxItem { Content = one.Name.Replace('_', ' '), Tag = one.Name, ToolTip = one.Purpose });
        }
        sessions.SelectedIndex = overview.Sessions.Count > 0 ? 0 : -1;
        var purpose = Ui.Note(overview.Sessions.FirstOrDefault()?.Purpose ?? "");
        sessions.SelectionChanged += (_, _) => purpose.Text = (sessions.SelectedItem as ComboBoxItem)?.ToolTip as string ?? "";

        // Who is Create. A Developer that can't run is shown with the reason and can't be picked.
        var engines = new StackPanel();
        var picks = new List<RadioButton>();
        foreach (var engine in overview.Developers)
        {
            var ready = engine.Problem is null;
            var runsOn = engine.Create is { } create ? $"{create.ModelLabel} · {create.Effort}" : $"{engine.ModelLabel} · {engine.Effort}";
            var pick = new RadioButton { Content = $"{engine.Label} (Create)", Tag = engine.Name, GroupName = "create", IsEnabled = ready, Margin = new Thickness(0, 4, 0, 0), FontSize = 14 };
            picks.Add(pick);
            engines.Children.Add(pick);
            engines.Children.Add(ready ? Ui.Note($"Runs on {runsOn}, on your own {(engine.Name == "claude" ? "Claude" : "ChatGPT")} plan.") : Ui.Warn(SettingsView.Here(engine.Problem!).Replace("under Keys below", "under Keys in Settings")));
        }
        var first = picks.FirstOrDefault(pick => pick.IsEnabled && (string)pick.Tag == wanted) ?? picks.FirstOrDefault(pick => pick.IsEnabled);
        if (first is not null)
        {
            first.IsChecked = true;
        }

        var copy = overview.VaultSnapshot;
        var size = copy.Bytes >= 1_048_576 ? $"{copy.Bytes / 1_048_576.0:0.#} MB" : $"{Math.Max(1, copy.Bytes / 1024)} KB";
        var copied = copy.WithinLimits
            ? Ui.Note($"A session copies your Vault into the container: {copy.Files:N0} files, {size}. Create works on the copy; nothing reaches the Vault without your Allow.")
            : Ui.Warn($"Your Vault is too large to copy into the container ({copy.Files:N0} files, {size}). A session can't start until it is smaller.");

        Button? launch = null, refresh = null;
        launch = Ui.Button("Confirm and launch", async () =>
        {
            if (sessions.SelectedItem is not ComboBoxItem { Tag: string session } || picks.FirstOrDefault(pick => pick.IsChecked == true)?.Tag is not string engine)
            {
                return;
            }
            if (launching || live is not null)
            {
                return;
            }
            launching = true;
            launch!.IsEnabled = refresh!.IsEnabled = false;
            launch.Content = "Launching…";
            HolRun? run;
            string? refused;
            try
            {
                (run, refused) = await server.Read<HolRun>(() => server.Asks.StartHol(session, overview.Snapshot, engine));
            }
            finally
            {
                launching = false;
            }
            if (run is null)
            {
                if (!unloaded)
                {
                    await Launch(refused ?? "Aura is offline.");
                }
                return;
            }
            var label = overview.Developers.FirstOrDefault(one => one.Name == engine)?.Label ?? engine;
            live = new Live { Terminal = run.Terminal.Id, Engine = label, Session = session, Create = run.Neo };
            live.Say("Aura", string.Join("\n", run.Output));
            if (!unloaded)
            {
                await Show();
            }
        });
        launch.IsEnabled = !launching && overview.Sessions.Count > 0 && first is not null && copy.WithinLimits;
        if (launching)
        {
            launch.Content = "Launching…";
        }

        all.Children.Add(Ui.Section("Session", overview.Sessions.Count > 0 ? Ui.Row("Approved session", sessions) : null,
            overview.Sessions.Count > 0 ? purpose : Ui.Warn("No session is approved yet. The standard session waits in the Workshop's Skills Inbox for its audit and your approval. The Workshop isn't in the Windows app yet, so it can't be approved from here.")));
        all.Children.Add(Ui.Section("Create", engines, overview.Developers.All(engine => engine.Problem is not null) ? Ui.Note("Neither Developer can run yet. Settings has Check account and the keys.") : null));
        all.Children.Add(Ui.Section("What it may touch", copied,
            Ui.Note("The container has no network of its own and none of your keys. Its shell sees only the Vault.")));
        if (overview.Kept.Count > 0)
        {
            all.Children.Add(Ui.Warn(overview.Kept.Count == 1 ? "An ended session's changes still wait for your decision. Deciding them from Windows isn't built yet." : $"{overview.Kept.Count} ended sessions' changes still wait for your decision. Deciding them from Windows isn't built yet."));
        }
        if (trouble is not null)
        {
            all.Children.Add(Ui.Warn(trouble));
        }
        var buttons = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 12, 0, 0) };
        buttons.Children.Add(launch);
        refresh = Ui.Small("Refresh", async () =>
        {
            if (live is not null)
            {
                await Show();  // another window's launch has answered
            }
            else
            {
                await Launch();
            }
        });
        buttons.Children.Add(refresh);
        all.Children.Add(buttons);
    }

    // ── the session ─────────────────────────────────────────────────────────────────────────────

    private void Session(Live session)
    {
        said = new();
        saidScroll = new() { VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        shell = Ui.Shown();
        state = Ui.Text("", 12.5, dim: true);
        waiting = Ui.Text("", 12.5, dim: true);
        message = new() { AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, MaxLength = 8_000, MinHeight = 34, MaxHeight = 140, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Padding = new Thickness(8, 6, 8, 6) };
        command = new() { FontFamily = Ui.Mono, FontSize = 13, MaxLength = 12_000, Padding = new Thickness(6, 4, 6, 4) };
        drawn = -1;
        foreach (var height in new[] { GridLength.Auto, new GridLength(3, GridUnitType.Star), GridLength.Auto, GridLength.Auto, new GridLength(2, GridUnitType.Star), GridLength.Auto })
        {
            RowDefinitions.Add(new RowDefinition { Height = height });
        }
        // The head: who is Create, what it may do, and Stop.
        var head = new DockPanel { Margin = new Thickness(0, 0, 0, 8) };
        stop = Ui.Small(session.Running ? "Stop session" : "Close session", async () => await Stop());
        DockPanel.SetDock(stop, Dock.Right);
        head.Children.Add(stop);
        var title = new StackPanel();
        title.Children.Add(Ui.Text($"{session.Engine} (Create)", 17, bold: true));
        title.Children.Add(state);
        head.Children.Add(title);
        Children.Add(head);

        saidScroll.Content = said;
        var conversation = new Border { Child = saidScroll, BorderBrush = Ui.Line, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(8), Padding = new Thickness(10, 6, 10, 6) };
        SetRow(conversation, 1);
        Children.Add(conversation);

        // The message box. Enter sends; Shift+Enter starts a new line.
        var box = new DockPanel { Margin = new Thickness(0, 8, 0, 0) };
        send = Ui.Button("Send", async () => await Say());
        send.Margin = new Thickness(8, 0, 0, 0);
        send.VerticalAlignment = VerticalAlignment.Bottom;
        DockPanel.SetDock(send, Dock.Right);
        box.Children.Add(send);
        System.Windows.Automation.AutomationProperties.SetName(message, "Message Create");
        message.PreviewKeyDown += async (_, key) =>
        {
            if (key.Key == Key.Enter && Keyboard.Modifiers == ModifierKeys.None && !key.IsRepeat)
            {
                key.Handled = true;
                await Say();
            }
        };
        box.Children.Add(message);
        SetRow(box, 2);
        Children.Add(box);
        SetRow(waiting, 3);
        waiting.Margin = new Thickness(0, 4, 0, 8);
        Children.Add(waiting);

        // The container's shell: its output, and a line to type.
        var terminal = new DockPanel();
        var label = Ui.Text("Container shell: no network, no keys, only the Vault's copy", 12.5, dim: true);
        label.Margin = new Thickness(0, 0, 0, 4);
        DockPanel.SetDock(label, Dock.Top);
        terminal.Children.Add(label);
        shell.TextWrapping = TextWrapping.NoWrap;
        shell.HorizontalScrollBarVisibility = ScrollBarVisibility.Auto;
        terminal.Children.Add(shell);
        SetRow(terminal, 4);
        Children.Add(terminal);
        System.Windows.Automation.AutomationProperties.SetName(command, "Shell command");
        command.Margin = new Thickness(0, 6, 0, 0);
        command.PreviewKeyDown += async (_, key) =>
        {
            if (key.Key == Key.Enter && !key.IsRepeat)
            {
                key.Handled = true;
                await Type();
            }
        };
        SetRow(command, 5);
        Children.Add(command);
    }

    /// <summary>What the session's state decides. The lines and the shell are drawn again only when
    /// they changed, so reading back or selecting isn't undone by the clock; the head, the buttons
    /// and the line under the box are set every time.</summary>
    private void Draw()
    {
        if (live is not { } session || unloaded)
        {
            return;
        }
        if (drawn != session.Version)
        {
            drawn = session.Version;
            said.Children.Clear();
            foreach (var entry in session.Said)
            {
                var who = Ui.Text(entry.Who, 12, dim: true, bold: true);
                who.Margin = new Thickness(0, 8, 0, 2);
                said.Children.Add(who);
                said.Children.Add(new TextBox { Text = entry.Text, IsReadOnly = true, TextWrapping = TextWrapping.Wrap, BorderThickness = new Thickness(0), Background = System.Windows.Media.Brushes.Transparent, FontSize = 14, Padding = new Thickness(0) });
            }
            saidScroll.ScrollToEnd();
            shell.Text = string.Join("\n", session.Shell);
            shell.ScrollToEnd();
        }

        var create = session.Create;
        var parts = new List<string> { session.Running ? "Running" : "Stopped" };
        if (create is not null)
        {
            parts.Add(create.Lead.Model.Length > 0 ? create.Lead.Model : "account default model");
            parts.Add($"${create.Budget.UsedUsd:0.00} of ${create.Budget.LimitUsd:0.00} used");
            parts.Add($"belief {create.Belief.Replace('_', ' ')}");
            if (create.PlanOnly)
            {
                parts.Add("next turn read-only");
            }
            if (create.Held)
            {
                parts.Add("files held");
            }
        }
        state.Text = string.Join(" · ", parts);
        state.ToolTip = create is { Lead.Permissions.Count: > 0 } ? string.Join("\n", create.Lead.Permissions) : null;
        stop.Content = session.Running ? "Stop session" : "Close session";
        var busy = session.Asked is not null;
        message.IsEnabled = session.Running && !busy;
        send.IsEnabled = session.Running && !busy;
        command.IsEnabled = session.Running;
        waiting.Text = !session.Running ? "This session has ended."
            : busy ? $"Create is working… {Elapsed(DateTime.UtcNow - session.Asked!.Value)}. The reply comes whole when its turn ends."
            : session.Waiting > 0 ? (session.Waiting == 1 ? "1 file change waits for your decision." : $"{session.Waiting} file changes wait for your decision.") + " Deciding them from Windows isn't built yet; they are kept when the session ends."
            : "Enter sends. Shift+Enter starts a new line.";
    }

    private static string Elapsed(TimeSpan time) => time.TotalHours >= 1 ? $"{(int)time.TotalHours} h {time.Minutes} min" : time.TotalMinutes >= 1 ? $"{time.Minutes} min {time.Seconds} s" : $"{time.Seconds} s";

    /// <summary>The shell's lines since the last read, and whatever else changed since this window
    /// last drew (a reply that came while it was closed). One read at a time.</summary>
    private async Task Read()
    {
        if (live is not { } session)
        {
            poll.Stop();
            return;
        }
        Draw();
        if (!session.Running)
        {
            poll.Stop();
            return;
        }
        if (reading)
        {
            return;
        }
        reading = true;
        try
        {
            var (answer, _) = await server.Send(() => server.Asks.HolTerminal(session.Terminal, session.Next));
            if (answer is null || (!answer.Succeeded && answer.Status != 404))
            {
                return;  // no answer, or the server's own trouble: the next read asks again
            }
            if (answer.Status == 404)
            {
                // The server no longer has this terminal (it was restarted): there is nothing left to stop.
                (session.Running, session.Asked) = (false, null);
                session.Say("Aura", "This session is no longer running on the server.");
                return;
            }
            var terminal = Wire.Read<HolTerminal>(answer.Body);
            var ended = session.Running && !terminal.Running;
            Take(session, terminal);
            if (ended)
            {
                // The container stopped without a Stop from here: the server ends one after thirty minutes
                // with no shell command. Create's own session is ended too, so the chat is Aura's again.
                session.Say("Aura", "The container stopped by itself. The server ends one after 30 minutes without a shell command, whatever Create is doing.");
                await server.Send(() => server.Asks.StopHol(session.Terminal));
            }
        }
        catch (System.Text.Json.JsonException)
        {
            // An answer that isn't a terminal is passed over; the next read asks again.
        }
        finally
        {
            reading = false;
            Draw();
        }
    }

    /// <summary>Add a read's lines to the shell's. A read from the start replaces them.</summary>
    private static void Take(Live session, HolTerminal terminal, bool whole = false)
    {
        if (whole)
        {
            session.Shell.Clear();
        }
        session.Shell.AddRange(terminal.Output);
        if (whole || terminal.Output.Count > 0)
        {
            session.Version++;
        }
        if (session.Shell.Count > 2_000)
        {
            session.Shell.RemoveRange(0, session.Shell.Count - 2_000);
        }
        (session.Next, session.Running) = (terminal.Next, terminal.Running);
    }

    private async Task Say()
    {
        var text = message.Text.Trim();
        if (live is not { Running: true, Asked: null } session || text.Length == 0)
        {
            return;
        }
        message.Clear();
        session.Say("You", text);
        session.Asked = DateTime.UtcNow;
        Draw();
        var (reply, trouble) = await server.Read<HolSaid>(() => server.Asks.HolMessage(session.Terminal, text));
        session.Asked = null;
        if (reply is null)
        {
            session.Say("Aura", trouble ?? "Aura is offline.");
        }
        else
        {
            session.Say(session.Engine, string.Join("\n", reply.Output));
            (session.Create, session.Waiting) = (reply.Neo ?? session.Create, reply.Changes.Count);
        }
        Draw();
        if (!unloaded)
        {
            message.Focus();
        }
    }

    private async Task Type()
    {
        var line = command.Text;
        if (live is not { Running: true } session || line.Trim().Length == 0)
        {
            return;
        }
        command.Clear();
        // The answer is the terminal from its start, so it replaces what was read; a read in flight would add its lines twice.
        while (reading)
        {
            await Task.Delay(50);
        }
        reading = true;
        try
        {
            var (terminal, trouble) = await server.Read<HolTerminal>(() => server.Asks.HolCommand(session.Terminal, line));
            if (terminal is null)
            {
                session.Shell.Add($"[{trouble ?? "Aura is offline."}]");
                session.Version++;
            }
            else
            {
                Take(session, terminal, whole: true);
            }
        }
        finally
        {
            reading = false;
        }
        Draw();
    }

    private async Task Stop()
    {
        if (live is not { } session)
        {
            return;
        }
        if (session.Running)
        {
            var asked = session.Asked is not null ? "Create is in the middle of a turn. Stop the session anyway?" : "Stop this session? Its container is removed. File changes that wait are kept for your decision.";
            if (MessageBox.Show(Window.GetWindow(this), asked, "Aura", MessageBoxButton.OKCancel, MessageBoxImage.Question, MessageBoxResult.Cancel) != MessageBoxResult.OK)
            {
                return;
            }
            stop.IsEnabled = false;
            while (reading)
            {
                await Task.Delay(50);
            }
            reading = true;
            try
            {
                var (answer, trouble) = await server.Send(() => server.Asks.StopHol(session.Terminal));
                if (answer is { Succeeded: true })
                {
                    Take(session, Wire.Read<HolTerminal>(answer.Body), whole: true);
                    (session.Running, session.Asked) = (false, null);
                }
                else if (answer is { Status: 404 })
                {
                    (session.Running, session.Asked) = (false, null);  // the server has no such terminal: it is already gone
                }
                else
                {
                    // Not stopped, as far as anyone knows: the button stays Stop, to be pressed again.
                    session.Say("Aura", $"The session was not stopped: {(answer is null ? trouble ?? "Aura is offline." : Refusal.Read(answer.Status, answer.Body).Sentence)}");
                }
            }
            catch (System.Text.Json.JsonException)
            {
                session.Say("Aura", "The session was not stopped: the server's answer couldn't be read.");
            }
            finally
            {
                reading = false;
                stop.IsEnabled = true;
            }
            Draw();
            return;
        }
        // Close: back to the launch card.
        live = null;
        await Show();
    }
}
