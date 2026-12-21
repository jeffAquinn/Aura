import AppKit
import AuraKit
import UserNotifications

/// Mac notifications when Aura answers the user in Slack (or another messaging app). macOS asks
/// the user once, the first time; clicking a notification opens Aura's panel.
@MainActor
final class Notifier: NSObject, UNUserNotificationCenterDelegate {
    var onOpen: () -> Void = {}
    private var asked = false
    private var waiting = false
    private static let waitingID = "aura-waiting"

    /// Only inside Aura.app: the notification center needs a bundled app (not `swift run`).
    private var center: UNUserNotificationCenter? {
        Bundle.main.bundleURL.pathExtension == "app" ? UNUserNotificationCenter.current() : nil
    }

    /// Aura's answer to the owner's Slack command (from the mirror feed).
    func post(_ message: IncomingMessage) {
        guard let center else { return }
        Task {
            await allow(center)
            let content = UNMutableNotificationContent()
            content.title = "Aura answered you in \(message.source)"  // only Aura's answers notify
            content.subtitle = message.heading
            content.body = message.text.replacingOccurrences(of: "**", with: "")  // Markdown marks read as noise
            content.sound = .default
            content.threadIdentifier = message.heading  // one stack per channel
            try? await center.add(UNNotificationRequest(identifier: "aura-message-\(UUID().uuidString)",
                                                        content: content, trigger: nil))
        }
    }

    /// macOS asks the user once, before the first notification.
    private func allow(_ center: UNUserNotificationCenter) async {
        center.delegate = self
        guard !asked else { return }
        asked = true
        let granted = (try? await center.requestAuthorization(options: [.alert, .sound])) ?? false
        AppLog.write("notifications: \(granted ? "allowed" : "not allowed")")
    }

    /// A card waits for the user's answer. It never says what the card asks: a locked screen can show it.
    func postWaiting() {
        guard let center else { return }
        waiting = true
        Task {
            await allow(center)
            guard waiting else { return }  // answered while macOS asked
            let content = UNMutableNotificationContent()
            content.title = "Aura needs your answer"
            content.body = "She's waiting on a card in her chat window."
            content.sound = .default
            try? await center.add(UNNotificationRequest(identifier: Self.waitingID, content: content, trigger: nil))
            if !waiting { center.removeDeliveredNotifications(withIdentifiers: [Self.waitingID]) }
        }
    }

    func clearWaiting() {
        waiting = false
        center?.removeDeliveredNotifications(withIdentifiers: [Self.waitingID])
    }

    /// A one-line notice, sent before returning (the uv prune at quit, disk-cleanup.md T5: the app
    /// quits right after, so this waits for the notification to be handed over). Posted only if
    /// notifications are already allowed: asking now would hold the quit on macOS's prompt.
    func postNow(title: String, body: String) async {
        guard let center else { return }
        let settings = await center.notificationSettings()
        guard settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional else { return }
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        try? await center.add(UNNotificationRequest(identifier: "aura-notice-\(UUID().uuidString)",
                                                    content: content, trigger: nil))
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification)
        async -> UNNotificationPresentationOptions {
        [.banner, .sound, .list]  // show it even while Aura is the active app
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        await MainActor.run { onOpen() }
    }
}
