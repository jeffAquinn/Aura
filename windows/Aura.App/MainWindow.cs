using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;
using Aura.Client;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The app's one window. It starts the server inside WSL, as the PC's proofs did, holds
/// the server's pipe for as long as the window is open, and shows the panel the Mac app shows: the
/// header, the conversation and the chat box, over the client's stores. The other views open from
/// the header's ⋯ menu, each in a window of its own.
///
/// Today the server is started with scratch folders in the distro (docs/windows-pc-setup.md).</summary>
internal sealed class MainWindow : Window
{
    private readonly Grid root = new();
    private readonly DispatcherTimer watch = new() { Interval = TimeSpan.FromSeconds(5) };
    private readonly Dictionary<string, Window> panels = [];
    private HeaderView? header;
    private ServerHost? host;
    private ServerLink? link;
    private ConversationStore? conversation;
    private Server? server;
    private bool asking;
    private bool leaving;
    private bool denying;

    public MainWindow()
    {
        Title = "Aura";
        // The Mac panel's size and its smallest, and its place: against the edge of the screen where
        // the system's own icons are (there the menu bar, here the taskbar's corner).
        Width = 420;
        Height = 620;
        MinWidth = 360;
        MinHeight = 440;
        var screen = SystemParameters.WorkArea;
        WindowStartupLocation = WindowStartupLocation.Manual;
        Left = screen.Right - Width - 12;
        Top = screen.Bottom - Height - 12;
        Content = root;
        Loaded += async (_, _) => await Start();
        Closing += Leaving;
        Closed += (_, _) => LetGo();
        watch.Tick += async (_, _) => await Watch();
    }

    /// <summary>The distro and the script, from the environment where the person set them:
    /// AURA_WSL_DISTRO (otherwise WSL's default distro) and AURA_SERVER_SCRIPT.</summary>
    private static ServerCommand Command() => ServerCommand.InWsl(Environment.GetEnvironmentVariable("AURA_WSL_DISTRO") is { Length: > 0 } distro ? distro : null, Script());

    private static string Script() => Environment.GetEnvironmentVariable("AURA_SERVER_SCRIPT") is { Length: > 0 } script ? script : ServerCommand.KeysScript;

    /// <summary>What this run keeps and where, for the line under the model's state.</summary>
    private static string Notice() => Script() switch
    {
        ServerCommand.KeysScript => "Scratch folders in WSL, not a real Vault. Keys are kept in Windows Credential Manager: see Keys.",
        ServerCommand.ScratchScript => "Scratch run: scratch folders in WSL, and keys kept in memory only. Don't give it a key you use elsewhere.",
        var other => $"Started with {other} (AURA_SERVER_SCRIPT): where it keeps its folders and keys is that script's to say.",
    };

    /// <summary>Aura's keys, in Windows Credential Manager. The server asks the app for one on the
    /// pipe; the Keys tab sets and removes them. A server started with keys in its own memory
    /// (the scratch script) never asks.</summary>
    private readonly ISecretStore keys = new ChunkedSecrets(new CredentialManager());

    private async Task Start()
    {
        Waiting("Starting Aura's server in WSL…", "The first start on a machine also fetches the server's packages, which can take a few minutes.");
        try
        {
            var command = Command();
            var started = await ServerHost.Start(command, keys: keys);
            if (leaving)
            {
                started.Dispose();
                return;
            }
            host = started;
        }
        catch (ServerStartException fault)
        {
            Stopped(fault.Message, fault.Said);
            return;
        }
        catch (ArgumentException fault)
        {
            Stopped(fault.Message, "");
            return;
        }
        var mine = host;
        void Gone()
        {
            // Only while it is still this window's server: after a restart the one that stopped is the old one.
            if (!leaving && host is { } stopped && ReferenceEquals(stopped, mine))
            {
                var said = stopped.Said;
                LetGo();
                Stopped("Aura's server stopped.", said);
            }
        }

        host.Stopped += () => Dispatcher.BeginInvoke(Gone);
        if (host.HasStopped)
        {
            Gone();  // it went between saying it was ready and this line: nobody was listening yet
            return;
        }
        link = new ServerLink(host.Port);
        conversation = new ConversationStore(link, host.Asks);
        server = new Server(link, host.Asks);
        var chats = new ChatsStore(link, host.Asks, conversation);
        Shell(conversation, chats, server);
        watch.Start();
        await Watch();
    }

