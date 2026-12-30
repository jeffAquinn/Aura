using System.Windows;
using System.Windows.Controls;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>Aura's connections (Google, Slack and the rest), custom servers, and the messages that
/// came in from them: what the server holds about each, with Check and Disconnect. Setting one up
/// needs its app's details and tokens, and on Windows a secret never travels a route (the
/// contract's held list), so a connection can't be set up from here yet; the card says so.</summary>
internal sealed class ConnectionsView : ScrollViewer
{
    private readonly Server server;
    private readonly StackPanel all = new() { Margin = new Thickness(20, 16, 20, 16) };
    private readonly Dictionary<string, string> said = [];
    private bool busy;

    public ConnectionsView(Server server)
    {
        this.server = server;
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
        Content = all;
        all.Children.Add(Ui.Note("Loading…"));
        Loaded += async (_, _) => await Load();
    }

    /// <summary>A connection's state in the Mac app's words.</summary>
    public static string Said(Connection connection) => connection.State switch
    {
        "connected" => connection.Account is { Length: > 0 } account ? $"Connected as {account}" : "Connected",
        "signing_in" => "Waiting for you in your browser…",
        "ready" => "Ready to sign in",
        "not_set_up" => "Not set up",
        var other => other.Replace('_', ' '),
    };

    private async Task Load()
    {
        var connections = await server.Read<IReadOnlyList<Connection>>(() => server.Asks.Get("/v1/connections"));
        var servers = await server.Read<CustomServers>(() => server.Asks.Get("/v1/mcp"));
        var messages = await server.Read<RemoteMessages>(() => server.Asks.Get("/v1/messages"));
        all.Children.Clear();
        var head = Ui.Text("Connections", 20, bold: true);
        all.Children.Add(head);
        var about = Ui.Note("The accounts Aura may read from and write drafts to. Aura never sends anything from them without a card.");
        about.Margin = new Thickness(0, 4, 0, 14);
        all.Children.Add(about);
        if (connections.Value is null)
        {
            all.Children.Add(Ui.Warn(connections.Trouble ?? "Aura is offline."));
        }
        foreach (var connection in connections.Value ?? [])
        {
            all.Children.Add(Card(connection));
        }
        all.Children.Add(Servers(servers.Value, servers.Trouble));
        all.Children.Add(Messages(messages.Value, messages.Trouble));
    }

    private StackPanel Card(Connection connection)
    {
        var connected = connection.State == "connected";
        var buttons = new StackPanel { Orientation = Orientation.Horizontal };
        if (connected)
        {
            buttons.Children.Add(Ui.Small("Check", async () => await Ask(connection, () => server.Asks.CheckConnection(connection.Id), null)));
            buttons.Children.Add(Ui.Small("Disconnect", async () =>
            {
                if (MessageBox.Show(Window.GetWindow(this), $"Sign Aura out of {connection.Label}?", "Aura", MessageBoxButton.OKCancel, MessageBoxImage.Question, MessageBoxResult.Cancel) == MessageBoxResult.OK)
                {
                    await Ask(connection, () => server.Asks.Disconnect(connection.Id), "Disconnected.");
                }
            }));
        }
        var body = new List<UIElement?> { Ui.Row(Said(connection), buttons) };
        if (connection.Problem is { Length: > 0 } problem)
        {
            body.Add(Ui.Warn(problem));
        }
        if (said.GetValueOrDefault(connection.Id) is { } told)
        {
            body.Add(Ui.Note(told));
        }
        foreach (var service in connection.Services)
        {
            body.Add(Ui.Row(service.Label, Ui.Text(service.Granted ? "Granted" : "Not granted", 12.5, dim: true), service.Purpose));
        }
        if (connection.Credentials.Count > 0)
        {
            body.Add(Ui.Rule());
            foreach (var credential in connection.Credentials)
            {
                body.Add(Ui.Row(credential.Label, Ui.Text(credential.Set ? "Set" : "Not set", 12.5, dim: true)));  // whether it is set, never the credential
            }
        }
        if (connection.Live is { } live)
        {
            body.Add(Ui.Rule());
            body.Add(Ui.Row("Live messages", Ui.Text(live.State.Replace('_', ' '), 12.5, dim: true), live.Detail));
        }
        if (!connected)
        {
            body.Add(Ui.Note("Setting this up from Windows isn't built yet: its app details and tokens are secrets, and the Windows app has no way to hand those to the server."));
        }
        return Ui.Section(connection.Label, [.. body]);
    }

