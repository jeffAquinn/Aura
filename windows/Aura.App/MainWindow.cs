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
    private ChatView? chat;
    private Health? last;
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
        if (Ui.Avatar is { } portrait)
        {
            Icon = portrait;  // the title bar and the taskbar; Aura's other windows take it from this one
        }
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
        Activated += (_, _) => _ = chat?.Refresh();  // another window may have changed the chat model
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
        // The Mac's order and words. Its other items (Setup help, Workshop, HOL Terminal, Workstation,
        // Onion of Understanding, Moments, Read Aloud, Observer, Audit Log) join as each is built: an
        // item that would open nothing isn't shown.
        void Models() => Open("Models", () => new ModelsView(server, keys), 900, 640);
        void Connections() => Open("Connections", () => new ConnectionsView(server), 900, 700);
        void Permissions() => Open("Permissions", () => new PermissionsView(server), 720, 760);
        void OwnerCheck() => Open("Owner check", () => new OwnerCheckView(new HelloKey()), 760, 680, again: false);
        void Hol(string? engine = null) => Open("HOL Terminal", () => new HolView(server, engine), 820, 780, again: false);
        void Settings() => Open("Settings", () => new SettingsView(server, keys, new(Models, Connections, Permissions, OwnerCheck)), 470, 760, again: false);
        header = new HeaderView(conversation, chats, () => Explore("Chats"),
        [
            new("Settings", Settings),
            new("Models", Models),
            null,
            new("Connections", Connections),
            new("Permissions", Permissions),
            null,
            new("HOL Terminal", () => Hol()),
            new("Vault in Explorer", () => Explore()),
            new("Changes", () => Open("Changes", () => new ChangesView(server), 1040, 680)),
            null,
            new("Restart Aura Server", Restart),
        ], async () =>
        {
            var (freed, trouble) = await server.Read<UnloadedModels>(server.Asks.UnloadModels);
            _ = Watch();
            return freed is null ? trouble ?? "Aura is offline." : freed.Unloaded.Count == 0 ? "No model was in memory." : $"Unloaded {string.Join(", ", freed.Unloaded)}.";
        });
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

        chat = new ChatView(conversation, server, () =>
        {
            _ = chats.Load();
            _ = Watch();  // the header's "Working" ends with the turn, not at the next look
        }, Models, Hol);
        all.Children.Add(chat);
        root.Children.Clear();
        root.Children.Add(all);
    }

    /// <summary>One of Aura's other views, in a window of its own: brought forward where it is already
    /// open. A view of what the server holds is made again then, so it shows what is there now;
    /// `again` is false for a view that holds what the person typed.</summary>
    private void Open(string name, Func<FrameworkElement> make, double width, double height, bool again = true)
    {
        if (panels.TryGetValue(name, out var open))
        {
            if (again)
            {
                open.Content = make();
            }
            if (open.WindowState == WindowState.Minimized)
            {
                open.WindowState = WindowState.Normal;
            }
            open.Activate();
            return;
        }
        var window = new Window { Title = $"Aura {name}", Owner = this, Icon = Icon, Width = width, Height = Math.Min(height, SystemParameters.WorkArea.Height - 40), MinWidth = 420, MinHeight = 360, WindowStartupLocation = WindowStartupLocation.CenterScreen, Content = make() };
        window.Closed += (_, _) =>
        {
            panels.Remove(name);
            _ = chat?.Refresh();
        };
        // What another window changed (a site, a permission, the models) shows when Settings comes forward again.
        window.Activated += (_, _) => _ = (window.Content as SettingsView)?.Load();
        panels[name] = window;
        window.Show();
    }

    /// <summary>Show the Vault, or a folder in it where there is one, in Explorer. The Vault is on the
    /// distro's own disk, which Windows reaches as \\wsl.localhost\<distro>. What is saved there from
    /// Windows is saved outside Aura: she sees it as any outside edit.</summary>
    private void Explore(string folder = "")
    {
        void Say(string what) => MessageBox.Show(this, what, "Aura", MessageBoxButton.OK, MessageBoxImage.Information);
        if (last?.Vault is not { Length: > 1 } vault || vault[0] != '/' || vault.IndexOfAny(['"', '\\', '\r', '\n']) >= 0)
        {
            Say("The server hasn't said where the Vault is yet. Try again in a moment.");
            return;
        }
        var distro = Environment.GetEnvironmentVariable("AURA_WSL_DISTRO") is { Length: > 0 } named ? named : DefaultDistro();
        if (distro is null || distro.Any(letter => !(char.IsAsciiLetterOrDigit(letter) || letter is '.' or '_' or '-')))
        {
            Say($"Windows didn't say which WSL distro is the default one. The Vault is at {vault} inside it.");
            return;
        }
        var path = $@"\\wsl.localhost\{distro}{vault.Replace('/', '\\')}";
        var inside = folder.Length > 0 ? System.IO.Path.Combine(path, folder) : path;
        try
        {
            if (!System.IO.Directory.Exists(path))
            {
                Say($"Windows can't open {path}. Inside the distro the Vault is at {vault}.");
                return;
            }
            using var started = System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("explorer.exe") { ArgumentList = { System.IO.Directory.Exists(inside) ? inside : path }, UseShellExecute = false });
        }
        catch (Exception fault) when (fault is System.ComponentModel.Win32Exception or System.IO.IOException or UnauthorizedAccessException or InvalidOperationException)
        {
            Say($"Explorer couldn't be opened at {path}: {fault.Message}");
        }
    }

    /// <summary>WSL's default distro, by the name Windows keeps for it, or nothing.</summary>
    private static string? DefaultDistro()
    {
        try
        {
            using var lxss = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Lxss");
            if (lxss?.GetValue("DefaultDistribution") is not string id)
            {
                return null;
            }
            using var chosen = lxss.OpenSubKey(id);
            return chosen?.GetValue("DistributionName") as string;
        }
        catch (Exception fault) when (fault is System.Security.SecurityException or UnauthorizedAccessException or System.IO.IOException)
        {
            return null;
        }
    }

    /// <summary>The ⋯ menu's last item, as on the Mac: asked first, and never over a request that waits.</summary>
    private async void Restart()
    {
        // The store says nothing waits while it is unsure, and a card raised from somewhere else is
        // known first to the server: each of them is a request that waits.
        if (conversation is null || conversation.Waiting is not null || conversation.Unsure || last?.AwaitingApproval == true)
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
        // Held here: a restart lets go of the fields while an answer is on its way.
        if (asking || server is not { } asked || conversation is not { } talk)
        {
            return;
        }
        asking = true;
        try
        {
            var (health, trouble) = await asked.Read<Health>(() => asked.Asks.Get("/v1/health"));
            if (!ReferenceEquals(server, asked))
            {
                return;  // that server is gone: its answer is about nothing shown now
            }
            last = health;
            header?.Show(health, health is null ? trouble ?? "The server isn't answering." : null);
            if (health is null)
            {
                return;
            }
            if (health.AwaitingApproval && !talk.Running && !talk.Unsure && talk.Waiting is null)
            {
                await talk.AskWhatWaits();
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
        (header, chat, last) = (null, null, null);
        link?.Dispose();
        host?.Dispose();
        (link, host, conversation, server) = (null, null, null, null);
    }
}
