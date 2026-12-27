import AppKit
import Observation

/// The app delegate sees only whether the current sheet has edits, never its text.
@MainActor @Observable
public final class BriefQuitGuard {
    enum MenuState { case idle, asking, dismissing }
    private(set) var menuState = MenuState.idle
    private var presented = false
    private var afterDismissal: (() -> Void)?
    var hasEdits = false

    public init() {}

    func beginBrief() { presented = true }

    /// Ask inside the sheet before handing a menu request to AppKit. Keep the
    /// normal delegate path for termination requests from outside our menus.
    public func menuQuit(terminate: @escaping () -> Void) {
        guard presented else { return terminate() }
        guard menuState == .idle else { return }
        afterDismissal = terminate
        menuState = hasEdits ? .asking : .dismissing
    }

    func keepEditing() {
        guard menuState == .asking else { return }
        menuState = .idle
        afterDismissal = nil
    }

    func discardAndQuit() {
        guard menuState == .asking else { return }
        menuState = .dismissing
    }

    func didDismiss() {
        let quit = menuState == .dismissing ? afterDismissal : nil
        afterDismissal = nil
        menuState = .idle
        presented = false
        hasEdits = false
        quit?()
    }

    public func request(
        systemQuit: Bool,
        discard: () -> Bool,
        proceed: () -> NSApplication.TerminateReply
    ) -> NSApplication.TerminateReply {
        if hasEdits && !systemQuit && !discard() { return .terminateCancel }
        return proceed()
    }
}
