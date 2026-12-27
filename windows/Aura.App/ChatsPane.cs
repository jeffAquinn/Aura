using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using Aura.Client;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The saved chats, beside the conversation: the list, a new conversation, and opening,
/// archiving and deleting one. Each is the chats' store's to do; this shows what it holds.</summary>
internal sealed class ChatsPane : DockPanel
{
    private readonly ChatsStore chats;
    private readonly ListBox list = new() { BorderThickness = new Thickness(0), Background = System.Windows.Media.Brushes.Transparent };
    private readonly CheckBox archived = new() { Content = "Show archived", Margin = new Thickness(14, 6, 14, 6) };
    private readonly TextBlock trouble = Ui.Text("", 12.5);

    public ChatsPane(ChatsStore chats)
    {
        this.chats = chats;
        var fresh = Ui.Button("New conversation", async () => await chats.New());
        fresh.Margin = new Thickness(14, 14, 14, 6);
        fresh.HorizontalAlignment = HorizontalAlignment.Stretch;
        SetDock(fresh, Dock.Top);
        Children.Add(fresh);

        var title = Ui.Text("Saved chats", 12.5, dim: true, bold: true);
        title.Margin = new Thickness(16, 10, 14, 2);
        SetDock(title, Dock.Top);
        Children.Add(title);

        trouble.Foreground = Ui.Trouble;
        trouble.Margin = new Thickness(16, 4, 14, 10);
        SetDock(trouble, Dock.Bottom);
        Children.Add(trouble);

        archived.Click += (_, _) => Draw();
        SetDock(archived, Dock.Bottom);
        Children.Add(archived);

        ScrollViewer.SetHorizontalScrollBarVisibility(list, ScrollBarVisibility.Disabled);  // a long title is cut short, not scrolled to
        list.MouseDoubleClick += (_, _) => Open();
        list.KeyDown += (_, key) =>
        {
            if (key.Key == Key.Enter)
            {
                Open();
            }
        };
        list.ContextMenuOpening += (_, opening) =>
        {
            if (list.SelectedItem is not ListBoxItem { Tag: SavedChat chat })
            {
                opening.Handled = true;  // nothing is selected: there is nothing to offer
                return;
            }
            Fill(list.ContextMenu!, chat);
        };
        list.ContextMenu = new ContextMenu();
        Children.Add(list);

        chats.Changed += Changed;  // for as long as the list lives, as the conversation's view does
        Loaded += async (_, _) => await chats.Load();
    }

    private void Changed() => Dispatcher.BeginInvoke(Draw);

    private void Draw()
    {
        var selected = (list.SelectedItem as ListBoxItem)?.Tag is SavedChat was ? was.Id : null;
        list.Items.Clear();
        foreach (var chat in chats.Chats.Where(chat => archived.IsChecked == true || !chat.Archived))
        {
            var row = new StackPanel { Margin = new Thickness(4, 3, 4, 3) };
            var name = Ui.Text(chat.Held ? "(on hold)" : chat.Title.Length > 0 ? chat.Title : "(no title)", 13.5, bold: chat.Id == chats.Current);
            name.TextWrapping = TextWrapping.NoWrap;
            name.TextTrimming = TextTrimming.CharacterEllipsis;
            row.Children.Add(name);
            row.Children.Add(Ui.Text(Ui.When(chat.Updated) + (chat.Archived ? " · archived" : "") + (chat.Id == chats.Current ? " · open" : ""), 11.5, dim: true));
            var item = new ListBoxItem { Content = row, Tag = chat, ToolTip = chat.Held ? "This chat is on hold." : chat.Title };
            list.Items.Add(item);
            if (chat.Id == selected)
            {
                list.SelectedItem = item;
            }
        }
        trouble.Text = chats.Trouble ?? "";
        trouble.Visibility = chats.Trouble is null ? Visibility.Collapsed : Visibility.Visible;
    }

    private async void Open()
    {
        if (list.SelectedItem is ListBoxItem { Tag: SavedChat chat } && chat.Id != chats.Current)
        {
            await chats.Open(chat.Id);
        }
    }

    private void Fill(ContextMenu menu, SavedChat chat)
    {
        menu.Items.Clear();
        var open = new MenuItem { Header = "Open", IsEnabled = chat.Id != chats.Current };
        open.Click += async (_, _) => await chats.Open(chat.Id);
        var archive = new MenuItem { Header = chat.Archived ? "Bring back from the archive" : "Archive" };
        archive.Click += async (_, _) => await chats.Archive(chat.Id, !chat.Archived);
        var delete = new MenuItem { Header = "Delete" };
        delete.Click += async (_, _) =>
        {
            var asked = MessageBox.Show(Window.GetWindow(this), $"Delete the saved chat “{(chat.Held ? "(on hold)" : chat.Title)}”?" + (chat.Id == chats.Current ? "\n\nIt is the open one: a new conversation takes its place." : ""),
                "Aura", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No);
            if (asked == MessageBoxResult.Yes)
            {
                await chats.Delete(chat.Id);
            }
        };
        menu.Items.Add(open);
        menu.Items.Add(archive);
        menu.Items.Add(delete);
    }
}
