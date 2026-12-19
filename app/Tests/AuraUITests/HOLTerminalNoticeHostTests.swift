import AppKit
@testable import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

/// S6 release gate, 2026-12-11: with a kept journal the built app's HOL Terminal drew only its
/// background. This hosts the whole terminal view in a window, as the app does, with and without one.
@MainActor
struct HOLTerminalNoticeHostTests {
    private final class Wire: AuraTransport, @unchecked Sendable {
        func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
        func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
        func newConversation() async throws {}
        func warmup() async throws {}
        func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
        // P8: a session whose plan the user approved
        func hol() async throws -> HOLOverview {
            let none = ModelCatalog(roles: [:], roleLabels: [:], ollamaModels: [], anthropicModels: [], anthropicKeySet: false,
                                    codingEngine: "claude", sleepMode: SleepMode(model: ""), startupModelProblem: nil)
            return HOLOverview(snapshot: String(repeating: "a", count: 64), vaultProject: "/vault/Aura",
                               sessions: [HOLSession(name: "neo_session_protocol", purpose: "Review Aura.", runner: "codex", prompt: "")],
                               savepoints: [], defaults: HOLDefaults(model: ModelChoice(provider: "ollama", model: "gemma4:26b"), effort: "medium"),
                               catalog: none, notice: "")
        }
        func startHOL(_ name: String, request: HOLStart) async throws -> HOLRun {
            HOLRun(session: name, workingDirectory: "/vault/Aura", model: request.model, effort: request.effort, prompt: "Review",
                   output: [], engine: "codex", terminal: HOLTerminalState(id: "term-1", running: true, output: [], next: 0))
        }
        func sendHOLMessage(_ id: String, message: String, stagedPath: String?) async throws -> HOLMessageResult {
            var state = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                              budget: nil, threads: nil, agents: [], tasks: [], events: [])
            state.plan = NeoPlanState(state: "approved", digest: String(repeating: "a", count: 64), tickets: [], goalCheck: "c", expectedFailure: "e")
            state.plan?.canAbandon = true
            return HOLMessageResult(output: ["Done."], changes: [], neo: state)
        }
    }

    private func host(_ store: HOLStore, name: String) throws -> (texts: Int, size: CGSize) {
        let view = NSHostingView(rootView: HOLTerminalView(store: store, openWorkshop: {}))
        let window = NSWindow(contentRect: CGRect(x: 0, y: 0, width: 1280, height: 705),
                              styleMask: [.titled, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
        window.contentView = view
        view.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.5))
        view.layoutSubtreeIfNeeded()
        // Always two pixels to a point: the view's own bitmap follows the screen, and a count of lit pixels
        // that fits a Retina screen fails on an ordinary one (2026-12-17: 9,318 against 1,965).
        let rep = try #require(NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: Int(view.bounds.width) * 2, pixelsHigh: Int(view.bounds.height) * 2,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
        rep.size = view.bounds.size
        view.cacheDisplay(in: view.bounds, to: rep)
        try rep.representation(using: .png, properties: [:])?.write(to: SnapshotTests.outDir.appending(path: "\(name).png"))
        // Lit pixels: text and borders are bright, the background's rain is dim.
        var lit = 0
        for y in stride(from: 0, to: rep.pixelsHigh, by: 2) {
            for x in stride(from: 0, to: rep.pixelsWide, by: 2) {
                if let c = rep.colorAt(x: x, y: y), c.greenComponent > 0.7 { lit += 1 }
            }
        }
        return (lit, view.fittingSize)
    }

    @Test func theTerminalDrawsItsContentWithAndWithoutAKeptJournal() throws {
        let clean = HOLStore(transport: { Wire() })
        let before = try host(clean, name: "hol-terminal-clean")
        let kept = HOLStore(transport: { Wire() })
        kept.absorbSandbox(HOLSandboxState(installed: true, tool: false, keychainLink: true,
                                           journals: [.init(session: "h-5e600001", state: "uncertain",
                                                            reason: "the listing couldn't be read, so the sandbox can't be told from another",
                                                            name: "aura-h-5e600001",
                                                            report: "kept: the listing couldn't be read, so the sandbox can't be told from another",
                                                            job: "recovery-1", jobState: "done")]))
        let after = try host(kept, name: "hol-terminal-kept")
        print("HOST clean:", before, "kept:", after)
        // The notice adds text; it never takes the rest of the terminal away.
        #expect(before.texts > 2_000 && after.texts > before.texts)
    }

    /// P8: the terminal shows "Abandon goal" while an approved plan runs, and keeps drawing everything else.
    @Test func theTerminalShowsAbandonGoalForAnApprovedPlan() async throws {
        let store = HOLStore(transport: { Wire() })
        await store.refresh()
        await store.start(try #require(store.overview?.sessions.first))
        await store.sendMessage("go on")
        #expect(store.goalApproved && store.canAbandonGoal)
        let drawn = try host(store, name: "hol-terminal-abandon-goal")
        #expect(drawn.texts > 2_000)
    }

    /// Aura's P8 review, finding 1: with many files the question names every one. The list scrolls to the last.
    @Test func abandonGoalNamesEveryFile() throws {
        let files = (1...40).map { "_scratch/demo/file-\($0).py" }
        let goal = GoalToAbandon(digest: String(repeating: "a", count: 64), files: files, workspace: String(repeating: "b", count: 64))
        let view = NSHostingView(rootView: AbandonGoalSheet(goal: goal, keep: {}, abandon: {})
            .background(Color(white: 0.15)).environment(\.colorScheme, .dark))
        view.frame = CGRect(origin: .zero, size: view.fittingSize)
        let window = NSWindow(contentRect: view.frame, styleMask: [.titled], backing: .buffered, defer: false)
        window.contentView = view
        view.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.3))
        func scrollers(_ v: NSView) -> [NSScrollView] { ((v as? NSScrollView).map { [$0] } ?? []) + v.subviews.flatMap(scrollers) }
        let list = try #require(scrollers(view).first)
        let rows = try #require(list.documentView).frame.height
        #expect(view.frame.height < 480 && list.frame.height <= 220)  // the window stays small
        #expect(rows > CGFloat(files.count) * 14)  // and all forty rows are in the list, not the first eight
        let rep = try #require(view.bitmapImageRepForCachingDisplay(in: view.bounds))
        view.cacheDisplay(in: view.bounds, to: rep)
        try rep.representation(using: .png, properties: [:])?.write(to: SnapshotTests.outDir.appending(path: "hol-abandon-goal-question.png"))
    }
}
