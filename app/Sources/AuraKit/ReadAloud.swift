import Foundation

/// A message's time as the chat shows it (chat-read-aloud.md). The server stamps each message in UTC; a message
/// from before that has no time, and none is guessed.
public enum ChatTime {
    public static func parse(_ iso: String) -> Date? {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.date(from: iso)
    }

    /// "4:46 PM" today, "Dec 20, 4:46 PM" before.
    public static func label(_ date: Date, now: Date = Date(), calendar: Calendar = .current, locale: Locale = .current) -> String {
        var style = Date.FormatStyle(date: .omitted, time: .shortened, locale: locale, calendar: calendar, timeZone: calendar.timeZone)
        if !calendar.isDate(date, inSameDayAs: now) {
            style = Date.FormatStyle(locale: locale, calendar: calendar, timeZone: calendar.timeZone)
                .month(.abbreviated).day().hour().minute()
        }
        return date.formatted(style)
    }

    /// The tooltip: the full date and time.
    public static func full(_ date: Date) -> String {
        date.formatted(date: .complete, time: .standard)
    }
}

/// What Aura reads aloud from a chat: each message with who said it, tool status lines left out, a card as its
/// spoken approval sentence. Nothing is sent to a model; the app's own voice reads it.
public enum ReadAloud {
    public enum Range: Sendable, Equatable {
        case whole, fromMiddle, first(Int), last(Int), from(Int)

        /// The messages it covers, of `count` readable messages.
        public func indices(_ count: Int) -> Swift.Range<Int> {
            switch self {
            case .whole: 0..<count
            case .fromMiddle: (count / 2)..<count
            case let .first(n): 0..<min(max(n, 0), count)
            case let .last(n): max(count - max(n, 0), 0)..<count
            case let .from(start): min(max(start, 0), count)..<count
            }
        }
    }

    /// Whether an item can be read, judged from its role and fields only: cheap enough for every redraw.
    public static func mayRead(_ item: ChatStore.Item) -> Bool {
        switch item.role {
        case .user, .aura, .error: item.speaker != "notice" && !item.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        case .approval: !item.actions.isEmpty
        default: false
        }
    }

    public static func spoken(_ item: ChatStore.Item) -> String? {
        switch item.role {
        case .user: said("You", item.text)
        case .aura, .error: said(item.speaker == "neo" ? DisplayNames.agent(.neo) : "Aura", item.text)
        case .approval where !item.actions.isEmpty: "A card: " + SpeechPlanner.approvalSentence(item.actions)
        default: nil
        }
    }

    public static func spoken(_ message: ConversationInfo.Message) -> String? {
        said(message.role == "user" ? "You" : "Aura", message.text)
    }

    private static func said(_ who: String, _ markdown: String) -> String? {
        let text = SpeechPlanner.speakable(markdown)
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
        return "\(who) said: \(text)"
    }
}
