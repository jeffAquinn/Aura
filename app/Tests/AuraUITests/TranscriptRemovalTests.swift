import AppKit
@testable import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

/// Deleting or leaving a chat replaces the transcript's list with a shorter one while its rows are
/// still on screen. A row must never look its old position up in the new list: that stopped the app
/// with "Index out of range" in `TranscriptContent.spacing` (crash report, 2026-12-23 11:27).
@MainActor
@Suite(.serialized)
struct TranscriptRemovalTests {
    private static func conversation(_ count: Int) -> [ChatStore.Item] {
        (0..<count).map { i in
            ChatStore.Item(role: i.isMultiple(of: 2) ? .user : .aura, text: "Message \(i): a line of text for the transcript.")
        }
    }

    /// Drawn in a window (offscreen). Before the fix the test process stopped here.
    @Test(arguments: [0, 2])
    func aLongConversationReplacedByAShortOneKeepsTheAppRunning(remaining: Int) async throws {
        let store = ChatStore(items: Self.conversation(14))  // more than the fixed tail of six: the lazy part exists
        let host = NSHostingView(rootView: TranscriptView(store: store, avatar: nil)
            .frame(width: 420, height: 520)
            .environment(\.chatText, .standard)
            .environment(\.bubbles, .standard))
        let window = NSWindow(contentRect: CGRect(x: 0, y: 0, width: 420, height: 520), styleMask: [.titled],
                              backing: .buffered, defer: false)
        window.contentView = host
        for _ in 0..<10 { host.layoutSubtreeIfNeeded(); try await Task.sleep(for: .milliseconds(30)) }

        // As ChatStore.deleteChat, openChat and the new-chat path: the bubbles are dropped and the
        // conversation the server returned is shown.
        store.items.removeAll()
        store.items = (0..<remaining).map { i in ChatStore.Item(role: i == 0 ? .user : .aura, text: "Fresh \(i)") }
        for _ in 0..<10 { host.layoutSubtreeIfNeeded(); try await Task.sleep(for: .milliseconds(30)) }
        #expect(store.items.count == remaining)
    }

    @Test func spacingIsTakenFromTheListTheRowWasBuiltFrom() {
        let items = [ChatStore.Item(role: .user, text: "a"), ChatStore.Item(role: .aura, text: "b"),
                     ChatStore.Item(role: .status, text: "c"), ChatStore.Item(role: .aura, text: "d"),
                     ChatStore.Item(role: .aura, text: "e")]
        #expect((0..<5).map { TranscriptContent.spacing(before: $0, in: items) } == [0, 16, 6, 6, 10])
        // A position the list no longer has gives no space, and no stop.
        #expect(TranscriptContent.spacing(before: 5, in: items) == 0)
        #expect(TranscriptContent.spacing(before: 3, in: []) == 0)
    }
}
