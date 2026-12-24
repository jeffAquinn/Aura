import Foundation
import Observation

/// Permissions (Sprint 7, phase 1; permissions-design.md): the user's own setting for each of Aura's
/// capabilities. Off: the tool isn't loaded. Ask: a card before each call. Allowed: it runs. The
/// server decides what a row may be set to (a floor can never be Allowed) and sends the choices;
/// the page offers only those. GET and PUT /v1/permissions. Only the user changes a setting: Aura
/// has no tool for it, and a request made while Neo acts in the app is refused by the server.
public struct PermissionList: Decodable, Sendable, Equatable {
    public struct Row: Decodable, Sendable, Equatable, Identifiable {
        public let capability: String
        public var setting: String
        /// The Registry's default for this row: today's behaviour.
        public let usual: String
        /// What the user may choose, as the page orders them: off, ask, allowed.
        public let choices: [String]
        public let floor: String
        /// Why this row has fewer than three choices, in words; empty when it has all three.
        public let locked: String
        public let owner: String
        public var id: String { capability }

        enum CodingKeys: String, CodingKey {
            case capability, setting, usual = "default", choices, floor, locked, owner
        }

        public init(capability: String, setting: String, usual: String, choices: [String], floor: String = "none",
                    locked: String = "", owner: String = "core") {
            self.capability = capability
            self.setting = setting
            self.usual = usual
            self.choices = choices
            self.floor = floor
            self.locked = locked
            self.owner = owner
        }

        /// A choice is missing: the page shows a lock and the reason.
        public var isLocked: Bool { choices.count < 3 }
        /// Nothing to choose: a skill's row (the Workshop's), or the tool that finds the others.
        public var isFixed: Bool { choices.count <= 1 }
        public var isSkill: Bool { owner == "skill" }
        public var isChanged: Bool { setting != usual }
    }

    public struct Family: Decodable, Sendable, Equatable, Identifiable {
        public let family: String
        public let summary: String
        public var rows: [Row]
        public var id: String { family }

        public init(family: String, summary: String = "", rows: [Row] = []) {
            self.family = family
            self.summary = summary
            self.rows = rows
        }

        public var changedCount: Int { rows.filter(\.isChanged).count }
        /// Its rows belong to a connected account: the header links to Connections, where the account is set up.
        public var isAccount: Bool { rows.contains { $0.owner == "connection" } }
    }

    public struct Change: Decodable, Sendable, Equatable {
        public let capability: String
        public let old: String
        public let new: String
    }

    /// "ok"; "restored": the settings file couldn't be read and the last saved version is in use;
    /// "unreadable": no version could be read, so every row without a floor asks first.
    public var state: String = "ok"
    /// A security hold is active: a setting can be tightened, and nothing loosened until it is released.
    public var held: Bool = false
    public var note: String = ""
    public var families: [Family] = []
    /// After a change: what it changed.
    public var changed: [Change]? = nil

    public init(state: String = "ok", held: Bool = false, note: String = "", families: [Family] = [], changed: [Change]? = nil) {
        self.state = state
        self.held = held
        self.note = note
        self.families = families
        self.changed = changed
    }

    public var rows: [Row] { families.flatMap(\.rows) }
    public var changedCount: Int { families.reduce(0) { $0 + $1.changedCount } }

    public func row(_ capability: String) -> Row? { rows.first { $0.capability == capability } }

    /// The same list with one row's setting replaced (a preview of a change; the server's answer is what is shown).
    public func with(_ capability: String, set setting: String) -> PermissionList {
        var copy = self
        for f in copy.families.indices {
            for r in copy.families[f].rows.indices where copy.families[f].rows[r].capability == capability {
                copy.families[f].rows[r].setting = setting
            }
        }
        return copy
    }

    /// One line for Settings.
    public var summary: String {
        if state == "unreadable" {
            return "Your settings couldn't be read, so every capability without a card of its own asks first. Set them again."
        }
        let off = rows.filter { $0.setting == "off" && $0.isChanged }.count
        let asking = rows.filter { $0.setting == "ask" && $0.isChanged }.count
        var parts: [String] = []
        if off > 0 { parts.append("\(off) turned off") }
        if asking > 0 { parts.append("\(asking) \(asking == 1 ? "asks" : "ask") first by your setting") }
        let said = parts.isEmpty ? "Everything is at its default." : parts.joined(separator: ", ") + "."
        return state == "restored" ? "\(Self.restoredNote) \(said)" : said
    }

    public static let restoredNote = "Your settings file couldn't be read, so the last saved version is in use."

    public static func label(_ setting: String) -> String {
        switch setting {
        case "off": "Off"
        case "ask": "Ask"
        case "allowed": "Allowed"
        default: setting
        }
    }
}

/// One capability and the setting the user gives it.
public struct PermissionChange: Encodable, Sendable, Equatable {
    public let capability: String
    public let setting: String

    public init(capability: String, setting: String) {
        self.capability = capability
        self.setting = setting
    }
}

/// The Permissions page's state. A change is sent and the server's answer is shown: nothing is
/// assumed to have worked. A refusal shows the server's own words (a floor, a hold, a turn in flight).
@MainActor
@Observable
public final class PermissionStore {
    public internal(set) var list = PermissionList()
    public internal(set) var loaded = false
    public internal(set) var busy = false
    public internal(set) var error: String?
    /// The server as it is now, asked at each use: after a restart the page follows the new one (as
    /// the Connections store does).
    @ObservationIgnored private let transport: () -> (any AuraTransport)?

    public init(transport: @escaping () -> (any AuraTransport)? = { nil }) { self.transport = transport }

    public var isOffline: Bool { transport() == nil }

    public func load() async {
        guard let transport = transport() else { return }
        do {
            list = try await transport.permissions()
            loaded = true
            error = nil
        } catch {
            self.error = Self.words(error, else: "The permissions couldn't be loaded.")
        }
    }

    /// Give one capability a setting the row offers. Anything else is never sent.
    public func set(_ capability: String, to setting: String) async {
        guard let transport = transport(), let row = list.row(capability), row.choices.contains(setting),
              row.setting != setting, !row.isFixed
        else { return }
        await send { try await transport.changePermissions([PermissionChange(capability: capability, setting: setting)]) }
    }

    /// Back to the defaults for one family, or for everything (nil).
    public func reset(_ family: String?) async {
        guard let transport = transport() else { return }
        await send { try await transport.resetPermissions(family ?? "all") }
    }

    private func send(_ work: () async throws -> PermissionList) async {
        busy = true
        defer { busy = false }
        do {
            list = try await work()
            error = nil
        } catch {
            self.error = Self.words(error, else: "The setting couldn't be changed. Nothing was changed.")
        }
    }

    private static func words(_ error: Error, else fallback: String) -> String {
        if case AuraClientError.http(_, let message) = error, !message.isEmpty { return message }
        return fallback
    }
}
