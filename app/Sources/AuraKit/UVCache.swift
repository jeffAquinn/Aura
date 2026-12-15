import Foundation

/// uv's cache, pruned only when Aura quits (disk-cleanup.md T5, the user, 2026-12-15).
///
/// `uv cache prune` waits while any uv process holds the cache, and Aura's server runs under
/// `uv run`, so pruning while Aura runs would hang. The disk menu has a toggle instead; at quit,
/// if it is on, the app asks (Quit Without Pruning is the default), stops its server, and only then
/// runs the prune. It never passes `--force`, so another uv process still at work isn't disturbed:
/// a prune that waits past its limit is stopped, and nothing is removed.
public enum UVCache {
    /// uv's size text ("5.4GiB", "512.0MiB", "0B"), in powers of 1024.
    public static func bytes(_ text: String) -> Int64? {
        let units: [(String, Double)] = [("TiB", 1_099_511_627_776), ("GiB", 1_073_741_824), ("MiB", 1_048_576),
                                         ("KiB", 1024), ("B", 1)]
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        for (unit, scale) in units where trimmed.hasSuffix(unit) {
            guard let value = Double(trimmed.dropLast(unit.count)) else { return nil }
            return Int64(value * scale)
        }
        return nil
    }

    /// The uv the app runs its server with, or nil if there is none.
    public static func locate() -> URL? { try? ServerManager.findUV() }

    /// The cache's size (`uv cache size --human`), or nil if uv couldn't say.
    public static func size(uv: URL) async -> Int64? {
        let result = await run(uv, ["cache", "size", "--human"], timeout: .seconds(5))  // the quit window waits on it
        guard result.status == 0, !result.timedOut else { return nil }
        return result.output.split(separator: "\n").last.flatMap { bytes(String($0)) }
    }

    /// Run `uv cache prune` (never `--force`), stopping it after `timeout`.
    public static func prune(uv: URL, timeout: Duration = .seconds(120)) async -> PruneResult {
        let result = await run(uv, ["cache", "prune"], timeout: timeout)
        return PruneResult(status: result.status, output: result.output, timedOut: result.timedOut)
    }

    public struct PruneResult: Sendable, Equatable {
        public let status: Int32
        public let output: String
        public let timedOut: Bool

        /// One line for the app log and the notification.
        public var summary: String {
            if timedOut {
                // Still waiting for the lock (uv's last words) means it never began; otherwise it was
                // stopped partway, and some unused entries may already be gone (code review, 2026-12-15).
                let last = output.split(separator: "\n").last(where: { !$0.trimmingCharacters(in: .whitespaces).isEmpty })
                if last?.contains("Cache is currently in-use") == true {
                    return "uv's cache wasn't pruned: another uv process was using it. Nothing was removed."
                }
                return "uv's cache prune was stopped after two minutes; some unused entries may already be gone."
            }
            guard status == 0 else {
                let why = output.split(separator: "\n").last.map(String.init) ?? "uv gave no reason"
                return "uv's cache wasn't pruned: \(why.prefix(200))"
            }
            if let range = output.range(of: #"Removed .*\(([0-9.]+[KMGT]?i?B)\)"#, options: .regularExpression) {
                let said = output[range]
                if let open = said.lastIndex(of: "("), let freed = bytes(String(said[said.index(after: open)...].dropLast())) {
                    return "uv's cache was pruned: freed \(DiskCaches.size(freed))."
                }
            }
            return "uv's cache was pruned: nothing was unused."
        }
    }

    /// The window shown at quit when the user ticked the prune.
    public struct QuitQuestion: Sendable, Equatable {
        public let cacheBytes: Int64?
        public let title = "Prune uv's cache before quitting?"
        public let pruneButton = "Prune and Quit"
        public let quitButton = "Quit Without Pruning"

        public init(cacheBytes: Int64?) {
            self.cacheBytes = cacheBytes
        }

        public var message: String {
            let size = cacheBytes.map { "uv's cache takes \(DiskCaches.size($0))." } ?? "uv's cache size couldn't be read."
            return size + " A prune removes only packages no project uses; installed environments stay. "
                + "Aura's server stops first, so the prune doesn't wait on Aura. A prune still running after "
                + "two minutes is stopped; if another uv process held the cache all that time, nothing is removed."
        }
    }

    // MARK: - running uv

    struct Run: Sendable {
        let status: Int32
        let output: String
        let timedOut: Bool
    }

    static func run(_ uv: URL, _ arguments: [String], timeout: Duration) async -> Run {
        let process = Process()
        process.executableURL = uv
        process.arguments = arguments
        process.environment = ServerManager.environment()
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        process.standardInput = FileHandle.nullDevice
        do {
            try process.run()
        } catch {
            return Run(status: -1, output: error.localizedDescription, timedOut: false)
        }
        let reading = Task.detached { pipe.fileHandleForReading.readDataToEndOfFile() }
        let deadline = ContinuousClock.now + timeout
        var timedOut = false
        while process.isRunning {
            if ContinuousClock.now >= deadline {
                timedOut = true
                process.terminate()
                break
            }
            try? await Task.sleep(for: .milliseconds(50))
        }
        process.waitUntilExit()
        let output = String(decoding: await reading.value, as: UTF8.self)
        return Run(status: process.terminationStatus, output: output, timedOut: timedOut)
    }
}
