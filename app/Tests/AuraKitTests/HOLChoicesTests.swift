import Testing
@testable import AuraKit

/// The HOL Terminal's left pane as Choices (spec Aura/docs/specs/hol-choices-redesign-design.md,
/// approved by Aura 2026-12-03).
struct HOLChoicesTests {
    func choices(workflow: String? = "neo_session_protocol", engine: String? = "claude", problem: String? = nil,
                 source: String? = nil, belief: String = "low", computer: String = "unavailable",
                 apps: [String] = [], running: Bool = false, confirmed: Bool = true) -> HOLChoices {
        HOLChoices(HOLChoiceInput(workflow: workflow, workflows: 1, engine: engine,
                                  engineLabel: engine == "codex" ? "Codex" : engine == nil ? nil : "Claude Code",
                                  engineProblem: problem, source: source, belief: belief, computer: computer,
                                  computerApps: apps, running: running, goal: confirmed ? "Fix the login test" : "",
                                  blueprintKind: confirmed ? "Fix" : nil, blueprintConfirmed: confirmed))
    }

    @Test func theChoicesComeInTheOrderTheyDependOnEachOther() {
        let all = choices().choices
        #expect(all.map(\.number) == [1, 2, 3, 4, 5, 6])
        #expect(all.map(\.title) == ["Goal", "Create engine", "Source", "Crew", "Belief", "Computer use"])
        #expect(all.allSatisfy { !$0.tooltip.isEmpty && !$0.detail.isEmpty })
    }

    @Test func theFirstUnansweredChoiceOpensAndLaunchSaysWhatIsMissing() {
        let none = choices(engine: nil, confirmed: false)
        #expect(none.choice(.workflow).status == .needed && none.firstOpen == .workflow)
        #expect(none.launchBlocker == "Make Choice 2: pick the Create engine.")
        #expect(choices(workflow: nil).launchBlocker == "Choice 1: no approved session workflow is deployed and enabled.")
        let noEngine = choices(engine: nil)
        #expect(noEngine.firstOpen == .engine && noEngine.launchBlocker == "Make Choice 2: pick the Create engine.")
        let broken = choices(problem: "Docker isn't running.")
        #expect(broken.choice(.engine).status == .needed && broken.launchBlocker == "Choice 2: Docker isn't running.")
        let ready = choices()
        #expect(ready.launchBlocker == nil && ready.firstOpen == nil)
    }

    @Test func codexTurnsOffTheCrewAndComputerUseAndSaysWhy() {
        let codex = choices(engine: "codex", running: true)
        #expect(codex.choice(.crew).status == .unavailable("Needs Claude Code (Choice 2)."))
        #expect(codex.choice(.computer).status == .unavailable("Needs Claude Code (Choice 2)."))
        #expect(choices(engine: "claude").choice(.crew).status == .chosen)
        #expect(choices().choice(.computer).status == .later("Available once the session runs."))
    }

    @Test func workflowAndEngineLockOnceTheSessionRuns() {
        let running = choices(running: true)
        #expect(running.choice(.workflow).status == .locked && running.choice(.engine).status == .locked)
        #expect(running.choice(.source).status == .optional && running.choice(.belief).status == .chosen)
        #expect(running.choice(.computer).status == .optional)
        #expect(choices(computer: "approved", apps: ["Xcode"], running: true).choice(.computer).value == "Xcode")
        #expect(running.firstOpen == nil && running.launchBlocker == nil)
    }

    /// Code review (2026-12-03): a level needs a Neo to apply to, and a shell-only session says so.
    @Test func beliefNeedsAnEngineAndAShellOnlySessionSaysSo() {
        #expect(choices(engine: nil).choice(.belief).status == .unavailable("Needs the Create engine (Choice 2)."))
        let shell = choices(engine: nil, running: true)
        #expect(shell.summary[0] == "Create in the shell only, without an agent.")
        #expect(shell.choice(.workflow).value == "neo_session_protocol")
        #expect(shell.choice(.crew).status == .unavailable("The shell-only session has no Create agent."))
    }

    @Test func theSummaryMirrorsTheChoicesInPlainSentences() {
        let summary = choices(source: "docs.python.org (staged site)", belief: "medium").summary
        #expect(summary == [
            "A Fix blueprint on Claude Code, with the crew.",
            "Goal: Fix the login test",
            "Source: docs.python.org (staged site).",
            "Belief: Medium (Create may approve minor reviewed changes).",
            "Computer use: off until the session runs.",
            "Runs in a no-network Docker container.",
        ])
        let codex = choices(engine: "codex", running: true).summary
        #expect(codex[0] == "A Fix blueprint on Codex, without the crew.")
        #expect(codex[2] == "Source: none yet. You can stage one at any time.")
        #expect(codex[4] == "Computer use: not available on Codex.")
        #expect(choices(computer: "approved", apps: ["Xcode", "Notes"], running: true).summary[4]
                == "Computer use: Xcode, Notes.")
    }
}
