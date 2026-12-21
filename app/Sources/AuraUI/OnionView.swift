import AppKit
import AuraKit
import SwiftUI
import UniformTypeIdentifiers
import WebKit

/// The Onion of Understanding (assets/onion.html) in a web view that can open nothing else. The page
/// has no network access (its own Content-Security-Policy) and three things it can ask the app for:
/// save its journal, copy its S.O.P., and export its Cycle Audit through the save panel.
public struct OnionView: NSViewRepresentable {
    let page: URL
    let journal: OnionJournal

    public init(page: URL, journal: OnionJournal = OnionJournal()) {
        self.page = page
        self.journal = journal
    }

    public func makeCoordinator() -> OnionBridge { OnionBridge(page: page, journal: journal) }
    public func makeNSView(context: Context) -> WKWebView { context.coordinator.makeWebView() }
    public func updateNSView(_ view: WKWebView, context: Context) {}
}

@MainActor
public final class OnionBridge: NSObject, WKScriptMessageHandlerWithReply, WKNavigationDelegate {
    static let name = "aura"
    private let page: URL
    private let journal: OnionJournal
    private weak var webView: WKWebView?
    /// Replaced in tests, which must not open a panel or touch the user's clipboard.
    var copy: (String) -> Bool = { text in
        NSPasteboard.general.clearContents()
        return NSPasteboard.general.setString(text, forType: .string)
    }
    var export: (_ name: String, _ text: String, _ window: NSWindow?) async throws -> Bool = OnionBridge.savePanel

    init(page: URL, journal: OnionJournal) {
        self.page = page.standardizedFileURL
        self.journal = journal
    }

    func makeWebView() -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()  // the journal file is the only saved copy
        configuration.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: Self.name)
        let view = WKWebView(frame: .zero, configuration: configuration)
        webView = view
        NotificationCenter.default.addObserver(self, selector: #selector(receiveGrowth(_:)),
                                               name: OnionJournal.growthArrived, object: nil)
        view.navigationDelegate = self
        load(in: view)
        return view
    }

    @objc private func receiveGrowth(_ notification: Notification) {
        if notification.object as? URL == journal.file, let webView { deliverGrowth(to: webView) }
    }

    public func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        deliverGrowth(to: webView)
    }

    private func deliverGrowth(to view: WKWebView) {
        guard let events = try? journal.pendingGrowth(), !events.isEmpty else { return }
        view.callAsyncJavaScript("receiveGrowth(events)", arguments: ["events": events], in: nil, in: .page) { _ in }
    }

    /// The journal is handed over before the page's own script runs, read again for every load.
    private func load(in view: WKWebView) {
        let loaded = try? journal.load()
        let data = try? JSONSerialization.data(withJSONObject: [
            "saved": loaded?.json ?? NSNull(), "movedAside": loaded?.movedAside ?? NSNull(), "failed": loaded == nil,
        ] as [String: Any])
        let boot = data.flatMap { String(data: $0, encoding: .utf8) } ?? #"{"saved":null,"failed":true}"#
        let scripts = view.configuration.userContentController
        scripts.removeAllUserScripts()
        scripts.addUserScript(WKUserScript(source: "window.auraOnion = \(boot);", injectionTime: .atDocumentStart,
                                           forMainFrameOnly: true))
        view.loadFileURL(page, allowingReadAccessTo: page)
    }

    public func userContentController(_ controller: WKUserContentController,
                                      didReceive message: WKScriptMessage) async -> (Any?, String?) {
        guard message.frameInfo.isMainFrame, let body = message.body as? [String: Any],
              let kind = body["kind"] as? String, let text = body["text"] as? String else {
            return (nil, "Aura didn't understand the request.")
        }
        do {
            switch kind {
            case "save":
                try journal.save(text)
                try journal.acknowledgeGrowth(in: text)
                return (true, nil)
            case "copy":
                return copy(text) ? (true, nil) : (nil, "The clipboard refused the text.")
            case "export":
                return (try await export(body["name"] as? String ?? "uaat_cycle_audit.md", text, message.webView?.window), nil)
            default:
                return (nil, "Aura didn't understand the request.")
            }
        } catch {
            return (nil, error.localizedDescription)
        }
    }

    public func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        action.request.url?.standardizedFileURL == page ? .allow : .cancel
    }

    public func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { load(in: webView) }

    /// False when the user cancels.
    private static func savePanel(name: String, text: String, window: NSWindow?) async throws -> Bool {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = (name as NSString).lastPathComponent
        panel.allowedContentTypes = [UTType(filenameExtension: "md") ?? .plainText]
        let answer = if let window { await panel.beginSheetModal(for: window) } else { await panel.begin() }
        guard answer == .OK, let url = panel.url else { return false }
        try Data(text.utf8).write(to: url, options: .atomic)
        return true
    }
}
