import Foundation

extension Process {
    /// Waits until this process has ended, at most `limit`, and says whether it has. For async code, instead of
    /// `waitUntilExit()`: called on another thread than the one that started the process, that can spin for
    /// good although the process is gone, and Aura could not quit (2026-12-16).
    func hasEnded(within limit: Duration) async -> Bool {
        let deadline = ContinuousClock.now + limit
        while isRunning, ContinuousClock.now < deadline {
            try? await Task.sleep(for: .milliseconds(50))
        }
        return !isRunning
    }

    /// Makes sure it ends: after `grace` it is killed, and first what it started, which would outlive it (the
    /// Aura server is a child of `uv run`, and uv can't pass on a kill). Its exit status, or nil when even that didn't end it.
    func endedOrKilled(after grace: Duration) async -> Int32? {
        if await !hasEnded(within: grace) {
            for child in children { kill(child, SIGKILL) }
            kill(processIdentifier, SIGKILL)
            guard await hasEnded(within: .seconds(2)) else { return nil }
        }
        return terminationStatus
    }

    /// The processes it started that still run.
    var children: [pid_t] {
        var found = [pid_t](repeating: 0, count: 64)
        let count = proc_listchildpids(processIdentifier, &found, Int32(found.count * MemoryLayout<pid_t>.size))
        return found.prefix(max(0, Int(count))).filter { $0 > 0 }
    }
}
