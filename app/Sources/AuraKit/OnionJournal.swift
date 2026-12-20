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
