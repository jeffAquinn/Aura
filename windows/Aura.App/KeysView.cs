using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The keys the person gives Aura, as the rows of the Mac's Keys section. They are kept
/// in Windows Credential Manager by the app (the design's section 5). A key is pasted here and goes
/// straight into the store: it never travels a route, and it is never shown again, here or
/// anywhere. The server asks the app for one when it needs it, over the pipe the app started it with.</summary>
internal sealed class KeysView : StackPanel
{
    private static readonly Dictionary<string, (string Purpose, string? Get, string Paste)> About = new()
    {
        ["claude_oauth_token"] = ("Claude Code works on your Claude plan, in its isolated container only. To get the token, run \"claude setup-token\" in a terminal, sign in, and paste the token it prints.", null, "Paste the token (sk-ant-oat01-…)"),
        ["anthropic_api_key"] = ("Lets Aura use Claude cloud models. This is separate from the Claude Code plan token and may incur Anthropic API charges.", "https://platform.claude.com/settings/keys", "Paste the key"),
        ["tavily_api_key"] = ("Web search (otherwise DuckDuckGo). Read when Aura starts.", "https://app.tavily.com/home", "Paste the key"),
    };

    private readonly ISecretStore keys;
    private readonly IReadOnlyList<string>? only;
    private readonly Action? changed;
    private string? entering;
    private string? trouble;

    /// <param name="only">The names to show, or all the keys the app may set.</param>
    /// <param name="changed">Told after a key is saved or removed.</param>
    public KeysView(ISecretStore keys, IReadOnlyList<string>? only = null, Action? changed = null)
    {
        (this.keys, this.only, this.changed) = (keys, only, changed);
        Draw();
    }

    private void Draw()
    {
        Children.Clear();
        var first = true;
        foreach (var key in SecretNames.Settable.Where(key => only is null || only.Contains(key.Name)))
        {
            if (!first)
            {
                Children.Add(Ui.Rule());
            }
            first = false;
            Children.Add(Row(key));
        }
        Children.Add(Ui.Note("Stored in Windows Credential Manager for your Windows account on this PC, never in a file, a log or the chat. Aura's server asks this app for a key when it needs one, and can't once the app is closed."));
    }

    private StackPanel Row(SettableKey key)
    {
        var (purpose, get, paste) = About.GetValueOrDefault(key.Name, ("", null, "Paste the key"));
        var name = key.Label.Split(" (")[0];
        var (state, set) = State(key.Name);
        var all = new StackPanel { Margin = new Thickness(0, 4, 0, 4) };
        var buttons = new StackPanel { Orientation = Orientation.Horizontal };
        if (!set && get is not null)
        {
            buttons.Children.Add(Ui.Small("Get a key", () => Browse(get)));
        }
        if (set)
        {
            buttons.Children.Add(Ui.Small("Remove", () =>
            {
                if (MessageBox.Show(Window.GetWindow(this), $"Remove the {name} from this PC?", "Aura", MessageBoxButton.OKCancel, MessageBoxImage.Question, MessageBoxResult.Cancel) != MessageBoxResult.OK)
                {
                    return;
                }
                Try(() => keys.Delete(key.Name), "Windows wouldn't remove it");
            }));
        }
        buttons.Children.Add(Ui.Small(set ? "Replace" : "Add", () =>
        {
            (entering, trouble) = (key.Name, null);
            Draw();
        }));
        all.Children.Add(Ui.Row(name, buttons));
        if (purpose.Length > 0)
        {
            all.Children.Add(Ui.Note(purpose));
        }
        var said = Ui.Text(state, 12, dim: true);
        said.FontFamily = Ui.Mono;
        all.Children.Add(said);
        if (entering != key.Name)
        {
            return all;
        }
        var pasted = new PasswordBox { Margin = new Thickness(0, 6, 0, 0), Padding = new Thickness(4, 3, 4, 3), ToolTip = paste };
        System.Windows.Automation.AutomationProperties.SetName(pasted, paste);
        var save = Ui.Small("Save to this PC", () => { });
        void Save()
        {
            var (value, why) = key.Checked(pasted.Password);
            pasted.Clear();
            if (value is null)
            {
                trouble = why;
                Draw();
                return;
            }
            entering = null;
            Try(() => keys.Set(key.Name, value), "Windows wouldn't keep it");
        }
        save.Click += (_, _) => Save();
        save.IsEnabled = false;
        pasted.PasswordChanged += (_, _) => save.IsEnabled = pasted.Password.Length > 0;
        pasted.KeyDown += (_, pressed) =>
        {
            if (pressed.Key == Key.Enter && pasted.Password.Length > 0)
            {
                Save();
            }
        };
        all.Children.Add(Ui.Note(paste));
        all.Children.Add(pasted);
        var acts = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 6, 0, 0) };
        acts.Children.Add(Ui.Small("Cancel", () =>
        {
            (entering, trouble) = (null, null);
            Draw();
        }));
        acts.Children.Add(save);
        all.Children.Add(acts);
        if (trouble is not null)
        {
            all.Children.Add(Ui.Warn(trouble));
        }
        pasted.Loaded += (_, _) => pasted.Focus();
        return all;
    }

    private void Try(Action change, string otherwise)
    {
        try
        {
            change();
            trouble = null;
            changed?.Invoke();
        }
        catch (Exception fault) when (fault is not OutOfMemoryException)
        {
            trouble = $"{otherwise}: {fault.Message}";  // Windows' own words; the key is not among them
            MessageBox.Show(Window.GetWindow(this), trouble, "Aura", MessageBoxButton.OK, MessageBoxImage.Warning);
        }
        Draw();
    }

    private void Browse(string address)
    {
        try
        {
            using var opened = System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(address) { UseShellExecute = true });
        }
        catch (Exception fault) when (fault is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            MessageBox.Show(Window.GetWindow(this), $"Windows couldn't open {address}.", "Aura");
        }
    }

    /// <summary>Whether a key is there, without keeping or showing it.</summary>
    private (string Said, bool Set) State(string name)
    {
        try
        {
            return keys.Get(name) is null ? ("Not set", false) : ("Set", true);
        }
        catch (Exception fault) when (fault is not OutOfMemoryException)
        {
            return ("What is kept here can't be read back whole. Replace the key, or remove it.", true);
        }
    }
}
