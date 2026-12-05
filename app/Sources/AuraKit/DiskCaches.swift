import Foundation

/// One local model runtime's disk cache (GET /v1/disk-caches): what it is, and how much it takes.
/// Clearing it removes cached files only, never a model.
public struct DiskCacheInfo: Decodable, Sendable, Equatable, Identifiable {
    public let id: String
    public let label: String
    public let detail: String
    public let bytes: Int64
    public let files: Int
    public var limit: String? = nil

    public init(id: String, label: String, detail: String = "", bytes: Int64, files: Int = 0, limit: String? = nil) {
        self.id = id
        self.label = label
        self.detail = detail
        self.bytes = bytes
        self.files = files
        self.limit = limit
    }
}

/// The caches and their total; after a clear, also what it freed.
public struct DiskCaches: Decodable, Sendable, Equatable {
    public let caches: [DiskCacheInfo]
    public let total: Int64
    public var freed: Int64? = nil

    public init(caches: [DiskCacheInfo], total: Int64, freed: Int64? = nil) {
        self.caches = caches
        self.total = total
        self.freed = freed
    }

    /// "12.3 GB", in the Finder's units.
    public static func size(_ bytes: Int64) -> String {
        ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }
}
