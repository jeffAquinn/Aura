using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using Aura.Client;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The app's half of the owner check (the design's section 7). The owner command in the
/// distro's terminal prints a challenge; the owner pastes it here, sees what it is for, and
/// Windows Hello asks before the key signs. The answer goes back by hand. Nothing here talks to
/// the server: both ends are a terminal and a person.</summary>
internal sealed class OwnerCheckView : ScrollViewer
{
    private readonly IOwnerKey key;
    private readonly StackPanel rows = new() { Margin = new Thickness(16, 12, 16, 12) };
    private readonly TextBox pasted = new() { FontFamily = Ui.Mono, FontSize = 13, TextWrapping = TextWrapping.Wrap, AcceptsReturn = true, MinHeight = 44, Margin = new Thickness(0, 6, 0, 8) };  // a copy that starts on the blank line above the challenge pastes whole
    private readonly TextBlock about = Ui.Text("", 14);
    private readonly TextBlock trouble = Ui.Text("", 12.5);
    private readonly TextBox answer = Ui.Shown();
    private readonly Button sign;
    private readonly Button copy;
    private byte[]? modulus;
    private bool busy;

    public OwnerCheckView(IOwnerKey key)
    {
        this.key = key;
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
        Content = rows;
        trouble.Foreground = Ui.Trouble;
        answer.MinHeight = 70;
        answer.Visibility = Visibility.Collapsed;
        sign = Ui.Button("Answer with Windows Hello", async () => await Answer());
        copy = Ui.Button("Copy the answer", () => Ui.Copy(answer.Text));
        copy.Visibility = Visibility.Collapsed;
        pasted.TextChanged += (_, _) => Look();
        Draw();
    }

    private IntPtr Handle => Window.GetWindow(this) is { } window ? new WindowInteropHelper(window).Handle : IntPtr.Zero;

    private string? Digest => modulus is null ? null : OwnerLines.Digest(modulus);

