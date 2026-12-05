import Foundation
import Testing
@testable import AuraKit

/// The chat header's disk button (2026-12-04): the models' disk caches, their total on hover, and
/// clearing the ones the user picks.
@MainActor
struct DiskCacheTests {
    @Test func theServersListIsReadAndSizesReadLikeTheFinders() throws {
        let json = #"{"caches": [{"id": "omlx", "label": "oMLX prompt cache", "detail": "d", "bytes": 12300000000, "files": 300, "limit": "20GB"}], "total": 12300000000}"#
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        let caches = try d.decode(DiskCaches.self, from: Data(json.utf8))
        #expect(caches.caches.first?.limit == "20GB" && caches.total == 12_300_000_000)
        #expect(DiskCaches.size(12_300_000_000) == ByteCountFormatter.string(fromByteCount: 12_300_000_000, countStyle: .file))
    }

    @Test func clearingTheChosenCachesSaysWhatItFreed() async {
        let fake = FakeTransport()
        fake.cacheState = DiskCaches(caches: [DiskCacheInfo(id: "omlx", label: "oMLX prompt cache", bytes: 5_000),
                                             DiskCacheInfo(id: "huggingface", label: "Hugging Face download cache", bytes: 700)],
                                     total: 5_700)
        let store = ChatStore()
        store.transport = fake
        await store.refreshDiskCaches()
        #expect(store.diskCaches.total == 5_700)
        await store.clearDiskCaches(["omlx"])
        #expect(fake.clearedCaches == [["omlx"]] && store.diskCaches.total == 700)
        #expect(store.items.last?.text == "Cleared oMLX prompt cache: freed \(DiskCaches.size(5_000)). Your models stay.")
    }
}
