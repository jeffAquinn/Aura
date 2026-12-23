import Foundation

// HOL Phase 5: Neo's computer use (Aura/docs/specs/phase5-neo-computer-use-design.md).
// The server owns the grant and checks every action first; Aura.app long-polls for checked actions,
// re-checks the scope itself (defence in depth), acts, and answers. This file is the testable half:
// the models, the key and point rules, and the loop. The macOS calls live in the app target.

/// Phase 5's grant for one HOL session, as the server reports it.
public struct HOLComputerGrant: Codable, Sendable, Equatable {
    public struct App: Codable, Sendable, Equatable, Hashable {
        public let bundleId: String
        public let name: String
        public init(bundleId: String, name: String) { self.bundleId = bundleId; self.name = name }
    }

    public var state: String
    public var apps: [App]
    public var actions: Int
    public var refused: Int
    public var excluded: [String]
    /// The grant came from the user's standing approval (2026-12-04): it lasts until they revoke it.
    public var standing: Bool?

    public var isStanding: Bool { standing == true }
    public var approvedLine: String { "Allowed until you revoke it: " + apps.map(\.name).joined(separator: ", ") }

    public init(state: String = "unavailable", apps: [App] = [], actions: Int = 0, refused: Int = 0,
                excluded: [String] = []) {
        self.state = state; self.apps = apps; self.actions = actions; self.refused = refused; self.excluded = excluded
    }

    /// The local capability record's state for the same server state (ChatView's capability log).
    public var capabilityState: HOLCapabilityState {
        switch state {
        case "requested": .requested
        case "approved": .approved
        case "revoked": .revoked
        default: .unavailable
        }
    }
}

/// One action the server has already checked against the grant.
public struct ComputerAction: Codable, Sendable, Equatable {
    public let actionId: String
    public let tool: String
    public var app: String?
    public var apps: [String]
    public var x: Int?
    public var y: Int?
    public var button: String?
    public var dy: Int?
    public var text: String?
    public var combo: String?

    public init(actionId: String, tool: String, app: String? = nil, apps: [String] = [], x: Int? = nil,
                y: Int? = nil, button: String? = nil, dy: Int? = nil, text: String? = nil, combo: String? = nil) {
        self.actionId = actionId; self.tool = tool; self.app = app; self.apps = apps; self.x = x; self.y = y
        self.button = button; self.dy = dy; self.text = text; self.combo = combo
    }
}

/// Aura.app's answer. `png` is a base64 PNG for a screenshot.
public struct ComputerResult: Codable, Sendable, Equatable {
    public let actionId: String
    public let ok: Bool
    public var error: String = ""
    public var text: String = ""
    public var png: String = ""

    public init(actionId: String, ok: Bool, error: String = "", text: String = "", png: String = "") {
        self.actionId = actionId; self.ok = ok; self.error = error; self.text = text; self.png = png
    }

    enum CodingKeys: String, CodingKey {
        case actionId = "action_id", ok, error, text, png
    }
}

/// A key or shortcut such as "cmd+s": the macOS virtual key code and modifier flags (CGEventFlags raw values).
public struct KeyCombo: Equatable, Sendable {
    public let keyCode: UInt16
    public let flags: UInt64

    public static let modifiers: [String: UInt64] = [
        "cmd": 0x0010_0000, "shift": 0x0002_0000, "ctrl": 0x0004_0000, "alt": 0x0008_0000,
    ]
    public static let keys: [String: UInt16] = [
        "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
        "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
        "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "return": 36,
        "enter": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
        ".": 47, "tab": 48, "space": 49, "`": 50, "delete": 51, "backspace": 51, "escape": 53, "esc": 53,
        "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109,
        "f11": 103, "f12": 111, "home": 115, "pageup": 116, "end": 119, "pagedown": 121, "left": 123,
        "right": 124, "down": 125, "up": 126,
    ]