    /// <summary>The panel, as the Mac app lays it out: the header, the conversation, and the chat box.
    /// Aura's other views are windows of their own, opened from the header's ⋯ menu.</summary>
    private void Shell(ConversationStore conversation, ChatsStore chats, Server server)
    {
        var all = new DockPanel();
        // Items here have no "…" at the end, including ones added later (the user, 2026-12-21).
        header = new HeaderView(conversation, chats,
        [
            new("Models", () => Open("Models", () => new ModelsView(server), 760, 520)),
            new("Keys", () => Open("Keys", () => new KeysView(keys), 720, 520)),
            null,
            new("Changes", () => Open("Changes", () => new ChangesView(server), 1040, 680)),
            new("Sites", () => Open("Sites", () => new SitesView(server), 640, 520)),
            new("Owner check", () => Open("Owner check", () => new OwnerCheckView(new HelloKey()), 760, 620)),
            new("Status and settings", () => Open("Status and settings", () => new MoreView(server), 820, 620)),
            null,
            new("Restart Aura Server", Restart),
        ]);
        DockPanel.SetDock(header, Dock.Top);
        all.Children.Add(header);

        // What this run keeps and where. The Mac has no such line: it is here while the PC runs on scratch folders.
        var notice = Ui.Text(Notice(), 11.5, dim: true);
        notice.TextWrapping = TextWrapping.NoWrap;
        notice.TextTrimming = TextTrimming.CharacterEllipsis;
        notice.ToolTip = Notice();
        notice.Margin = new Thickness(16, 4, 16, 0);
        DockPanel.SetDock(notice, Dock.Top);
        all.Children.Add(notice);

        all.Children.Add(new ChatView(conversation, server, () => _ = chats.Load(), () => Open("Models", () => new ModelsView(server), 760, 520)));
        root.Children.Clear();
        root.Children.Add(all);
    }

    /// <summary>One of Aura's other views, in a window of its own: brought forward where it is already open.</summary>
    private void Open(string name, Func<FrameworkElement> make, double width, double height)
    {
        if (panels.TryGetValue(name, out var open))
        {
            if (open.WindowState == WindowState.Minimized)
            {
                open.WindowState = WindowState.Normal;
            }
            open.Activate();
            return;
        }
        var window = new Window { Title = $"Aura · {name}", Owner = this, Width = width, Height = height, MinWidth = 420, MinHeight = 320, WindowStartupLocation = WindowStartupLocation.CenterScreen, Content = make() };
        window.Closed += (_, _) => panels.Remove(name);
        panels[name] = window;
        window.Show();
    }

    /// <summary>The ⋯ menu's last item, as on the Mac: asked first, and never over a request that waits.</summary>
    private async void Restart()
    {
        if (conversation?.Waiting is not null)
        {
            MessageBox.Show(this, "A request waits for your answer. Answer it first, then restart the server.", "Aura", MessageBoxButton.OK, MessageBoxImage.Information);
            return;
        }
        var asked = MessageBox.Show(this, "Restart Aura Server?\n\nThis temporarily disconnects Aura and interrupts active sessions.", "Aura",
            MessageBoxButton.OKCancel, MessageBoxImage.Warning, MessageBoxResult.Cancel);
        if (asked != MessageBoxResult.OK)
        {
            return;
        }
        LetGo();
        await Start();
    }

    /// <summary>What the server says of itself, every few seconds. Where it says a request waits and
    /// this window shows none, the conversation's store asks what waits: a card raised from somewhere
    /// else (a connection) is the server's to hand over, and only so is it answerable here.</summary>
    private async Task Watch()
    {
        if (asking || server is null || conversation is null)
        {
            return;
        }
        asking = true;
        try
        {
            var (health, trouble) = await server.Read<Health>(() => server.Asks.Get("/v1/health"));
            header?.Show(health, health is null ? trouble ?? "The server isn't answering." : null);
            if (health is null)
            {
                return;
            }
            if (health.AwaitingApproval && !conversation.Running && !conversation.Unsure && conversation.Waiting is null)
            {
                await conversation.AskWhatWaits();
            }
        }
        finally
        {
            asking = false;
        }
    }

