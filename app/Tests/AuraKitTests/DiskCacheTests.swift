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

    // ── disk-cleanup.md T3 (the user, 2026-12-15): every clear is confirmed first, Cancel the default. ──

    @Test func theNewEntriesCarryTheirItemsAndTheListing() throws {
        let json = #"{"caches": [{"id": "tmp", "label": "Old test runs and Aura scratch", "detail": "d", "bytes": 9000, "files": 2, "items": [{"path": "/private/tmp/aura-old", "bytes": 8000}, {"path": "/private/tmp/aura-log", "bytes": 1000}]}], "total": 9000, "kept": 1, "listing": "abc123"}"#
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        let caches = try d.decode(DiskCaches.self, from: Data(json.utf8))
        let tmp = try #require(caches.caches.first)
        #expect(tmp.items.map(\.path) == ["/private/tmp/aura-old", "/private/tmp/aura-log"] && tmp.canClear)
        #expect(caches.kept == 1 && caches.listing == "abc123")
        let empty = DiskCacheInfo(id: "omlx", label: "oMLX prompt cache", bytes: 0)
        #expect(!empty.canClear && empty.items.isEmpty)
    }

    @Test func theConfirmationListsWhatGoesWithItsSizeAndTheSafetyRule() {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let tmp = DiskCacheInfo(id: "tmp", label: "Old test runs and Aura scratch", bytes: 9_000, files: 2,
                                items: [DiskCacheItem(path: "/private/tmp/aura-old", bytes: 8_000),
                                        DiskCacheItem(path: home + "/Library/x", bytes: 1_000)])
        let ask = DiskCleanupConfirmation(caches: [tmp])
        #expect(ask.title == "Clear \(DiskCaches.size(9_000))?")
        #expect(ask.message.contains("Old test runs and Aura scratch: \(DiskCaches.size(9_000)), 2 items"))
        #expect(ask.message.contains("/private/tmp/aura-old (\(DiskCaches.size(8_000)))"))
        #expect(ask.message.contains("~/Library/x"))
        #expect(ask.message.contains("Anything in use or changed in the last day is kept."))
        #expect(ask.message.contains("Your models stay."))
        let one = DiskCleanupConfirmation(caches: [DiskCacheInfo(id: "omlx", label: "oMLX prompt cache", bytes: 5_000)])
        #expect(one.title == "Clear \(DiskCaches.size(5_000))?" && !one.message.contains("last day"))
    }

    @Test func pickingAnEntryOnlyAsksAndCancelClearsNothing() async {
        let fake = FakeTransport()
        fake.cacheState = DiskCaches(caches: [DiskCacheInfo(id: "tmp", label: "Old test runs and Aura scratch", bytes: 9_000)],
                                     total: 9_000, listing: "shown-listing")
        let store = ChatStore()
        store.transport = fake
        await store.refreshDiskCaches()
        store.askToClear(["tmp", "nonsense"])
        #expect(store.pendingClear?.caches.map(\.id) == ["tmp"] && fake.clearedCaches.isEmpty)
        store.cancelClear()
        #expect(store.pendingClear == nil && fake.clearedCaches.isEmpty)
        store.askToClear(["nonsense"])
        #expect(store.pendingClear == nil)
        store.askToClear(["tmp"])
        await store.confirmClear()
        // The clear names the listing the dialog showed, so nothing else can be removed.
        #expect(fake.clearedCaches == [["tmp"]] && fake.clearedListings == ["shown-listing"] && store.pendingClear == nil)
    }

    @Test func aClearThatKeptSomethingSaysSo() async {
        let fake = FakeTransport()
        fake.cacheState = DiskCaches(caches: [DiskCacheInfo(id: "tmp", label: "Old test runs and Aura scratch", bytes: 9_000)],
                                     total: 9_000)
        fake.keptOnClear = 2
        let store = ChatStore()
        store.transport = fake
        await store.refreshDiskCaches()
        store.askToClear(["tmp"])
        await store.confirmClear()
        #expect(store.items.last?.text == "Cleared Old test runs and Aura scratch: freed \(DiskCaches.size(9_000)). "
                + "2 items were kept: they were in use or changed since the list was made. Your models stay.")
    }
}
