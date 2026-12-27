using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;
using Aura.Client;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The app's one window. It starts the server inside WSL, as the PC's proofs did, holds
/// the server's pipe for as long as the window is open, and shows the conversation, the saved
/// chats and the other views over the client's stores.
///
/// Today the server is started for a scratch run: scratch folders in the distro and keys kept in
/// memory (docs/windows-pc-setup.md). Keeping real keys, and placing a hold, are not built.</summary>
internal sealed class MainWindow : Window
{
    private readonly Grid root = new();
    private readonly DispatcherTimer watch = new() { Interval = TimeSpan.FromSeconds(5) };
    private readonly TextBlock state = Ui.Text("", 12.5, dim: true);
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
        Width = 1180;
        Height = 780;
        MinWidth = 760;
        MinHeight = 520;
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
        void Gone()
        {
            if (!leaving && host is { } stopped)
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

    private void Shell(ConversationStore conversation, ChatsStore chats, Server server)
    {
        var all = new DockPanel();
        var top = new StackPanel { Margin = new Thickness(16, 8, 16, 8) };
        state.TextWrapping = TextWrapping.NoWrap;
        state.TextTrimming = TextTrimming.CharacterEllipsis;
        var notice = Ui.Text(Notice(), 12.5, dim: true);
        notice.TextWrapping = TextWrapping.NoWrap;
        notice.TextTrimming = TextTrimming.CharacterEllipsis;
        (state.Parent as Panel)?.Children.Remove(state);  // a second start: it is still in the first shell
        top.Children.Add(state);
        top.Children.Add(notice);
        DockPanel.SetDock(top, Dock.Top);
        all.Children.Add(top);

        var side = new Border { Width = 290, BorderBrush = Ui.Line, BorderThickness = new Thickness(0, 1, 1, 0), Child = new ChatsPane(chats) };
        DockPanel.SetDock(side, Dock.Left);
        all.Children.Add(side);

        var tabs = new TabControl { BorderThickness = new Thickness(0, 1, 0, 0), BorderBrush = Ui.Line };
        tabs.Items.Add(new TabItem { Header = "Chat", Content = new ChatView(conversation, server, () => _ = chats.Load()) });
        tabs.Items.Add(new TabItem { Header = "Changes", Content = new ChangesView(server) });
        tabs.Items.Add(new TabItem { Header = "Sites", Content = new SitesView(server) });
        tabs.Items.Add(new TabItem { Header = "Models", Content = new ModelsView(server) });
        tabs.Items.Add(new TabItem { Header = "Keys", Content = new KeysView(keys) });
        tabs.Items.Add(new TabItem { Header = "Owner check", Content = new OwnerCheckView(new HelloKey()) });
        tabs.Items.Add(new TabItem { Header = "More", Content = new MoreView(server) });
        all.Children.Add(tabs);

        root.Children.Clear();
        root.Children.Add(all);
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
            if (health is null)
            {
                state.Text = trouble ?? "The server isn't answering.";
                return;
            }
            var runtime = health.RuntimeHealth is { } how && how.State != "ok" && how.Detail.Length > 0 ? $" · {how.Detail}" : "";
            state.Text = $"{health.Model}{(health.ModelLoaded == false ? " (not loaded)" : "")} · {(health.AwaitingApproval ? "waiting for your answer" : health.Busy ? "working" : "ready")}{runtime}";
            state.ToolTip = $"{state.Text}\nVault: {health.Vault}\nSearch: {health.SearchMode}";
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
        var panel = new StackPanel { VerticalAlignment = VerticalAlignment.Center, HorizontalAlignment = HorizontalAlignment.Center, MaxWidth = 560 };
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
        link?.Dispose();
        host?.Dispose();
        (link, host, conversation, server) = (null, null, null, null);
    }
}
