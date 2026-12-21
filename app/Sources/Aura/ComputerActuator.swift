import AppKit
import AuraKit
import Carbon.HIToolbox
import ScreenCaptureKit

/// HOL Phase 5: performs Neo's computer actions on this Mac, after Aura's server has checked them
/// against the user's grant (Aura/docs/specs/phase5-neo-computer-use-design.md). It re-checks the
/// scope itself: screenshots contain only the named app's front window, a click or scroll must fall
/// inside that window, and typing needs that app frontmost and never goes into a password field.
///
/// Permissions: macOS's post-event grant for the mouse and keyboard (CGPreflightPostEventAccess /
/// CGRequestPostEventAccess; System Settings names its pane differently across macOS versions), and
/// Screen Recording for screenshots. No Accessibility (AX) API is used, so it isn't needed. Both
/// grants belong to this signed app; an ad hoc rebuild drops them until they're granted again.
struct ComputerActuator: ComputerPerforming {
    func perform(_ action: ComputerAction) async -> ComputerResult {
        do {
            let text = try await run(action)
            return text
        } catch let error as Refusal {
            return ComputerResult(actionId: action.actionId, ok: false, error: error.message)
        } catch {
            return ComputerResult(actionId: action.actionId, ok: false, error: error.localizedDescription)
        }
    }

    struct Refusal: Error { let message: String }

