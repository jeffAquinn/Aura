using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
using Aura.Client;
using Aura.Core;

namespace Aura.Desktop;

/// <summary>The saved chats, in a panel that opens under the header's button as the Mac app's does:
/// a new chat, the recent ones, the archived ones, and opening, archiving and deleting one. Each is
/// the chats' store's to do; this shows what it holds.</summary>
internal sealed class ChatsMenu
{
    /// <summary>How many recent chats are listed, as on the Mac.</summary>
    private const int Recents = 15;

    private readonly ChatsStore chats;
    private readonly ConversationStore conversation;
    private readonly StackPanel rows = new();
    private readonly Popup popup = new() { StaysOpen = false, AllowsTransparency = true, Placement = PlacementMode.Bottom, VerticalOffset = 6, PopupAnimation = PopupAnimation.Fade };

    public ChatsMenu(ChatsStore chats, ConversationStore conversation)
    {
        (this.chats, this.conversation) = (chats, conversation);
        popup.Child = new Border
        {
            Width = 360,
            Padding = new Thickness(8),
            Margin = new Thickness(8),
            CornerRadius = new CornerRadius(10),
            BorderBrush = Ui.Line,
            BorderThickness = new Thickness(1),
            Background = Ui.Paint("SolidBackgroundFillColorBaseBrush", SystemColors.WindowBrush),
            Effect = new System.Windows.Media.Effects.DropShadowEffect { BlurRadius = 14, ShadowDepth = 3, Opacity = 0.25 },
            Child = new ScrollViewer { Content = rows, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, MaxHeight = 460 },
        };
        chats.Changed += () => popup.Dispatcher.BeginInvoke(Draw);
        conversation.Changed += () => popup.Dispatcher.BeginInvoke(() =>
        {
            if (popup.IsOpen)
            {
                Draw();
            }
        });
    }

    public async void Show(UIElement under)
    {
        if (popup.IsOpen)
        {
            popup.IsOpen = false;
            return;
        }
        popup.PlacementTarget = under;
        Draw();
        popup.IsOpen = true;
        await chats.Load();
    }

    private bool Busy => conversation.Running || conversation.Waiting is not null;

    private void Draw()
    {
        rows.Children.Clear();
        var fresh = Row(Ui.IconCompose, "New Chat", null, "Start a new conversation", async () =>
        {
            popup.IsOpen = false;
            await chats.New();
        });
        fresh.IsEnabled = !Busy;
        rows.Children.Add(fresh);

        var recent = chats.Chats.Where(chat => !chat.Archived).Take(Recents).ToList();
        var archived = chats.Chats.Where(chat => chat.Archived).ToList();
        Section("Recents", recent, archived: false);
        Section("Archived", archived, archived: true);
        if (chats.Trouble is { } trouble)
        {
            var said = Ui.Text(trouble, 12.5);
            said.Foreground = Ui.Trouble;
            said.Margin = new Thickness(6, 6, 6, 2);
            rows.Children.Add(said);
        }
    }

    private void Section(string title, IReadOnlyList<SavedChat> listed, bool archived)
    {
        if (listed.Count == 0)
        {
            return;
        }
        var head = Ui.Text(title, 11.5, dim: true);
        head.Margin = new Thickness(6, 8, 6, 2);
        rows.Children.Add(head);
        foreach (var chat in listed)
        {
            rows.Children.Add(ChatRow(chat, archived));
        }
    }

    /// <summary>One chat: its title and when it was last written to, and, under the pointer, the
    /// buttons that archive and delete it.</summary>
    private Grid ChatRow(SavedChat chat, bool archived)
    {
        var current = chat.Id == chats.Current;
        var name = chat.Held ? "(on hold)" : chat.Title.Length > 0 ? chat.Title : "(no title)";
        var open = Row(current ? Ui.IconOpen : archived ? Ui.IconArchive : Ui.IconChat, name, Ui.When(chat.Updated),
            current ? "Already selected" : chat.Held ? "This chat is on hold." : "Continue this conversation", async () =>
            {
                popup.IsOpen = false;
                await chats.Open(chat.Id);
            });
        open.IsEnabled = !Busy && !current;
        open.Opacity = 1;  // the open chat is shown in full, with its mark: it is only not a button

        var acts = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Visibility = Visibility.Hidden };
        var archive = Small(archived ? Ui.IconRestore : Ui.IconArchive, archived ? "Restore to Recents" : "Archive", async () => await chats.Archive(chat.Id, !archived));
        var delete = Small(Ui.IconDelete, "Delete", async () =>
        {
            popup.IsOpen = false;
            var asked = MessageBox.Show(Application.Current.MainWindow, $"Delete the saved chat “{name}”?" + (current ? "\n\nIt is the open one: a new conversation takes its place." : ""),
                "Aura", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No);
            if (asked == MessageBoxResult.Yes)
            {
                await chats.Delete(chat.Id);
            }
        });
        acts.Children.Add(archive);
        acts.Children.Add(delete);
        acts.IsEnabled = !Busy;

        var row = new Grid { Background = Brushes.Transparent };
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        row.Children.Add(open);
        Grid.SetColumn(acts, 1);
        row.Children.Add(acts);
        row.MouseEnter += (_, _) => acts.Visibility = Visibility.Visible;
        row.MouseLeave += (_, _) => acts.Visibility = Visibility.Hidden;
        // By keyboard there is no pointer: the buttons show while anything in the row has the focus.
        row.IsKeyboardFocusWithinChanged += (_, _) => acts.Visibility = row.IsKeyboardFocusWithin || row.IsMouseOver ? Visibility.Visible : Visibility.Hidden;
        return row;
    }

    private static Button Row(string icon, string title, string? under, string tip, Action pressed)
    {
        var words = new StackPanel { Margin = new Thickness(8, 0, 0, 0), VerticalAlignment = VerticalAlignment.Center };
        var name = Ui.Text(title, 13.5);
        name.TextWrapping = TextWrapping.NoWrap;
        name.TextTrimming = TextTrimming.CharacterEllipsis;
        words.Children.Add(name);
        if (under is not null)
        {
            words.Children.Add(Ui.Text(under, 11, dim: true));
        }
        var content = new DockPanel();
        var glyph = Ui.Glyph(icon, 14);
        DockPanel.SetDock(glyph, Dock.Left);
        content.Children.Add(glyph);
        content.Children.Add(words);
        var button = Ui.Plain(content, tip, pressed);
        button.HorizontalContentAlignment = HorizontalAlignment.Stretch;
        button.HorizontalAlignment = HorizontalAlignment.Stretch;
        button.Padding = new Thickness(6, 4, 6, 4);
        System.Windows.Automation.AutomationProperties.SetName(button, title);
        return button;
    }

    private static Button Small(string icon, string tip, Action pressed)
    {
        var button = Ui.Plain(Ui.Glyph(icon, 13), tip, pressed);
        (button.Width, button.Height) = (26, 26);
        return button;
    }
}
