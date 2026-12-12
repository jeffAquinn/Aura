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

    /// The user, 2026-12-12: Docker's build cache sits in the same menu, showing its whole size and
    /// how much of it clearing frees.
    @Test func dockersBuildCacheShowsItsWholeSizeAndWhatClearingFrees() throws {
        let json = #"{"caches": [{"id": "docker", "label": "Docker build cache", "detail": "d", "bytes": 512500000, "files": 0, "total": 2381000000}], "total": 512500000}"#
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        let docker = try #require(try d.decode(DiskCaches.self, from: Data(json.utf8)).caches.first)
        #expect(docker.total == 2_381_000_000)
        #expect(docker.menuLabel
                == "Clear Docker build cache (\(DiskCaches.size(512_500_000)) unused of \(DiskCaches.size(2_381_000_000)))")
        let model = DiskCacheInfo(id: "omlx", label: "oMLX prompt cache", bytes: 5_000)
        #expect(model.total == nil && model.menuLabel == "Clear oMLX prompt cache (\(DiskCaches.size(5_000)))")
    }
}