    private func run(_ action: ComputerAction) async throws -> ComputerResult {
        let id = action.actionId
        if action.tool == "list_windows" {
            let lines = action.apps.flatMap { bundle in
                windows(of: bundle).map { "\(bundle): \($0.title.isEmpty ? "(untitled)" : $0.title), "
                    + "\(Int($0.bounds.width))×\(Int($0.bounds.height)) points" }
            }
            return ComputerResult(actionId: id, ok: true, text: lines.isEmpty ? "No windows are open in the allowed apps."
                                  : lines.joined(separator: "\n"))
        }
        guard let bundle = action.app else { throw Refusal(message: "No app was named.") }
        guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: bundle).first else {
            throw Refusal(message: "\(bundle) isn't running.")
        }
        switch action.tool {
        case "screenshot":
            return ComputerResult(actionId: id, ok: true, text: "Front window of \(app.localizedName ?? bundle), 1 pixel = 1 point.",
                                  png: try await screenshot(bundle))
        case "click", "scroll":
            try needAccessibility()
            guard let window = windows(of: bundle).first else { throw Refusal(message: "\(bundle) has no window open.") }
            try await bringToFront(app)
            guard let front = windows(of: bundle).first,
                  let point = ComputerScope.point(x: action.x ?? -1, y: action.y ?? -1, in: front.bounds) else {
                throw Refusal(message: "That point is outside \(app.localizedName ?? bundle)'s front window "
                              + "(\(Int(window.bounds.width))×\(Int(window.bounds.height)) points).")
            }
            // The topmost window at the point must be the app's: a panel such as Spotlight's on top
            // of its window would otherwise take the click (security review).
            guard owner(at: point) == app.processIdentifier else {
                throw Refusal(message: "Something else is on top of \(app.localizedName ?? bundle) at that point.")
            }
            if action.tool == "click" { click(at: point, button: action.button ?? "left") } else { scroll(at: point, by: action.dy ?? 0) }
            return ComputerResult(actionId: id, ok: true, text: "\(action.tool) done")
        case "type_text":
            try needAccessibility()
            try await bringToFront(app)
            if IsSecureEventInputEnabled() {
                throw Refusal(message: "A password field has the keyboard (secure input is on); \(DisplayNames.agent(.neo)) can't type now.")
            }
            type(action.text ?? "", to: app.processIdentifier)
            return ComputerResult(actionId: id, ok: true, text: "typed \((action.text ?? "").count) characters")
        case "key":
            try needAccessibility()
            guard let combo = KeyCombo.parse(action.combo ?? "") else {
                throw Refusal(message: "That key isn't allowed: system shortcuts act outside the named apps.")
            }
            try await bringToFront(app)
            press(combo, to: app.processIdentifier)
            return ComputerResult(actionId: id, ok: true, text: "pressed \(action.combo ?? "")")
        default:
            throw Refusal(message: "Unknown action \(action.tool).")
        }
    }

    // MARK: - windows and screenshots

    struct Window { let id: CGWindowID; let title: String; let bounds: CGRect }

    /// The app's on-screen, normal-layer windows, front to back (global points, top-left origin).
    private func windows(of bundle: String) -> [Window] {
        let pids = Set(NSRunningApplication.runningApplications(withBundleIdentifier: bundle).map(\.processIdentifier))
        let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
            as? [[String: Any]] ?? []
        return info.compactMap { row in
            guard let pid = row[kCGWindowOwnerPID as String] as? pid_t, pids.contains(pid),
                  (row[kCGWindowLayer as String] as? Int) == 0,
                  let raw = row[kCGWindowBounds as String] as? NSDictionary,
                  let bounds = CGRect(dictionaryRepresentation: raw), bounds.width > 40, bounds.height > 40 else { return nil }
            return Window(id: row[kCGWindowNumber as String] as? CGWindowID ?? 0,
                          title: row[kCGWindowName as String] as? String ?? "", bounds: bounds)
        }
    }

    /// A PNG (base64) of the app's front window only, at one pixel per point.
    private func screenshot(_ bundle: String) async throws -> String {
        guard CGPreflightScreenCaptureAccess() else {
            CGRequestScreenCaptureAccess()
            throw Refusal(message: "Aura needs Screen Recording: System Settings → Privacy & Security → Screen Recording, "
                          + "then reopen Aura.")
        }
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        let front = windows(of: bundle).first  // the same window clicks are aimed at
        guard let window = content.windows.first(where: {
            $0.owningApplication?.bundleIdentifier == bundle && (front == nil || $0.windowID == front?.id)
                && $0.windowLayer == 0 && $0.frame.width > 40
        }) else { throw Refusal(message: "\(bundle) has no window on screen.") }
        let config = SCStreamConfiguration()
        config.width = Int(window.frame.width)
        config.height = Int(window.frame.height)
        config.showsCursor = false
        let image = try await SCScreenshotManager.captureImage(
            contentFilter: SCContentFilter(desktopIndependentWindow: window), configuration: config)
        let rep = NSBitmapImageRep(cgImage: image)
        guard let png = rep.representation(using: .png, properties: [:]) else { throw Refusal(message: "Couldn't encode the screenshot.") }
        return png.base64EncodedString()
    }

    // MARK: - input

    /// macOS's permission to post mouse and keyboard events. Asking shows macOS's own prompt, which
    /// opens the right pane in System Settings for this macOS version.
    private func needAccessibility() throws {
        guard CGPreflightPostEventAccess() else {
            CGRequestPostEventAccess()
            throw Refusal(message: "Aura needs permission to control the mouse and keyboard: System Settings → Privacy "
                          + "& Security → Device Control and Data Access (formerly Accessibility), "
                          + "then quit and reopen Aura. Choice 6's Open Settings button goes there.")
        }
    }

    /// Activates the app and checks it really is frontmost before any input (design R2).
    private func bringToFront(_ app: NSRunningApplication) async throws {
        if NSWorkspace.shared.frontmostApplication?.processIdentifier != app.processIdentifier {
            app.activate()
            for _ in 0..<20 where NSWorkspace.shared.frontmostApplication?.processIdentifier != app.processIdentifier {
                try await Task.sleep(for: .milliseconds(50))
            }
        }
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier else {
            throw Refusal(message: "\(app.localizedName ?? "The app") didn't come to the front, so nothing was done.")
        }
    }

    /// The process owning the topmost on-screen window at a global point (front-to-back window list).
    private func owner(at point: CGPoint) -> pid_t? {
        let info = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
            as? [[String: Any]] ?? []
        for row in info {
            guard let raw = row[kCGWindowBounds as String] as? NSDictionary,
                  let bounds = CGRect(dictionaryRepresentation: raw), bounds.contains(point),
                  (row[kCGWindowAlpha as String] as? Double ?? 1) > 0 else { continue }
            return row[kCGWindowOwnerPID as String] as? pid_t
        }
        return nil
    }

    private func click(at point: CGPoint, button: String) {
        let source = CGEventSource(stateID: .hidSystemState)
        let right = button == "right"
        let (down, up): (CGEventType, CGEventType) = right ? (.rightMouseDown, .rightMouseUp) : (.leftMouseDown, .leftMouseUp)
        let mouse: CGMouseButton = right ? .right : .left
        CGEvent(mouseEventSource: source, mouseType: .mouseMoved, mouseCursorPosition: point, mouseButton: mouse)?.post(tap: .cghidEventTap)
        for count in 1...(button == "double" ? 2 : 1) {
            for type in [down, up] {
                let event = CGEvent(mouseEventSource: source, mouseType: type, mouseCursorPosition: point, mouseButton: mouse)
                event?.setIntegerValueField(.mouseEventClickState, value: Int64(count))
                event?.post(tap: .cghidEventTap)
            }
        }
    }

    private func scroll(at point: CGPoint, by lines: Int) {
        let source = CGEventSource(stateID: .hidSystemState)
        CGEvent(mouseEventSource: source, mouseType: .mouseMoved, mouseCursorPosition: point, mouseButton: .left)?.post(tap: .cghidEventTap)
        CGEvent(scrollWheelEvent2Source: source, units: .line, wheelCount: 1, wheel1: Int32(-lines), wheel2: 0, wheel3: 0)?
            .post(tap: .cghidEventTap)
    }

    /// Keystrokes go to the app's process only, never the system-wide stream, so they can't reach
    /// Spotlight or trigger system shortcuts (security review).
    private func type(_ text: String, to pid: pid_t) {
        let source = CGEventSource(stateID: .hidSystemState)
        for chunk in Array(text.utf16).chunked(into: 16) {
            for isDown in [true, false] {
                let event = CGEvent(keyboardEventSource: source, virtualKey: 0, keyDown: isDown)
                event?.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: chunk)
                event?.postToPid(pid)
            }
        }
    }

    private func press(_ combo: KeyCombo, to pid: pid_t) {
        let source = CGEventSource(stateID: .hidSystemState)
        for isDown in [true, false] {
            let event = CGEvent(keyboardEventSource: source, virtualKey: CGKeyCode(combo.keyCode), keyDown: isDown)
            event?.flags = CGEventFlags(rawValue: combo.flags)
            event?.postToPid(pid)
        }
    }
}

private extension Array {
    func chunked(into size: Int) -> [[Element]] {
        stride(from: 0, to: count, by: size).map { Array(self[$0..<Swift.min($0 + size, count)]) }
    }
}