    private void Waiting(string what, string more)
    {
        var panel = new StackPanel { VerticalAlignment = VerticalAlignment.Center, HorizontalAlignment = HorizontalAlignment.Center, MaxWidth = 560, Margin = new Thickness(24) };
        var portrait = Ui.Portrait(80, aura: true);
        portrait.HorizontalAlignment = HorizontalAlignment.Center;
        portrait.Margin = new Thickness(0, 0, 0, 18);
        panel.Children.Add(portrait);
        panel.Children.Add(Ui.Text(what, 18, bold: true));
        var note = Ui.Text(more, 13, dim: true);
        note.Margin = new Thickness(0, 8, 0, 16);
        panel.Children.Add(note);
        panel.Children.Add(new ProgressBar { IsIndeterminate = true, Height = 4 });
        root.Children.Clear();
        root.Children.Add(panel);
    }

    private void Stopped(string what, string said)
    {
        var panel = new StackPanel { VerticalAlignment = VerticalAlignment.Center, HorizontalAlignment = HorizontalAlignment.Center, MaxWidth = 760, Margin = new Thickness(24) };
        panel.Children.Add(Ui.Text(what, 18, bold: true));
        var command = "";
        try
        {
            var asked = Command();
            command = $"{asked.Program} {asked.Arguments}";
        }
        catch (ArgumentException)
        {
        }
        var note = Ui.Text(command.Length > 0
            ? $"The app starts it with:  {command}\nSet AURA_WSL_DISTRO to name another distro, or AURA_SERVER_SCRIPT another script, and start the app again."
            : "AURA_WSL_DISTRO or AURA_SERVER_SCRIPT holds something that is no name. Clear it and start the app again.", 13, dim: true);
        note.Margin = new Thickness(0, 8, 0, 12);
        panel.Children.Add(note);
        if (said.Trim().Length > 0)
        {
            var last = Ui.Shown(said);
            last.MaxHeight = 260;
            last.Margin = new Thickness(0, 0, 0, 12);
            panel.Children.Add(Ui.Text("The last thing the server said:", 13, dim: true));
            panel.Children.Add(last);
        }
        var again = Ui.Button("Start it again", async () => await Start());
        again.HorizontalAlignment = HorizontalAlignment.Left;
        panel.Children.Add(again);
        root.Children.Clear();
        root.Children.Add(panel);
    }

    /// <summary>The window is closing. A card that waits is denied first: nothing is ever allowed, or
    /// left to be allowed later, by a window closing (the client design's rule 5). The answer is given
    /// a few seconds to leave; the server stops with the app either way.</summary>
    private async void Leaving(object? sender, System.ComponentModel.CancelEventArgs closing)
    {
        if (denying || conversation?.Waiting is not { } card)
        {
            leaving = true;
            return;
        }
        closing.Cancel = true;
        denying = true;
        Title = "Aura · denying the request that waits…";
        IsEnabled = false;
        try
        {
            // The turn goes on after a deny and may end on another card: that one is denied too.
            for (var round = 0; round < 4 && conversation?.Waiting is { } waits; round++)
            {
                await Task.WhenAny(conversation.Close(waits), Task.Delay(TimeSpan.FromSeconds(4)));
                await Task.Delay(TimeSpan.FromMilliseconds(400));
            }
        }
        catch (Exception fault) when (fault is not OutOfMemoryException)
        {
        }
        Close();
    }

    /// <summary>Everything this window holds is given up: the link's open requests end, and the
    /// server's pipe is closed, which stops it.</summary>
    private void LetGo()
    {
        watch.Stop();
        foreach (var panel in panels.Values.ToList())
        {
            panel.Close();  // each shows a server that is going
        }
        header = null;
        link?.Dispose();
        host?.Dispose();
        (link, host, conversation, server) = (null, null, null, null);
    }
}