    /// System-wide shortcuts that act outside the named app (Spotlight, the app switcher, Mission
    /// Control, screenshots, Force Quit, hiding): refused here too, as on the server (computer.py).
    public static let systemShortcuts: Set<String> = [
        "cmd+space", "ctrl+space", "cmd+alt+space", "cmd+tab", "cmd+shift+tab", "cmd+`", "cmd+shift+`",
        "cmd+alt+escape", "cmd+alt+esc", "cmd+shift+3", "cmd+shift+4", "cmd+shift+5", "cmd+shift+6", "ctrl+up",
        "ctrl+down", "ctrl+left", "ctrl+right", "cmd+ctrl+q", "cmd+ctrl+f", "cmd+h", "cmd+alt+h", "cmd+m", "cmd+alt+d",
    ]

    /// Parses "cmd+shift+s"; nil for anything else, system shortcuts and fn/F-keys included. The
    /// server allows the same set (computer.py KEY and SYSTEM_SHORTCUTS).
    public static func parse(_ combo: String) -> KeyCombo? {
        let normal = combo.lowercased().replacingOccurrences(of: " ", with: "").replacingOccurrences(of: "option", with: "alt")
        guard !systemShortcuts.contains(normal) else { return nil }
        let parts = normal.split(separator: "+", omittingEmptySubsequences: false)
        guard let last = parts.last, !last.isEmpty, parts.count <= 5, let code = keys[String(last)],
              !String(last).hasPrefix("f") || last.count == 1 else { return nil }
        var flags: UInt64 = 0
        for part in parts.dropLast() {
            guard let flag = modifiers[String(part)] else { return nil }
            flags |= flag
        }
        return KeyCombo(keyCode: code, flags: flags)
    }
}

/// The scope rule for clicks and scrolls: a point relative to the app's front window must fall inside it.
public enum ComputerScope {
    /// The global point (top-left origin, in points) for `x`,`y` inside `window`, or nil when outside it.
    public static func point(x: Int, y: Int, in window: CGRect) -> CGPoint? {
        guard x >= 0, y >= 0, CGFloat(x) < window.width, CGFloat(y) < window.height else { return nil }
        return CGPoint(x: window.minX + CGFloat(x), y: window.minY + CGFloat(y))
    }

    /// Whether the action names an app the server's grant listed (re-checked here before acting).
    public static func allows(_ action: ComputerAction) -> Bool {
        guard let app = action.app else { return action.tool == "list_windows" }
        return action.apps.contains(app)
    }
}

/// The server side of the loop: Phase 5's long-poll (AuraTransport provides it).
public protocol ComputerChannel: Sendable {
    /// The next action the server has checked, or nil after its long-poll ends with none.
    func nextComputerAction() async throws -> ComputerAction?
    func sendComputerResult(_ result: ComputerResult) async throws
}

/// What actually performs an action on this Mac (the app target's ComputerActuator; fakes in tests).
public protocol ComputerPerforming: Sendable {
    func perform(_ action: ComputerAction) async -> ComputerResult
}

/// The ONE (2026-12-04, approved by Aura): whether the app is carrying out one of Neo's actions in
/// Aura itself. While it is, and for a moment after (a posted click lands a little later), every
/// request the app sends carries `X-Aura-Actor: neo`, and the server refuses those on Aura's core.
/// A click of the user's in that moment counts as Neo's: refused on the core, never accepted for him.
public final class NeoActing: @unchecked Sendable {
    public static let shared = NeoActing()
    public static let auraBundle = "local.aura.Aura"
    static let grace: TimeInterval = 1.5

    private let now: @Sendable () -> Date
    private let lock = NSLock()
    private var acting = 0
    private var until = Date.distantPast
    private var beforeActing: (@Sendable () async -> Void)?

    /// Run before each action of Neo's in Aura's own window is carried out (Security T6): the app
    /// takes the user's security cases off the screen first, so a screenshot of Aura never holds one.
    public var willAct: (@Sendable () async -> Void)? {
        get { lock.withLock { beforeActing } }
        set { lock.withLock { beforeActing = newValue } }
    }

    public init(now: @escaping @Sendable () -> Date = { Date() }) { self.now = now }

    public var isActive: Bool {
        lock.withLock { acting > 0 || now() < until }
    }

    func begin() { lock.withLock { acting += 1 } }

