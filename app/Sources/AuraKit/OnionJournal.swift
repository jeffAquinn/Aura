import Foundation

/// The Onion of Understanding's saved journal: one JSON file in Aura's data folder, written only by
/// the Onion window. Aura reads a layer and interest names from it, never a note (src/aura/onion.py).
/// The page owns the format; this keeps the file whole.
public struct OnionJournal: Sendable {
    public enum Failure: Error, Equatable { case notAnObject, tooLarge }

    /// Far above what a person's notes reach, and low enough that a faulty page can't fill the disk.
    public static let maxBytes = 5_000_000

    /// No `json` on a first run, or when the file had to be moved aside: `movedAside` is then its new name.
    public struct Loaded: Equatable, Sendable {
        public var json: String?
        public var movedAside: String?
    }

    public let file: URL

    public init(file: URL = OnionJournal.defaultFile) { self.file = file }

    public static var defaultFile: URL {
        let root = ProcessInfo.processInfo.environment["AURA_DATA_DIR"].map {
            URL(fileURLWithPath: ($0 as NSString).expandingTildeInPath, isDirectory: true)
        } ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appending(path: "Aura", directoryHint: .isDirectory)
        return root.appending(path: "onion-journal.json")
    }

    /// The saved journal. A file that can't be read as a journal is moved
    /// aside, so the next save doesn't overwrite what may still be recovered by hand.
    public func load() throws -> Loaded {
        guard FileManager.default.fileExists(atPath: file.path) else { return Loaded() }
        let data = try Data(contentsOf: file)
        if Self.isObject(data), let text = String(data: data, encoding: .utf8) { return Loaded(json: text) }
        let aside = file.deletingLastPathComponent()
            .appending(path: "onion-journal.unreadable-\(UUID().uuidString.prefix(8)).json")
        try FileManager.default.moveItem(at: file, to: aside)
        return Loaded(movedAside: aside.lastPathComponent)
    }

    public func save(_ json: String) throws {
        let data = Data(json.utf8)
        guard data.count <= Self.maxBytes else { throw Failure.tooLarge }
        guard Self.isObject(data) else { throw Failure.notAnObject }
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try data.write(to: file, options: .atomic)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    }

    private static func isObject(_ data: Data) -> Bool {
        (try? JSONSerialization.jsonObject(with: data)) is [String: Any]
    }
}

/// A private inbox lets the page remain the only writer of progress, even while its window is closed.
/// A saved journal acknowledges the event IDs, so a crash before acknowledgement is safe to replay.
extension OnionJournal {
    public static let growthArrived = Notification.Name("Aura.OnionGrowthArrived")

    private var inbox: OnionJournal { OnionJournal(file: file.appendingPathExtension("inbox")) }

    @MainActor public func pendingGrowth() throws -> [[String: String]] {
        guard FileManager.default.fileExists(atPath: inbox.file.path) else { return [] }
        return try JSONDecoder().decode([String: [[String: String]]].self, from: Data(contentsOf: inbox.file))["events"] ?? []
    }

    private func writeInbox(_ events: [[String: String]]) throws {
        let data = try JSONEncoder().encode(["events": events])
        try inbox.save(String(decoding: data, as: UTF8.self))
    }

    @MainActor public func acknowledgeGrowth(in saved: String) throws {
        let pending = try pendingGrowth()
        guard !pending.isEmpty, let state = try JSONSerialization.jsonObject(with: Data(saved.utf8)) as? [String: Any],
              let logs = state["logs"] as? [[String: Any]] else { return }
        let recorded = Set(logs.compactMap { $0["autoID"] as? String })
        let remaining = pending.filter { !recorded.contains($0["autoID"] ?? "") }
        if remaining.count != pending.count { try writeInbox(remaining) }
    }

    /// Only a first-person report of learning or completion, never a model claim or an entire transcript.
    struct Moment {
        let event: [String: String]
    }

    func moment(_ message: String, id: UUID) throws -> Moment? {
        guard message.count <= 2000 else { return nil }
        let text = message.replacingOccurrences(of: "’", with: "'")
        let sensitive = #"(?i)https?://|@|password|secret|api[ _-]?key|token|passphrase|\d{7,}"#
        guard !text.contains("```"), text.range(of: sensitive, options: .regularExpression) == nil else { return nil }
        let report = /(?:^|[.!?\n])\s*(?:now |today |so )?(I(?:'ve| have)? (?:just |finally |now )?(learned|learnt|realized|realised|understand|figured out|built|finished|shipped|completed|created) ([^.!?\n]{3,240}))(?=[.!]|$)/.ignoresCase()
        let reports = text.matches(of: report)
        guard !reports.isEmpty,
              FileManager.default.fileExists(atPath: file.path),
              let state = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as? [String: Any],
              state["autoGrowth"] as? Bool != false,
              let interests = state["interests"] as? [String], let active = state["activeInterest"] as? String,
              interests.contains(active) else { return nil }
        let named = interests.filter { name in
            text.range(of: "(?i)(?<![\\p{L}\\d])" + NSRegularExpression.escapedPattern(for: name) + "(?![\\p{L}\\d])",
                       options: .regularExpression) != nil
        }
        guard named.count <= 1 else { return nil }
        let interest = named.first ?? active
        let profiles = state["profiles"] as? [String: [String: Any]]
        let layer = profiles?[interest.lowercased()]?["selectedLayer"] as? String
            ?? (interest == active ? state["selectedLayer"] as? String : nil) ?? "l1"
        let completion = ["built", "finished", "shipped", "completed", "created"]
        let project = reports.first { completion.contains($0.2.lowercased()) }
        let lesson = reports.first { !completion.contains($0.2.lowercased()) }
        let achievement = project.map { String($0.1) } ?? ""
        let learning = lesson.map { String($0.1) } ?? ""
        return Moment(event: [
            "autoID": id.uuidString, "interest": interest, "layer": layer == "core" ? "l3" : layer,
            "note": [achievement, learning].filter { !$0.isEmpty }.joined(separator: ". "),
            "project": project.map { String($0.3.prefix(140)) } ?? "",
            "accomplishment": achievement, "lesson": learning,
            "ts": ISO8601DateFormatter().string(from: Date())
        ])
    }

    @MainActor func enqueue(_ moment: Moment) throws {
        var pending = try pendingGrowth()
        guard !pending.contains(where: { $0["autoID"] == moment.event["autoID"] }) else { return }
        pending.append(moment.event)
        try writeInbox(pending)
        NotificationCenter.default.post(name: Self.growthArrived, object: file)
    }
}
