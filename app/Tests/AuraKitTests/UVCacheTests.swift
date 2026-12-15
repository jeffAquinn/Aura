import Foundation
import Testing
@testable import AuraKit

/// disk-cleanup.md T5 (the user, 2026-12-15): uv's cache is pruned only at quit, after the user
/// confirms, and only once Aura's server has stopped.
@MainActor
struct UVCacheTests {
    @Test func uvSizesAreReadInPowersOf1024() {
        #expect(UVCache.bytes("5.4GiB") == Int64(5.4 * 1_073_741_824))
        #expect(UVCache.bytes("512.0MiB") == 536_870_912)
        #expect(UVCache.bytes("0B") == 0)
        #expect(UVCache.bytes("nonsense") == nil)
    }

    @Test func aPruneReportsWhatItFreedOrWhyNot() {
        let freed = UVCache.PruneResult(status: 0, output: "Pruning cache at: /Users/x/.cache/uv\nRemoved 1200 files (1.3GiB)\n",
                                        timedOut: false)
        #expect(freed.summary == "uv's cache was pruned: freed \(DiskCaches.size(Int64(1.3 * 1_073_741_824))).")
        let nothing = UVCache.PruneResult(status: 0, output: "No unused entries found\n", timedOut: false)
        #expect(nothing.summary == "uv's cache was pruned: nothing was unused.")
        let waited = UVCache.PruneResult(status: 15, output: "Cache is currently in-use, waiting for other uv processes to finish",
                                         timedOut: true)
        #expect(waited.summary == "uv's cache wasn't pruned: another uv process was using it. Nothing was removed.")
        // Stopped while deleting: it can't claim nothing was removed (code review, 2026-12-15).
        let slow = UVCache.PruneResult(status: 15, output: "Cache is currently in-use, waiting for other uv processes to finish\n"
                                       + "Pruning cache at: /Users/x/.cache/uv\n", timedOut: true)
        #expect(slow.summary == "uv's cache prune was stopped after two minutes; some unused entries may already be gone.")
        let failed = UVCache.PruneResult(status: 2, output: "error: permission denied\n", timedOut: false)
        #expect(failed.summary == "uv's cache wasn't pruned: error: permission denied")
    }

    @Test func theQuitWindowShowsTheSizeAndBothChoices() {
        let ask = UVCache.QuitQuestion(cacheBytes: 5_800_000_000)
        #expect(ask.title == "Prune uv's cache before quitting?")
        #expect(ask.message.contains("uv's cache takes \(DiskCaches.size(5_800_000_000))."))
        #expect(ask.message.contains("only packages no project uses"))
        #expect(ask.message.contains("Aura's server stops first"))
        #expect(ask.pruneButton == "Prune and Quit" && ask.quitButton == "Quit Without Pruning")
        #expect(UVCache.QuitQuestion(cacheBytes: nil).message.contains("uv's cache size couldn't be read."))
    }

    @Test func theQuitWindowShowsOnlyWhenTheUserTickedThePrune() {
        let store = ChatStore()
        #expect(!store.pruneUVOnQuit)  // off at every launch
        #expect(!store.asksAboutUVAtQuit)
        store.pruneUVOnQuit = true
        #expect(store.asksAboutUVAtQuit)
        store.pruneUVOnQuit = false
        #expect(!store.asksAboutUVAtQuit)
    }

    @Test func thePruneRunsTheRealCommandWithoutForce() async throws {
        let script = FileManager.default.temporaryDirectory.appending(path: "fake-uv-\(UUID().uuidString)")
        try "#!/bin/sh\necho \"$@\"\necho 'Removed 3 files (2.0MiB)'\n".write(to: script, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: script.path)
        defer { try? FileManager.default.removeItem(at: script) }
        let result = await UVCache.prune(uv: script, timeout: .seconds(10))
        #expect(result.output.hasPrefix("cache prune\n") && !result.output.contains("--force"))
        #expect(result.status == 0 && result.summary == "uv's cache was pruned: freed \(DiskCaches.size(2_097_152)).")
    }

    @Test func aPruneThatWaitsTooLongIsStopped() async throws {
        let script = FileManager.default.temporaryDirectory.appending(path: "slow-uv-\(UUID().uuidString)")
        try "#!/bin/sh\necho 'Cache is currently in-use, waiting for other uv processes to finish'\nexec sleep 30\n"
            .write(to: script, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: script.path)
        defer { try? FileManager.default.removeItem(at: script) }
        let started = Date()
        let result = await UVCache.prune(uv: script, timeout: .milliseconds(500))
        #expect(result.timedOut && Date().timeIntervalSince(started) < 10)
    }
}