    func end() {
        lock.withLock {
            acting -= 1
            until = now().addingTimeInterval(Self.grace)
        }
    }

    /// Marks a request the app sends while Neo acts in Aura.
    public func mark(_ request: inout URLRequest) {
        if isActive { request.setValue("neo", forHTTPHeaderField: "X-Aura-Actor") }
    }
}

/// Long-polls the server for checked actions and answers each one. Runs while the app does.
public actor ComputerActionLoop {
    private let transport: @Sendable () -> (any ComputerChannel)?
    private let performer: any ComputerPerforming
    private let acting: NeoActing
    private var task: Task<Void, Never>?

    public init(transport: @escaping @Sendable () -> (any ComputerChannel)?, performer: any ComputerPerforming,
                acting: NeoActing = .shared) {
        self.transport = transport
        self.performer = performer
        self.acting = acting
    }

    private func perform(_ action: ComputerAction) async -> ComputerResult {
        guard action.app == NeoActing.auraBundle else { return await performer.perform(action) }
        acting.begin()
        defer { acting.end() }
        await acting.willAct?()
        return await performer.perform(action)
    }

    public func start() {
        guard task == nil else { return }
        task = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                if await !self.step() { try? await Task.sleep(for: .seconds(2)) }
            }
        }
    }

    public func stop() {
        task?.cancel()
        task = nil
    }

    /// One poll: perform and answer the next action. Returns false when the server couldn't be reached.
    @discardableResult
    public func step() async -> Bool {
        guard let transport = transport() else { return false }
        do {
            guard let action = try await transport.nextComputerAction() else { return true }
            let result = ComputerScope.allows(action)
                ? await perform(action)
                : ComputerResult(actionId: action.actionId, ok: false, error: "Aura.app refused: that app isn't in the grant.")
            try await transport.sendComputerResult(result)
            return true
        } catch {
            return false
        }
    }
}

/// Neo's belief levels (spec neo-belief-levels-design.md): how many of his own change decisions the
/// server accepts. The ONE asks the user twice.
public enum NeoBelief {
    public static var levels: [(key: String, label: String, detail: String)] { [
        ("low", DisplayNames.belief("low"), "Every decision is yours."),
        ("medium", DisplayNames.belief("medium"), "\(DisplayNames.agent(.neo)) may Allow minor reviewed changes (100 lines or fewer, new text files included, 16 KB of them in all; nothing deleted, binary, hidden, protected or run by tools by itself). Create may run twice as long by itself."),
        ("high", DisplayNames.belief("high"), "\(DisplayNames.agent(.neo)) may Allow any reviewed change that isn't major (over 200 lines, a deletion or a protected file). Create may run twice as long by itself."),
        ("the_one", DisplayNames.belief("the_one"), "\(DisplayNames.agent(.neo)) may Allow any reviewed change except protected files, once a second model's goals review passes, and may use the Aura app and approve its cards, except Aura's core. Create may run twice as long by itself. Push stays yours."),
    ] }

    /// The user's warning for any level above Low (2026-12-04, approved by Aura).
    public static func warning(_ level: String) -> String? {
        guard level != "low" else { return nil }
        return "Higher Belief gives \(DisplayNames.agent(.neo)) more access. Use only accounts with no sensitive information: no bank "
            + "accounts or payment cards, no personal information, no Social Security number. If \(DisplayNames.agent(.neo)) does damage, "
            + "restore the save point or the original root folder. If any funds or identity are lost, remove Aura "
            + "and reinstall macOS."
    }

    public static func needsConfirmation(_ level: String) -> Bool { level == "the_one" }

    public static func label(_ level: String) -> String { levels.first { $0.key == level }?.label ?? "Low" }

    /// The session card's short form (HOL Choices).
    public static func summary(_ level: String) -> String {
        switch level {
        case "medium": "\(DisplayNames.agent(.neo)) may approve minor reviewed changes"
        case "high": "\(DisplayNames.agent(.neo)) may approve reviewed changes that aren't major"
        case "the_one": "\(DisplayNames.agent(.neo)) may approve any reviewed change after a goals review"
        default: "every decision is yours"
        }
    }
}
