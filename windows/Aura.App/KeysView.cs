using System.Windows;
using System.Windows.Controls;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The keys the person gives Aura, kept in Windows Credential Manager by the app (the
/// design's section 5). A key is pasted here and goes straight into the store: it never travels a
/// route, and it is never shown again, here or anywhere. The server asks the app for one when it
/// needs it, over the pipe the app started it with.</summary>
internal sealed class KeysView : ScrollViewer
{
    private readonly ISecretStore keys;
    private readonly StackPanel rows = new() { Margin = new Thickness(16, 12, 16, 12) };

    public KeysView(ISecretStore keys)
    {
        this.keys = keys;
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
        Content = rows;
        Draw();
    }

    private void Draw()
    {
        rows.Children.Clear();
        rows.Children.Add(Ui.Text("Keys", 18, bold: true));
        var about = Ui.Text("Kept in Windows Credential Manager for your Windows account on this PC, under names that start with Aura/secret/. "
            + "Aura's server asks this app for a key when it needs one, and it stops being able to when the app closes. "
            + "A key is never shown again once it is saved. Web search reads its key when Aura starts.", 12.5, dim: true);
        about.Margin = new Thickness(0, 4, 0, 14);
        rows.Children.Add(about);
        foreach (var key in SecretNames.Settable)
        {
            rows.Children.Add(Row(key));
        }
    }

    private Border Row(SettableKey key)
    {
        var (state, set) = State(key.Name);
        var said = Ui.Text(state, 12.5, dim: true);
        var pasted = new PasswordBox { MinWidth = 380, Margin = new Thickness(0, 0, 8, 0), VerticalContentAlignment = VerticalAlignment.Center };
        var line = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 8, 0, 0) };
        line.Children.Add(pasted);
        line.Children.Add(Ui.Button("Save", () =>
        {
            var (value, why) = key.Checked(pasted.Password);
            pasted.Clear();
            if (value is null)
            {
                Told(said, why!);
                return;
            }
            try
            {
                keys.Set(key.Name, value);
            }
            catch (Exception fault) when (fault is not OutOfMemoryException)
            {
                Told(said, $"Windows wouldn't keep it: {fault.Message}");  // Windows' own words; the key is not among them
                return;
            }
            Draw();
        }));
        var remove = Ui.Button("Remove", () =>
        {
            if (MessageBox.Show(Window.GetWindow(this), $"Remove the {key.Label.Split(" (")[0]} from this PC?", "Aura", MessageBoxButton.OKCancel,
                    MessageBoxImage.Question, MessageBoxResult.Cancel) != MessageBoxResult.OK)
            {
                return;
            }
            try
            {
                keys.Delete(key.Name);
            }
            catch (Exception fault) when (fault is not OutOfMemoryException)
            {
                Told(said, $"Windows wouldn't remove it: {fault.Message}");
                return;
            }
            Draw();
        });
        remove.IsEnabled = set;
        line.Children.Add(remove);

        var body = new StackPanel();
        body.Children.Add(Ui.Text(key.Label, 14, bold: true));
        body.Children.Add(said);
        body.Children.Add(line);
        return new Border
        {
            BorderBrush = Ui.Line,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(6),
            Padding = new Thickness(14, 10, 14, 12),
            Margin = new Thickness(0, 0, 0, 10),
            Child = body,
        };
    }

    private static void Told(TextBlock said, string what)
    {
        said.Text = what;
        said.Foreground = Ui.Trouble;
    }

    /// <summary>Whether a key is there, without keeping or showing it.</summary>
    private (string Said, bool Set) State(string name)
    {
        try
        {
            return keys.Get(name) is null ? ("Not set.", false) : ("Set. Paste a new one to replace it.", true);
        }
        catch (Exception fault) when (fault is not OutOfMemoryException)
        {
            return ("What is kept here can't be read back whole. Paste the key again, or remove it.", true);
        }
    }
}
