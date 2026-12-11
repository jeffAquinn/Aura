import AppKit
@testable import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

/// S6e (docker-sandboxes-s6.md, revision 3): the notice's view and the blueprint card's text are wired
/// to the store. Cases 24 to 27. What the user sees is the release gate's walkthrough, not this.
private final class NoticeTransport: AuraTransport, @unchecked Sendable {
    @MainActor var state = HOLSandboxState()
    @MainActor var posts: [String] = []
    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
    @MainActor func holSandbox(timeout: TimeInterval) async throws -> HOLSandboxState { state }
    @MainActor func checkHOLSandboxAgain(_ session: String) async throws -> String {
        posts.append(session)
        return "j1"
    }
}

@MainActor
struct HOLSandboxNoticeViewTests {
    private let session = "h-0000000c"

    private func kept(report: String = "kept: the removal couldn't be confirmed") -> HOLSandboxState {
        HOLSandboxState(installed: true, tool: true, keychainLink: true,
                        journals: [.init(session: session, state: "removing", reason: "the removal couldn't be confirmed",
                                         name: "aura-\(session)", report: report, at: "", job: "j0", jobState: "done")],
                        jobs: [.init(session: session, job: "j0", jobState: "done", report: report)])
    }

    private func cleaned() -> HOLSandboxState {
        HOLSandboxState(installed: true, tool: true, keychainLink: true, journals: [],
                        jobs: [.init(session: session, job: "j1", jobState: "done", report: "removed")])
    }

    private func settle() async { for _ in 0..<50 { await Task.yield() } }

    @Test func theTerminalHasANoticeForAJournalAndNoneForACleanState() async {
        let transport = NoticeTransport()
        let store = HOLStore(transport: { transport })
        await store.refreshSandbox()
        #expect(HOLTerminalView.sandboxNotice(for: store) == nil)
        transport.state = kept()
        await store.refreshSandbox()
        let view = HOLTerminalView.sandboxNotice(for: store)
        #expect(view?.notice.rows.map(\.control) == [.checkAgain(session: session, enabled: true)])
        #expect(view?.notice.rows.first?.report == "kept: the removal couldn't be confirmed")
    }

    @Test func theViewsActionsReachTheStore() async throws {
        let transport = NoticeTransport()
        let store = HOLStore(transport: { transport })
        transport.state = kept()
        await store.refreshSandbox()
        let view = try #require(HOLTerminalView.sandboxNotice(for: store))
        transport.state = cleaned()  // the check this press starts succeeds
        view.checkAgain(session)
        await settle()
        await store.sandboxWaits[session]?.value
        #expect(transport.posts == [session])
        let after = try #require(HOLTerminalView.sandboxNotice(for: store))
        #expect(after.notice.rows.map(\.control) == [.close(session: session)])
        after.close(session)
        #expect(HOLTerminalView.sandboxNotice(for: store) == nil)
    }

    @Test func theNoticeDrawsInEachOfItsConditions() throws {
        let link = HOLSandboxState(installed: true, tool: true, keychainLink: false)
        let cases: [(String, HOLSandboxState, [String: HOLSandboxCheck])] = [
            ("journal", kept(), [:]),
            ("checking", kept(), [session: .waiting(job: "j1")]),
            ("unanswered", kept(), [session: .failed(job: "j1", message: "Aura is offline. Please check your connection.")]),
            ("cleaned", cleaned(), [session: .cleaned(job: "j1", report: "removed")]),
            ("link", link, [:]),
        ]
        for (name, state, checks) in cases {
            let notice = HOLSandboxNotice.make(state: state, checks: checks)
            #expect(!notice.rows.isEmpty)
            let view = HOLSandboxNoticeView(notice: notice, checkAgain: { _ in }, close: { _ in })
                .frame(width: 520).background(.black)
            let renderer = ImageRenderer(content: view)
            renderer.scale = 2
            let image = try #require(renderer.cgImage, "\(name) did not render")
            #expect(image.width == 1040 && image.height > 40)
            let png = try #require(NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]))
            try png.write(to: SnapshotTests.outDir.appending(path: "hol-sandbox-notice-\(name).png"))
        }
    }

    @Test func theBlueprintCardSaysWhereSandboxCommandsRunOnlyWithTheToolOn() {
        let blueprint = NeoBlueprint(kind: "Fix", goal: "Fix the login test", tasks: ["Reproduce"], skills: [], proposedBy: "model")
        let on = ChatStore.PendingBlueprint(blueprint: blueprint, message: "Fix the login test", developer: "codex", sandboxTool: true)
        let off = ChatStore.PendingBlueprint(blueprint: blueprint, message: "Fix the login test", developer: "codex", sandboxTool: false)
        #expect(BlueprintCard.startText(on).contains(NeoSessionLaunchPrompt.sandboxSentence))
        #expect(BlueprintCard.startText(off) == NeoSessionLaunchPrompt.blueprintStart(sandbox: false))
        #expect(!BlueprintCard.startText(off).contains("microVM"))
    }
}
