using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>What Aura and her agents changed in the Vault: the list, one change with the file before
/// and now, marking one as wrong, and undoing one. An undo over a later change is sent a second
/// time only after the person has seen what the file holds now and said yes (the core's rule).</summary>
internal sealed class ChangesView : Grid
{
    private readonly Server server;
    private readonly ListBox list = new() { BorderThickness = new Thickness(0) };
    private readonly TextBlock head = Ui.Text("Choose a change to see it.", 14, bold: true);
    private readonly TextBlock said = Ui.Text("", 13);
    private readonly TextBox earlier = Ui.Shown();
    private readonly TextBox current = Ui.Shown();
    private readonly TextBox note = new() { MinWidth = 260, Margin = new Thickness(0, 0, 8, 0) };
    private readonly StackPanel acts = new() { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 8, 0, 8), IsEnabled = false };
    private Change? chosen;

    public ChangesView(Server server)
    {
        this.server = server;
        ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(380) });
        ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

        var left = new DockPanel { Margin = new Thickness(12) };
        var refresh = Ui.Button("Refresh", async () => await Load());
        refresh.HorizontalAlignment = HorizontalAlignment.Left;
        refresh.Margin = new Thickness(0, 0, 0, 8);
        DockPanel.SetDock(refresh, Dock.Top);
        left.Children.Add(refresh);
        left.Children.Add(list);
        Children.Add(left);

        var right = new Grid { Margin = new Thickness(8, 12, 16, 12) };
        foreach (var height in new[] { GridLength.Auto, GridLength.Auto, GridLength.Auto, GridLength.Auto, new GridLength(1, GridUnitType.Star), GridLength.Auto, new GridLength(1, GridUnitType.Star) })
        {
            right.RowDefinitions.Add(new RowDefinition { Height = height });
        }
        acts.Children.Add(Ui.Button("Undo this change", Undo));
        acts.Children.Add(note);
        acts.Children.Add(Ui.Button("Mark as wrong, with this note", Flag));
        var before = Ui.Text("The file before the change", 12.5, dim: true);
        var now = Ui.Text("The file now", 12.5, dim: true);
        now.Margin = new Thickness(0, 8, 0, 0);
        foreach (var (part, row) in new (UIElement, int)[] { (head, 0), (said, 1), (acts, 2), (before, 3), (earlier, 4), (now, 5), (current, 6) })
        {
            SetRow(part, row);
            right.Children.Add(part);
        }
        SetColumn(right, 1);
        Children.Add(right);

        list.SelectionChanged += async (_, _) => await Show();
        IsVisibleChanged += async (_, _) =>
        {
            if (IsVisible)
            {
                await Load();
            }
        };
    }

    private async Task Load()
    {
        var (changes, trouble) = await server.Read<ChangeList>(() => server.Asks.Get("/v1/changes"));
        list.Items.Clear();
        (chosen, acts.IsEnabled) = (null, false);
        if (changes is null)
        {
            said.Text = trouble ?? "";
            return;
        }
        foreach (var change in changes.Changes)
        {
            var row = new StackPanel { Margin = new Thickness(2, 3, 2, 3) };
            var path = Ui.Text($"{change.Kind}  {change.Path}", 13.5);
            path.TextWrapping = TextWrapping.NoWrap;
            path.TextTrimming = TextTrimming.CharacterEllipsis;
            row.Children.Add(path);
            row.Children.Add(Ui.Text($"{Ui.When(change.Ts)} · {change.Actor}"
                + (change.By is { Length: > 0 } by ? $" · approved by {by}" : "")
                + (change.Flag is { Length: > 0 } ? " · marked as wrong" : "")
                + (change.FollowedBy is { Length: > 0 } then ? $" · {then}" : ""), 11.5, dim: true));
            list.Items.Add(new ListBoxItem { Content = row, Tag = change, ToolTip = change.Path });
        }
        if (changes.Changes.Count == 0)
        {
            said.Text = "Nothing has been changed in the Vault yet.";
        }
    }

    private async Task Show()
    {
        if (list.SelectedItem is not ListBoxItem { Tag: Change change })
        {
            return;
        }
        var (detail, trouble) = await server.Read<ChangeDetail>(() => server.Asks.Change(change.Id));
        if (list.SelectedItem is not ListBoxItem { Tag: Change now } || !ReferenceEquals(now, change))
        {
            return;  // another change was chosen while this one was read: its own answer is on its way
        }
        if (detail is null)
        {
            (chosen, acts.IsEnabled, said.Text) = (null, false, trouble ?? "");
            return;
        }
        (chosen, acts.IsEnabled) = (detail.Change, true);
        head.Text = $"{detail.Change.Kind}  {detail.Change.Path}";
        said.Text = detail.Change.Flag is { Length: > 0 } flag ? $"Marked as wrong: {flag}" : "";
        earlier.Text = detail.Earlier ?? (detail.EarlierExpired == true ? "(the earlier content is no longer kept)" : "(there was no file before, or it wasn't text)");
        current.Text = detail.Current ?? "(the file isn't there now, or isn't text)";
    }

    private async void Flag()
    {
        if (chosen is not { } change || note.Text.Trim().Length == 0)
        {
            said.Text = "Write a note that says what is wrong first.";
            return;
        }
        var words = note.Text.Trim();
        var (answer, trouble) = await server.Send(() => server.Asks.FlagChange(change.Id, words));
        said.Text = answer is null ? trouble ?? "" : answer.Succeeded ? "Marked as wrong." : Refusal.Read(answer.Status, answer.Body).Sentence;
        if (answer is { Succeeded: true })
        {
            note.Clear();
        }
    }

    private async void Undo()
    {
        if (chosen is not { } change)
        {
            return;
        }
        var (answer, trouble) = await server.Send(() => server.Asks.UndoChange(change.Id));
        if (answer is { Status: 409 })
        {
            ChangeConflict conflict;
            try
            {
                conflict = Wire.Read<ChangeConflict>(answer.Body);
            }
            catch (JsonException)
            {
                said.Text = Refusal.Read(answer.Status, answer.Body).Sentence;
                return;
            }
            if (conflict.CurrentSha256 is not { } seen)
            {
                said.Text = conflict.Error;
                return;
            }
            var holds = conflict.Current is null ? "(the file isn't there now, or isn't text)" : conflict.Current.Length > 1500 ? conflict.Current[..1500] + "\n…" : conflict.Current;
            current.Text = conflict.Current ?? holds;
            var asked = MessageBox.Show(Window.GetWindow(this), $"{conflict.Error}\n\nThe file now holds:\n\n{holds}\n\nUndo the change over that?", "Aura",
                MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No);
            if (asked != MessageBoxResult.Yes)
            {
                said.Text = "Nothing was undone.";
                return;
            }
            (answer, trouble) = await server.Send(() => server.Asks.UndoChange(change.Id, seen));
        }
        if (answer is null)
        {
            said.Text = trouble ?? "";
            return;
        }
        if (!answer.Succeeded)
        {
            said.Text = Refusal.Read(answer.Status, answer.Body).Sentence;
            return;
        }
        var done = "Undone.";
        try
        {
            done = Wire.Read<ChangeDone>(answer.Body).Output;
        }
        catch (JsonException)
        {
        }
        await Load();
        said.Text = done;
    }
}