    /// <summary>One request about a connection. What the server answers is what is then shown.</summary>
    /// <param name="done">What to say once it is done, or nothing: the answer is then read as the
    /// connection after a check, which answers 200 whether or not the sign-in still works.</param>
    private async Task Ask(Connection connection, Func<Request> build, string? done)
    {
        if (busy)
        {
            return;
        }
        busy = true;
        try
        {
            var (answer, trouble) = await server.Send(build);
            said[connection.Id] = answer is null ? trouble ?? "" : !answer.Succeeded ? Refusal.Read(answer.Status, answer.Body).Sentence : done ?? Checked(answer.Body);
            await Load();
        }
        finally
        {
            busy = false;
        }
    }

    /// <summary>What a check found, from the connection it answered with.</summary>
    private static string Checked(string body)
    {
        try
        {
            var now = Wire.Read<Connection>(body);
            if (now.Problem is { Length: > 0 } problem)
            {
                return $"Checked: {problem}";
            }
            var failed = now.Checks.Count(check => check.ValueKind == System.Text.Json.JsonValueKind.Object && check.TryGetProperty("ok", out var ok) && ok.ValueKind == System.Text.Json.JsonValueKind.False);
            return now.State != "connected" ? $"Checked: {Said(now)}." : failed > 0 ? $"Checked: {failed} of its services didn't answer as they should." : "Checked: the sign-in works.";
        }
        catch (System.Text.Json.JsonException)
        {
            return "Checked, but the server's answer couldn't be read.";
        }
    }

    private static StackPanel Servers(CustomServers? servers, string? trouble)
    {
        var body = new List<UIElement?>();
        if (servers is null)
        {
            body.Add(Ui.Warn(trouble ?? "Aura is offline."));
        }
        else
        {
            foreach (var one in servers.Servers)
            {
                body.Add(Ui.Row(one.Name, Ui.Text(one.State.Replace('_', ' '), 12.5, dim: true), $"{one.Url}\n{one.Why}\n{one.Tools.Count} tool(s)"));
            }
            foreach (var review in servers.Reviews)
            {
                body.Add(Ui.Row($"In review: {review.Skill}", Ui.Text(review.Stage, 12.5, dim: true), review.Message));
            }
            if (servers.Servers.Count + servers.Reviews.Count == 0)
            {
                body.Add(Ui.Text("No custom servers.", 13, dim: true));
            }
            body.Add(Ui.Note("Adding one from Windows isn't built yet."));
        }
        return Ui.Section("Custom servers", [.. body]);
    }

    private static StackPanel Messages(RemoteMessages? messages, string? trouble)
    {
        var body = new List<UIElement?>();
        if (messages is null)
        {
            body.Add(Ui.Warn(trouble ?? "Aura is offline."));
        }
        else if (messages.Messages.Count == 0)
        {
            body.Add(Ui.Text("No messages have come in from the connections.", 13, dim: true));
        }
        else
        {
            foreach (var message in messages.Messages.TakeLast(20).Reverse())
            {
                var when = DateTimeOffset.FromUnixTimeMilliseconds((long)(message.At * 1000)).ToLocalTime().ToString("yyyy-MM-dd HH:mm", System.Globalization.CultureInfo.InvariantCulture);
                body.Add(Ui.Note($"{when}  {message.Source} · {message.Place} · {message.Author} ({message.Kind})"));
                var text = Ui.Text(message.Text, 13);
                text.Margin = new Thickness(0, 0, 0, 8);
                body.Add(text);
            }
        }
        return Ui.Section("Messages from the connections", [.. body]);
    }
}