    private void Draw()
    {
        rows.Children.Clear();
        rows.Children.Add(Ui.Text("Owner check", 18, bold: true));
        var what = Ui.Text("Placing or releasing a hold is done by you, in a terminal in the WSL distro: python -m aura.holds. "
            + "The command prints a challenge. Paste it here, read what it is for, and answer it with Windows Hello. "
            + "Then paste the answer back into the terminal. The app tells the server nothing. Lost-key recovery is at the end of this window.", 12.5, dim: true);
        what.Margin = new Thickness(0, 4, 0, 14);
        rows.Children.Add(what);
        try
        {
            modulus = key.Modulus();
        }
        catch (HelloException fault)
        {
            modulus = null;
            rows.Children.Add(Problem(fault.Message));
            rows.Children.Add(Recovery());
            return;
        }
        rows.Children.Add(modulus is null ? NoKey() : Key(modulus));
        if (modulus is null)
        {
            rows.Children.Add(Recovery());
            return;
        }
        rows.Children.Add(Ui.Text("A challenge from the terminal", 14, bold: true));
        rows.Children.Add(pasted);
        rows.Children.Add(about);
        rows.Children.Add(trouble);
        var line = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 8, 0, 8) };
        line.Children.Add(sign);
        line.Children.Add(copy);
        rows.Children.Add(line);
        rows.Children.Add(answer);
        rows.Children.Add(Recovery());
        Look();
    }

    /// <summary>Lost-key recovery. A key in Windows Hello can't be copied or backed up, and the
    /// distro replaces its enrolled key only with that key's yes. The way through is a recovery
    /// code, made in the terminal while the key still answers. This says how, and makes this PC a new
    /// key where the old one is gone or no longer signs. The app enrols nothing: the terminal does.</summary>
    private Border Recovery()
    {
        var panel = new StackPanel();
        panel.Children.Add(Ui.Text("Lost-key recovery", 16, bold: true));
        void Step(string head, string body, string? command = null)
        {
            var title = Ui.Text(head, 13.5, bold: true);
            title.Margin = new Thickness(0, 12, 0, 2);
            panel.Children.Add(title);
            panel.Children.Add(Ui.Text(body, 12.5, dim: true));
            if (command is not null)
            {
                var line = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 6, 0, 0) };
                var shown = new TextBox { Text = command, IsReadOnly = true, FontFamily = Ui.Mono, FontSize = 13, MinWidth = 320, Margin = new Thickness(0, 0, 8, 0), VerticalContentAlignment = VerticalAlignment.Center };
                System.Windows.Automation.AutomationProperties.SetName(shown, head);
                line.Children.Add(shown);
                line.Children.Add(Ui.Button("Copy", () => Ui.Copy(command)));
                panel.Children.Add(line);
            }
        }
        var why = Ui.Text("Windows Hello keeps the owner key on this PC only. If Windows Hello is reset, Windows is set up again or the PC is replaced, "
            + "that key is gone, and the distro takes a new one only with the old key's yes or with a recovery code.", 12.5, dim: true);
        why.Margin = new Thickness(0, 4, 0, 0);
        panel.Children.Add(why);
        Step("Before anything is lost: make a recovery code",
            "Run this in the distro's terminal, in Aura's folder, while this PC's key is the enrolled one. It prints a challenge to answer above, then shows the code once. "
            + "Keep the code away from this PC: on paper, or in a password manager on another device. Making a new code ends the one before it.",
            "uv run python -m aura.holds recovery-code");
        Step("After the key is lost: enrol a new one with the code",
            "Set up a key on this PC (the button above, or the one below where the old key is still here and no longer signs). Then run this, paste the new key line, "
            + "type the code, and answer the challenge above. The holds stay as they are. The code is used up: make another for the new key.",
            "uv run python -m aura.holds recover");
        Step("With no code and no key", "Nothing in the app or the command replaces the enrolled key. That is on purpose: whatever could would also work for someone who isn't you.");

        if (modulus is not null)
        {
            var said = Problem("");
            var fresh = Ui.Button("Replace this PC's key with a new one", async () =>
            {
                if (busy)
                {
                    return;
                }
                var asked = MessageBox.Show(Window.GetWindow(this),
                    $"Remove this PC's owner key ({OwnerLines.Fingerprint(modulus)}) and make a new one?\n\n"
                    + "The key that is removed can never answer again. If it is the key enrolled in the distro, only a recovery code can enrol the new one: "
                    + "without a code, placing and releasing holds stops working for good.\n\nDo this only when the key no longer signs.",
                    "Aura", MessageBoxButton.OKCancel, MessageBoxImage.Warning, MessageBoxResult.Cancel);
                if (asked != MessageBoxResult.OK)
                {
                    return;
                }
                busy = true;
                var window = Handle;
                try
                {
                    await Task.Run(() =>
                    {
                        key.Delete();
                        key.Create(window);
                    });
                }
                catch (HelloException fault)
                {
                    said.Text = fault.Message;
                    return;
                }
                finally
                {
                    busy = false;
                }
                Draw();
            });
            fresh.HorizontalAlignment = HorizontalAlignment.Left;
            fresh.Margin = new Thickness(0, 14, 0, 0);
            panel.Children.Add(fresh);
            panel.Children.Add(said);
        }
        return new Border { Child = panel, BorderBrush = Ui.Line, BorderThickness = new Thickness(0, 1, 0, 0), Margin = new Thickness(0, 22, 0, 0), Padding = new Thickness(0, 16, 0, 8) };
    }

    private static TextBlock Problem(string text)
    {
        var said = Ui.Text(text, 13);
        said.Foreground = Ui.Trouble;
        return said;
    }

    private StackPanel NoKey()
    {
        var panel = new StackPanel { Margin = new Thickness(0, 0, 0, 14) };
        panel.Children.Add(Ui.Text("This PC has no owner key yet.", 14, bold: true));
        var how = Ui.Text("Setting it up makes a key that Windows Hello keeps and asks you for each time it is used. "
            + "Windows Hello has to be set up on this PC (a PIN at least): there is no other way.", 12.5, dim: true);
        how.Margin = new Thickness(0, 2, 0, 8);
        panel.Children.Add(how);
        var said = Problem("");
        var make = Ui.Button("Set up the owner key", async () =>
        {
            if (busy)
            {
                return;
            }
            busy = true;
            var window = Handle;
            try
            {
                await Task.Run(() => key.Create(window));
                Draw();
            }
            catch (HelloException fault)
            {
                said.Text = fault.Message;
            }
            finally
            {
                busy = false;
            }
        });
        make.HorizontalAlignment = HorizontalAlignment.Left;
        panel.Children.Add(make);
        panel.Children.Add(said);
        return panel;
    }

    private StackPanel Key(byte[] modulus)
    {
        var panel = new StackPanel { Margin = new Thickness(0, 0, 0, 16) };
        panel.Children.Add(Ui.Text($"This PC's owner key: {OwnerLines.Fingerprint(modulus)}", 14, bold: true));
        var how = Ui.Text("To enrol it, run python -m aura.holds enrol in the distro's terminal and paste the line below when it asks. "
            + "The terminal shows the same fingerprint. This line is the key's public half: it is not a secret.", 12.5, dim: true);
        how.Margin = new Thickness(0, 2, 0, 6);
        panel.Children.Add(how);
        var line = Ui.Shown(OwnerLines.Key(modulus));
        line.MinHeight = 70;
        panel.Children.Add(line);
        var copyKey = Ui.Button("Copy the key line", () => Ui.Copy(line.Text));
        copyKey.HorizontalAlignment = HorizontalAlignment.Left;
        copyKey.Margin = new Thickness(0, 6, 0, 0);
        panel.Children.Add(copyKey);
        return panel;
    }

    /// <summary>Say what the pasted challenge is for, or why it can't be answered. Signing is
    /// offered only for a challenge that reads whole, still runs and names this PC's key.</summary>
    private void Look()
    {
        answer.Visibility = copy.Visibility = Visibility.Collapsed;
        answer.Text = "";
        var text = pasted.Text.Trim();
        var challenge = OwnerChallenge.Read(text);
        var problem = text.Length == 0 ? "" : challenge is null ? "That isn't a challenge from Aura's owner command. It is one line that starts with aura-owner-1." : challenge.Problem(DateTimeOffset.UtcNow, Digest);
        about.Text = challenge is null ? "" : $"It asks you to confirm:  {challenge.Says}";
        trouble.Text = problem ?? "";
        sign.IsEnabled = challenge is not null && problem is null && !busy;
    }

    private async Task Answer()
    {
        var challenge = OwnerChallenge.Read(pasted.Text.Trim());
        if (busy || challenge is null || challenge.Problem(DateTimeOffset.UtcNow, Digest) is not null)
        {
            Look();
            return;
        }
        busy = true;
        sign.IsEnabled = false;
        var window = Handle;
        try
        {
            var signature = await Task.Run(() => key.Sign(challenge.Message, challenge.Says, window));
            pasted.Text = "";  // one answer for one challenge; this also clears what is shown, so the answer is set after it
            about.Text = $"Answered:  {challenge.Says}";
            answer.Text = OwnerLines.Answer(signature);
            answer.Visibility = copy.Visibility = Visibility.Visible;
        }
        catch (HelloException fault)
        {
            trouble.Text = fault.Message;
        }
        finally
        {
            busy = false;
            sign.IsEnabled = OwnerChallenge.Read(pasted.Text.Trim()) is { } again && again.Problem(DateTimeOffset.UtcNow, Digest) is null;
        }
    }
}
