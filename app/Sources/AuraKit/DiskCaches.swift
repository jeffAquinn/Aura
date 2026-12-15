import Foundation

/// One item an entry would remove (disk-cleanup.md): shown in the confirmation, never sent back.
public struct DiskCacheItem: Decodable, Sendable, Equatable {
    public let path: String
    public let bytes: Int64

    public init(path: String, bytes: Int64) {
        self.path = path
        self.bytes = bytes
    }

    /// The path with the home folder as "~".
    public var shownPath: String {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return path == home || path.hasPrefix(home + "/") ? "~" + path.dropFirst(home.count) : path
    }

    /// The item's own name, shown under its folder in the confirmation.
    public var name: String { (path as NSString).lastPathComponent }

    /// The folder the item is in, with "~" for home, and shortened to "…/<last part>" when it is long
    /// (the confirmation is narrow: full /var/folders/... paths wrapped badly, live check 2026-12-15).
    public var shownFolder: String {
        let folder = DiskCacheItem(path: (path as NSString).deletingLastPathComponent, bytes: 0).shownPath
        return folder.count > 40 ? "…/" + (folder as NSString).lastPathComponent : folder
    }
}

/// One disk cache (GET /v1/disk-caches): what it is, and how much it takes. A model runtime's cache
/// clears its files, never a model. Docker's build cache (2026-12-12) also has a `total`: `bytes` is
/// the part no image uses, which clearing frees. Since 2026-12-15 (disk-cleanup.md) an entry may list
/// its largest `items`.
public struct DiskCacheInfo: Decodable, Sendable, Equatable, Identifiable {
    public let id: String
    public let label: String
    public let detail: String
    public let bytes: Int64
    public let files: Int
    public var limit: String? = nil
    public var total: Int64? = nil
    public var items: [DiskCacheItem] = []
    /// How many items the entry would remove (`items` lists the largest of them); `files` when not sent.
    public var itemCount: Int? = nil

    public init(id: String, label: String, detail: String = "", bytes: Int64, files: Int = 0, limit: String? = nil,
                total: Int64? = nil, items: [DiskCacheItem] = [],
                itemCount: Int? = nil) {
        self.id = id
        self.label = label
        self.detail = detail
        self.bytes = bytes
        self.files = files
        self.limit = limit
        self.total = total
        self.items = items
        self.itemCount = itemCount
    }

    private enum CodingKeys: String, CodingKey { case id, label, detail, bytes, files, limit, total, items, itemCount }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        label = try c.decode(String.self, forKey: .label)
        detail = try c.decodeIfPresent(String.self, forKey: .detail) ?? ""
        bytes = try c.decode(Int64.self, forKey: .bytes)
        files = try c.decodeIfPresent(Int.self, forKey: .files) ?? 0
        limit = try c.decodeIfPresent(String.self, forKey: .limit)
        total = try c.decodeIfPresent(Int64.self, forKey: .total)
        items = try c.decodeIfPresent([DiskCacheItem].self, forKey: .items) ?? []
        itemCount = try c.decodeIfPresent(Int.self, forKey: .itemCount)
    }

    /// Whether the entry has anything to clear.
    public var canClear: Bool { bytes > 0 }

    /// The menu button: what clearing frees, and the whole size when only part of it can be cleared.
    public var menuLabel: String {
        guard let total else { return "Clear \(label) (\(DiskCaches.size(bytes)))" }
        return "Clear \(label) (\(DiskCaches.size(bytes)) unused of \(DiskCaches.size(total)))"
    }
}

/// The caches and their total, and the token of the /private/tmp listing they show (a clear sends it
/// back, and the server removes nothing that wasn't on it); after a clear, also what it freed, and how
/// many listed items the server kept because they changed or became busy since the list was made.
public struct DiskCaches: Decodable, Sendable, Equatable {
    public let caches: [DiskCacheInfo]
    public let total: Int64
    public var freed: Int64? = nil
    public var kept: Int? = nil
    public var listing: String? = nil

    public init(caches: [DiskCacheInfo], total: Int64, freed: Int64? = nil, kept: Int? = nil, listing: String? = nil) {
        self.caches = caches
        self.total = total
        self.freed = freed
        self.kept = kept
        self.listing = listing
    }

    /// "12.3 GB", in the Finder's units.
    public static func size(_ bytes: Int64) -> String {
        ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }
}

/// What the confirmation before a clear says (disk-cleanup.md, the user's choice of 2026-12-15): the
/// total, each entry with its size and its largest items, and the rules that keep work in progress
/// safe. Cancel is the dialog's default.
public struct DiskCleanupConfirmation: Sendable, Equatable {
    public let caches: [DiskCacheInfo]
    /// The listing these entries came from: only its items may be removed.
    public let listing: String?
    static let shownItems = 8
    static let tempIDs: Set<String> = ["tmp", "claude-temp"]

    public init(caches: [DiskCacheInfo], listing: String? = nil) {
        self.caches = caches
        self.listing = listing
    }

    public var ids: [String] { caches.map(\.id) }

    public var title: String {
        "Clear \(DiskCaches.size(caches.reduce(Int64(0)) { $0 + $1.bytes }))?"
    }

    public var message: String {
        var lines: [String] = []
        for cache in caches {
            let total = cache.itemCount ?? cache.files
            let count = cache.items.isEmpty ? "" : ", \(total) item\(total == 1 ? "" : "s")"
            lines.append("\(cache.label): \(DiskCaches.size(cache.bytes))\(count)")
            // Each folder is named once (in the order it first appears), then its items by name.
            let shown = Array(cache.items.prefix(Self.shownItems))
            var folders: [String] = []
            for item in shown where !folders.contains(item.shownFolder) { folders.append(item.shownFolder) }
            for folder in folders {
                lines.append("  In \(folder):")
                for item in shown where item.shownFolder == folder {
                    lines.append("    \(item.name) (\(DiskCaches.size(item.bytes)))")
                }
            }
            if !cache.items.isEmpty, total > min(cache.items.count, Self.shownItems) {
                lines.append("  and \(total - min(cache.items.count, Self.shownItems)) more")
            }
        }
        lines.append("")
        if caches.contains(where: { Self.tempIDs.contains($0.id) }) {
            lines.append("Anything in use or changed in the last day is kept.")
        }
        lines.append("Your models stay.")
        return lines.joined(separator: "\n")
    }
}
