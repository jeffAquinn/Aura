import Foundation
import Testing
@testable import AuraKit

private let catalog = ModelCatalog(roles: [:], roleLabels: [:], ollamaModels: ["gemma4:26b"], anthropicModels: [],
                                   anthropicKeySet: false, codingEngine: "claude", sleepMode: SleepMode(model: ""),
                                   startupModelProblem: nil)

private func overview(_ session: String = "neo_session_protocol", snapshot: String = String(repeating: "a", count: 64)) -> HOLOverview {
    HOLOverview(snapshot: snapshot, vaultProject: "/vault/Aura",
                sessions: [HOLSession(name: session, purpose: "Review Aura.", runner: "codex", prompt: "")],
                savepoints: [], defaults: HOLDefaults(model: ModelChoice(provider: "ollama", model: "gemma4:26b"), effort: "medium"),
                catalog: catalog, notice: "")
}

/// Shared with HOLBlueprintTests.
func holTestOverview(_ session: String = "neo_session_protocol") -> HOLOverview { overview(session) }

final class HOLMutableTransport: AuraTransport, @unchecked Sendable {
    var nextOverview: HOLOverview?
    var startError: Error?
    var starts: [HOLStart] = []
    var stopCalls = 0
    var messages: [String] = []

    init(nextOverview: HOLOverview?) { self.nextOverview = nextOverview }

    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.badServerResponse) }
    func hol() async throws -> HOLOverview {
        guard let nextOverview else { throw URLError(.cannotConnectToHost) }
        return nextOverview
    }
    func startHOL(_ name: String, request: HOLStart) async throws -> HOLRun {
        starts.append(request)
        if let startError { throw startError }
        return HOLRun(session: name, workingDirectory: "/vault/Aura", model: request.model, effort: request.effort,
                      prompt: "Review", output: [], engine: startEngine,
                      terminal: HOLTerminalState(id: "term-1", running: true, output: [], next: 0))
    }
    var startEngine: String? = "codex"
    // Choice 1 · Goal and Blueprint (HOLBlueprintTests)
    var proposal: NeoBlueprint?
    var proposals: [(goal: String, stagedPath: String?)] = []
    var addedSkills: [String] = []
    func proposeHOLBlueprint(goal: String, stagedPath: String?) async throws -> NeoBlueprint {
        proposals.append((goal, stagedPath))
        guard let proposal else { throw AuraClientError.badResponse }
        return proposal
    }
    var startupPrepares = 0
    func prepareStartupModel() async throws { startupPrepares += 1 }
    func holSkills() async throws -> [HOLSkillInfo] {
        [HOLSkillInfo(name: "diagnosing_bugs", purpose: "Diagnose a bug."), HOLSkillInfo(name: "unslop", purpose: "Tighten prose.")]
    }
    func addHOLSkill(_ id: String, name: String) async throws -> NeoOrchestrationState? {
        addedSkills.append(name)
        return nil
    }
    var beliefs: [String] = []
    var nextBeliefNeo: NeoOrchestrationState?
    func setHOLBelief(_ id: String, level: String) async throws -> HOLBeliefReply {
        beliefs.append(level)
        return HOLBeliefReply(belief: level, neo: nextBeliefNeo)
    }
    var computerMoves: [String] = []
    var refuseComputer: String?
    func moveHOLComputer(_ id: String, action: String, apps: [HOLComputerGrant.App]) async throws -> HOLComputerGrant {
        if let refuseComputer { throw AuraClientError.http(status: 409, message: refuseComputer) }
        computerMoves.append(action)
        return HOLComputerGrant(state: action == "request" ? "requested" : "unavailable")
    }
    func stopHOLTerminal(_ id: String) async throws -> HOLTerminalState {
        stopCalls += 1
        return HOLTerminalState(id: id, running: false, output: ["stopped"], next: 1)
    }
    var nextChanges: [HOLChange] = []
    var nextNeo: NeoOrchestrationState?
    var liveDecisions: [[Bool]] = []
    var holds: [String] = []
    var nextOutput: [String]?
    var failMessage: Error?
    func sendHOLMessage(_ id: String, message: String, stagedPath: String?) async throws -> HOLMessageResult {
        if let failMessage { throw failMessage }
        messages.append(message)
        return HOLMessageResult(output: nextOutput ?? ["Feedback received"], changes: nextChanges, neo: nextNeo)
    }
    var sentBack: [String] = []
    func sendBackHOLChanges(_ id: String) async throws -> HOLMessageResult {
        sentBack.append(id)
        return HOLMessageResult(output: ["1 flagged file change sent back to Create."], changes: nextChanges, neo: nextNeo)
    }
    var returned: [String] = []
    var refuseReturn: Error?
    func returnHOLTicket(_ id: String) async throws -> HOLMessageResult {
        if let refuseReturn { throw refuseReturn }
        returned.append(id)
        return HOLMessageResult(output: ["T-1 goes back to Implement on Agent Jones's BLOCK."], changes: nextChanges, neo: nextNeo)
    }
    var abandoned: [GoalToAbandon] = []
    var refuseAbandon: Error?
    var filesToAbandon: [String] = []
    var polledPlan: NeoPlanState?
    var planAnswers: [String] = []
    func decideBoundPlan(_ id: String, digest: String, approve: Bool, ack: String, needs: String) async throws -> HOLMessageResult {
        planAnswers.append("\(approve) \(needs)")
        return HOLMessageResult(output: [], changes: [], neo: nextNeo)
    }
    func decideHOLPlan(_ id: String, digest: String, approve: Bool) async throws -> HOLMessageResult {
        try await decideBoundPlan(id, digest: digest, approve: approve, ack: "", needs: "")
    }
    func holPlan(_ id: String) async throws -> HOLPlanAnswer { HOLPlanAnswer(plan: polledPlan) }
    var testAnswers: [String] = []
    var refuseTest: String?
    func decideHOLAcceptance(_ id: String, digest: String, approve: Bool, note: String) async throws -> HOLMessageResult {
        if let refuseTest { throw AuraClientError.http(status: 409, message: refuseTest) }
        testAnswers.append("\(approve) \(digest.prefix(2)) \(note)")
        return HOLMessageResult(output: ["The user answered the test's card."], changes: nextChanges, neo: nextNeo)
    }
    var goalAnswers: [String] = []
    func answerHOLGoal(_ id: String, ack: String, answer: String) async throws -> HOLMessageResult {
        goalAnswers.append("\(answer) \(ack.prefix(2))")
        return HOLMessageResult(output: [], changes: [], neo: nextNeo)
    }
    func holGoalToAbandon(_ id: String) async throws -> GoalToAbandon {
        GoalToAbandon(digest: String(repeating: "a", count: 64), files: filesToAbandon, workspace: String(repeating: "b", count: 64))
    }
    func abandonHOLGoal(_ id: String, _ shown: GoalToAbandon) async throws -> HOLMessageResult {
        if let refuseAbandon { throw refuseAbandon }
        abandoned.append(shown)
        return HOLMessageResult(output: ["The user abandoned the goal."], changes: [], neo: nextNeo)
    }
    var refuseHold = false
    var loseHoldReply = false
    func holdHOLChanges(_ id: String) async throws -> HOLMessageResult {
        // The server refuses a Hold with a 409 and its reason; a lost reply is any other error.
        if refuseHold { throw AuraClientError.http(status: 409, message: "These files are already held for the next turn.") }
        if loseHoldReply { holds.append(id); throw AuraClientError.badResponse }
        holds.append(id)
        return HOLMessageResult(output: ["Held 1 file for Neo's next turn."], changes: nextChanges, neo: nextNeo)
    }
    var takesReason = true
    var holdAfterRefusal: Bool?
    var offline = false
    func decideHOLChanges(_ id: String, allowed: [Bool], seen: [String], override: String) async throws -> HOLMessageResult {
        if offline { throw AuraClientError.badResponse }
        if let waiting, seen != waiting.digests {
            throw AuraClientError.filesChanged(message: "These files changed", now: HOLMessageResult(output: [], changes: waiting))
        }
        if refuseUnreviewed && override.isEmpty && allowed.contains(true) {
            throw AuraClientError.shipRefused(message: "Not shipped: No ticket was planned in this session, so nothing was reviewed.", takesReason: takesReason,
                                              holdAllowed: holdAfterRefusal)
        }
        liveDecisions.append(allowed)
        seenFiles.append(seen)
        return HOLMessageResult(output: [], changes: [])
    }
    var keptDecisions: [(String, [Bool])] = []
    var seenFiles: [[String]] = []
    var waiting: [HOLChange]?  // what the server really holds, when a failed turn changed it
    var discarded: [String] = []
    var overrides: [String] = []
    var refuseUnreviewed = false
    func decideKeptHOL(_ id: String, allowed: [Bool], seen: [String], override: String) async throws -> HOLMessageResult {
        if offline { throw AuraClientError.badResponse }
        if refuseUnreviewed && override.isEmpty && allowed.contains(true) {
            throw AuraClientError.shipRefused(message: "Not shipped: No ticket was planned in this session, so nothing was reviewed.", takesReason: takesReason)
        }
        overrides.append(override)
        keptDecisions.append((id, allowed))
        seenFiles.append(seen)
        return HOLMessageResult(output: ["Updated 'Aura/answer.txt'"], changes: [])
    }
    func discardKeptHOL(_ id: String) async throws { discarded.append(id) }
    var remotes: [String] = []
    var pushes = 0
    var historyState = HOLHistory(initialized: true, commits: [.init(sha: "abc1234", subject: "neo: say hello", date: "")],
                                  count: 2, remote: nil, unpushed: 2)
    func holHistory() async throws -> HOLHistory { historyState }
    // S6 (HOLSandboxStateTests): nil fails the read.
    var sandboxState: HOLSandboxState?
    func holSandbox(timeout: TimeInterval) async throws -> HOLSandboxState {
        guard let sandboxState else { throw URLError(.cannotConnectToHost) }
        return sandboxState
    }
    func setHOLRemote(_ url: String) async throws -> HOLHistory {
        remotes.append(url)
        historyState = HOLHistory(initialized: true, commits: historyState.commits, count: 2, remote: url, unpushed: 2)
        return historyState
    }
    var check = HOLPushCheck(head: nil, commits: [], needsConfirmation: [])
    var confirmations: [[String]] = []
    func holHistoryCheck() async throws -> HOLPushCheck { check }
    func pushHOLHistory(confirm: [String]) async throws -> HOLHistory {
        confirmations.append(confirm)
        if !check.clear && confirm.sorted() != check.needsConfirmation.sorted() {
            throw AuraClientError.pushCheck(message: "Dozer's checks list 1 commit to confirm before pushing.", check: check)
        }
        pushes += 1
        historyState = HOLHistory(initialized: true, commits: historyState.commits, count: 2,
                                  remote: historyState.remote, unpushed: 0)
        return historyState
    }
}

private final class OutOfOrderHOLTransport: AuraTransport, @unchecked Sendable {
    let older: HOLOverview
    let newer: HOLOverview
    var holCalls = 0

    init(older: HOLOverview, newer: HOLOverview) {
        self.older = older
        self.newer = newer
    }

    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.badServerResponse) }
    func hol() async throws -> HOLOverview {
        holCalls += 1
        if holCalls == 1 {
            try await Task.sleep(nanoseconds: 50_000_000)
            return older
        }
        return newer
    }
}

private struct DenyApprovalGovernor: HOLSecurityGovernor {
    func validateHOLCapabilityTransition(from: HOLCapabilityState, to: HOLCapabilityState) -> HOLCapabilityDecision {
        if to == .approved { return .denied(reason: "Approval requires the later Governor authority.") }
        return HOLReadOnlySecurityGovernor().validateHOLCapabilityTransition(from: from, to: to)
    }
}

@MainActor
struct HOLStoreTests {
    @Test func neoAgentIdentityUsesStableDisplayAndAssetNames() {
        #expect(NeoAgentID.allCases.count == 11)
        #expect(NeoAgentID.agentSmith.assetName == "Agent_Smith")
        #expect(NeoAgentID.agentJones.assetName == "Agent_Jones")
        #expect(NeoAgentID.agentBrown.assetName == "Agent_Brown")
        #expect(NeoAgentID.matching("Neo") == .neo)
        #expect(NeoAgentID.matching("Agent Jones") == .agentJones)
        #expect(NeoAgentID.matching("unknown") == nil)
    }

    @Test func neoServerStateDecodesSnakeCaseIDFields() throws {
        let json = """
        {"event_type":"thread_created","task_id":"task-1","assigned_agent":"Neo","timestamp":"2026-11-30T00:00:00+00:00","details":"created","thread_id":"thread-1"}
        """
        let data = Data(json.utf8)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let event = try decoder.decode(NeoEvent.self, from: data)
        #expect(event.taskID == "task-1" && event.threadID == "thread-1")
        #expect(event.assignedAgent == "Neo")
    }

    @Test func neoSessionLaunchValidatesEngineAndFixedProjection() throws {
        let launch = try NeoSessionLaunch(engine: " Codex ")
        #expect(launch.engine == "codex")
        #expect(launch.holDiver == "Neo")
        #expect(launch.chatviewLead == "Trinity")
        #expect(launch.oracleLayer == "Aura")
        #expect(launch.singleRuntime)
        #expect(launch.decision == .pending)
        #expect(launch.withDecision(.launched).decision == .launched)

        do {
            _ = try NeoSessionLaunch(engine: "ollama")
            Issue.record("Unsupported engines must be rejected before HOL start.")
        } catch let error as NeoSessionLaunchError {
            #expect(error == .unsupportedEngine("ollama"))
        }
    }

    @Test func holStartKeepsWirePayloadCompatibleWithTypedNeoLaunch() throws {
        let launch = try NeoSessionLaunch(engine: "claude")
        let request = HOLStart(snapshot: "snapshot", model: ModelChoice(provider: "ollama", model: "qwen"),
                               effort: "medium", launch: launch)
        let data = try JSONEncoder().encode(request)
        let object = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
        #expect(object["engine"] as? String == "claude")
        #expect(object["neoLaunch"] == nil)
        #expect(request.neoLaunch == launch)
        #expect(object["belief"] == nil)  // the server's default, Low
        let chosen = try JSONEncoder().encode(HOLStart(snapshot: "snapshot", model: ModelChoice(provider: "ollama", model: "qwen"),
                                                       effort: nil, launch: launch, belief: "high"))
        #expect((try JSONSerialization.jsonObject(with: chosen) as? [String: Any])?["belief"] as? String == "high")
    }

    @Test func refreshPublishesOneAtomicSessionAndModelSnapshot() async {
        let expected = overview(snapshot: String(repeating: "b", count: 64))
        let store = HOLStore { HOLMutableTransport(nextOverview: expected) }

        await store.refresh()

        #expect(store.overview == expected && store.catalog == expected.catalog)
        #expect(store.selectedModel == expected.defaults.model && store.effort == "medium")
        #expect(store.selectedSession == expected.sessions[0].name)
        #expect(store.coherence == .complete && store.lastError == nil)
    }

    @Test func overviewDecodesTheVaultSnapshotAndKeptReviews() throws {
        let json = #"""
        {"snapshot": "\#(String(repeating: "a", count: 64))", "vault_project": "/vault/Aura", "sessions": [], "savepoints": [],
         "defaults": {"model": {"provider": "ollama", "model": "gemma4:26b"}, "effort": "medium"},
         "catalog": {"roles": {}, "role_labels": {}, "ollama_models": [], "anthropic_models": [], "anthropic_key_set": false,
                     "coding_engine": "claude", "sleep_mode": {"enabled": false, "model": ""}},
         "notice": "", "developers": [],
         "vault_snapshot": {"files": 412, "bytes": 20971520, "within_limits": true},
         "kept": [{"id": "h-1234abcd", "engine": "claude", "created": "2026-12-02T18:00:00+00:00",
                   "changes": [{"path": "Aura/answer.txt", "kind": "modify", "description": "change 'Aura/answer.txt'",
                                "added": 1, "removed": 1}]}]}
        """#
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let decoded = try decoder.decode(HOLOverview.self, from: Data(json.utf8))
        #expect(decoded.vaultSnapshot == HOLVaultSnapshot(files: 412, bytes: 20_971_520, withinLimits: true))
        #expect(decoded.kept?.first?.changes.first?.path == "Aura/answer.txt")
    }

    /// The server's plan view (hol_agent._plan_view), as it arrives: a key that didn't map would hide the card.
    @Test func thePlanCardsContentDecodesFromTheServersShape() throws {
        let json = """
        {"plan": {"state": "proposed", "digest": "\(String(repeating: "a", count: 64))", "problem": "",
          "tickets": [{"number": 0, "title": "Write the acceptance test", "scope": ["_scratch/wc/"], "check": "test -f t.py",
                       "size": "small", "stages": "Check first, Implement", "skills": ["acceptance_check"],
                       "handoff": "Goal: Write the acceptance test\\nCheck: test -f t.py"}],
          "goal_check": "cd _scratch/wc && python3 -m unittest -q", "expected_failure": "No such file or directory",
          "limits": {"turns": 0, "minutes": 0}, "estimate": null}}
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let plan = try #require(try decoder.decode(HOLPlanAnswer.self, from: Data(json.utf8)).plan)
        #expect(plan.canApprove && plan.goalCheck.hasPrefix("cd _scratch/wc") && plan.expectedFailure == "No such file or directory")
        #expect(plan.tickets.first?.handoff.contains("Check: test -f t.py") == true && plan.tickets.first?.skills == ["acceptance_check"])
        #expect(try decoder.decode(HOLPlanAnswer.self, from: Data(#"{"plan": null}"#.utf8)).plan == nil)
        let state = try decoder.decode(NeoOrchestrationState.self, from: Data("""
        {"dispatch_policy": "sequential", "human_approval_required": true, "mandate": "safe", "agents": [], "tasks": [],
         "events": [], "plan": {"state": "refused", "digest": "", "problem": "no Goal check", "tickets": [],
         "goal_check": "", "expected_failure": "", "limits": {"turns": 6, "minutes": 40}, "estimate": null}}
        """.utf8))
        #expect(state.plan?.state == "refused" && state.plan?.canApprove == false)
    }

    /// P7: the goal's budget and the estimate, as the server sends them, and what the card and the goal's row say.
    @Test func theGoalsBudgetAndEstimateAreSaidInWords() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        func plan(_ state: String, _ budget: String, _ estimate: String) throws -> NeoPlanState {
            try #require(try decoder.decode(HOLPlanAnswer.self, from: Data("""
            {"plan": {"state": "\(state)", "digest": "", "problem": "", "tickets": [], "goal_check": "true", "expected_failure": "e",
              "limits": {"turns": 3, "minutes": 20}, "budget": \(budget), "estimate": \(estimate)}}
            """.utf8)).plan)
        }
        let offered = try plan("proposed", #"{"turns": 10, "minutes": 40, "dollars": 2.0}"#,
                               #"{"minutes": [2, 9], "dollars": [0.58, 2.39], "runs": 100, "priced": true}"#)
        #expect(offered.limitsLine?.contains("10 Create turns, 40 minutes and $2.00") == true)
        #expect(offered.budget?.progress == nil)
        #expect(offered.estimateLine.contains("2–9 minutes and $0.58–$2.39.") && offered.estimateLine.contains("100 latest runs"))
        let codex = try plan("proposed", "null", #"{"minutes": [2, 2], "dollars": [0.35, 1.13], "runs": 64, "priced": false}"#)
        #expect(codex.estimateLine.contains("about 2 minutes") && codex.estimateLine.contains("reviewers alone"))
        #expect(try plan("proposed", "null", "null").estimateLine.hasPrefix("No estimate"))

        func running(_ usedUp: String) throws -> NeoPlanState.Budget? {
            try plan("approved", """
            {"turns": 10, "minutes": 40, "dollars": 2.0, "turns_spent": 4, "minutes_spent": 7, "dollars_spent": 0.5, "used_up": "\(usedUp)"}
            """, "null").budget
        }
        #expect(try running("")?.progress == "Budget used: 4 of 10 turns · 7 of 40 min · $0.50 of $2.00")
        let spent = try #require(try running("10 of 10 Create turns"))
        #expect(spent.isSpent && spent.progress?.hasPrefix("Budget spent") == true)
    }

    /// P12 (the user's decision 7): the plan card, like the Launch card, names the vendor of Trinity's model.
    @Test func thePlanCardAfterTheLaunchCardNamesWhereTrinitysModelRuns() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        func line(_ more: String) throws -> String? {
            try #require(try decoder.decode(HOLPlanAnswer.self, from: Data("""
            {"plan": {"state": "proposed", "digest": "", "problem": "", "tickets": [], "goal_check": "true", "expected_failure": "e"\(more)}}
            """.utf8)).plan).vendorLine
        }
        #expect(try line("") == nil && line(#", "planner": """#) == nil)  // nothing is claimed that isn't known
        let codex = try #require(try line(#", "planner": "codex", "adviser": {"provider": "anthropic", "model": "claude-opus-5-5", "vendor": "Anthropic"}"#))
        #expect(codex.contains("on Codex (OpenAI)") && codex.contains("claude-opus-5-5 (Anthropic)") && codex.contains("without a further message"))
        let local = try #require(try line(#", "planner": "claude", "adviser": {"provider": "omlx", "model": "gemma", "vendor": "this Mac"}"#))
        #expect(local.contains("Claude Code (Anthropic)") && local.contains("gemma and stay on this Mac"))
    }

    /// N2: what the plan needs is said on the card, and Approve waits for the server's check of it.
    @Test func approveWaitsForTheCheckOfWhatThePlanNeeds() throws {
        func plan(_ needs: String) throws -> NeoPlanState {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try #require(try decoder.decode(HOLPlanAnswer.self, from: Data("""
            {"plan": {"state": "proposed", "digest": "\(String(repeating: "a", count: 64))", "problem": "",
              "tickets": [{"number": 0, "title": "t", "scope": [], "check": "true", "size": "small", "stages": "", "skills": [],
                           "handoff": "Goal: t"}],
              "goal_check": "true", "expected_failure": "No such file", "needs": \(needs), "limits": {"turns": 0, "minutes": 0}}}
            """.utf8)).plan)
        }
        let checking = try plan(#"{"state": "checking", "packages": [], "present": []}"#)
        #expect(!checking.canApprove && checking.canDeny && checking.limitsLine?.contains("checking the packages") == true)
        let ready = try plan(#"{"state": "ready", "packages": [{"name": "openpyxl", "version": "3.1.5", "direct": true, "file": "f", "sha256": "ab", "licence": "MIT", "risk": "green", "findings": []}], "present": [], "ack": "\#(String(repeating: "c", count: 64))"}"#)
        #expect(ready.canApprove && ready.needs?.toAdd.first?.title == "openpyxl 3.1.5" && ready.limitsLine?.contains("one turn per message") == true)
        #expect(try plan(#"{"state": "ready", "packages": [], "present": ["numpy==2.4.6"]}"#).limitsLine?.contains("already") == true)
        let none = try plan("{}")
        #expect(none.canApprove && none.limitsLine?.contains("packages") == false)
    }

    @Test func launchCardDisclosesWhatLeavesThisMac() {
        let text = NeoSessionLaunchPrompt.message(vault: HOLVaultSnapshot(files: 412, bytes: 20_971_520, withinLimits: true))
        #expect(text.contains("412 files"))
        #expect(text.contains("Anthropic or OpenAI"))
        #expect(text.contains("allow each one"))
        // Security review (2026-12-03): a level chosen before launch is named, never contradicted.
        let high = NeoSessionLaunchPrompt.message(vault: nil, belief: "high")
        #expect(high.contains("or Create allows it within the High belief level you chose"))
        // P2 (Aura's ruling 7): the first build that sends the goal to Trinity's model unasked says where it goes.
        #expect(!text.contains("Trinity"))  // no planner known: nothing is claimed
        let codex = NeoSessionLaunchPrompt.message(vault: nil, planner: "codex")
        #expect(codex.contains("your goal goes to Trinity on Codex (OpenAI) for the plan"))
        #expect(NeoSessionLaunchPrompt.message(vault: nil, planner: "claude").contains("Trinity on Claude Code (Anthropic)"))
        // P11 (Aura's ruling 1): the card says that what Neo quotes from the workspace goes to the adviser's vendor.
        #expect(!text.contains("adviser"))  // a shell-only session has no Neo, so no adviser line
        let opus = NeoSessionLaunchPrompt.message(vault: nil, adviser: ModelChoice(provider: "anthropic", model: "claude-opus-5-5"), engine: true)
        #expect(opus.contains("Trinity's adviser (claude-opus-5-5)") && opus.contains("the check's output) go to Anthropic"))
        #expect(opus.contains("the file excerpts it quotes") && opus.contains("your goal, the plan's tickets"))
        #expect(opus.contains("Personal data is refused and secrets are masked first"))
        let gemma = NeoSessionLaunchPrompt.message(vault: nil, adviser: ModelChoice(provider: "omlx", model: "gemma-4-12B-it-4bit"), engine: true)
        #expect(gemma.contains("stay on this Mac") && !gemma.contains("Anthropic,"))
        #expect(NeoSessionLaunchPrompt.message(vault: nil, engine: true).contains("Create has no adviser this session"))
        let start = HOLStart(snapshot: "s", model: ModelChoice(provider: "omlx", model: "m"), effort: nil,
                             launch: try? NeoSessionLaunch(engine: "claude", decision: .launched),
                             adviser: ModelChoice(provider: "anthropic", model: "claude-opus-5-5"))
        let sent = String(data: (try? JSONEncoder().encode(start)) ?? Data(), encoding: .utf8) ?? ""
        #expect(sent.contains("\"adviser\":{") && sent.contains("claude-opus-5-5"))
        #expect(HOLStart(snapshot: "s", model: ModelChoice(provider: "omlx", model: "m"), effort: nil,
                         adviser: ModelChoice(provider: "anthropic", model: "x")).adviser == nil)  // no Neo, no adviser
        // A plan's handoffs are approved together: no Forward card for ticket 0 alone.
        #expect(NeoHandoff.extract(from: "<<NEO PLAN>>\n<<NEO HANDOFF>>\nGoal: a\n<<END NEO HANDOFF>>\n<<END NEO PLAN>>") == nil)
        #expect(NeoHandoff.extract(from: "<<NEO HANDOFF>>\nGoal: a\n<<END NEO HANDOFF>>") == "Goal: a")
        // create-full-cycle-design.md, step 3 (Aura's ruling): at The ONE the goal goes to Codex unasked.
        #expect(!high.contains("goals review"))
        let one = NeoSessionLaunchPrompt.message(vault: nil, belief: "the_one")
        #expect(one.contains("your goal and each change go to Codex (OpenAI) for the goals review"))
    }

    @Test func historyIsLoadedConnectedAndPushedOnlyWhenAsked() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        let store = HOLStore { transport }
        await store.refresh()
        #expect(store.history?.commits.first?.subject == "neo: say hello")
        #expect(transport.pushes == 0)

        #expect(await store.connectGitHub("  https://github.com/me/aura-vault  "))
        #expect(transport.remotes == ["https://github.com/me/aura-vault"])
        await store.pushHistory()
        #expect(transport.pushes == 1 && store.history?.unpushed == 0)
    }

    @Test func keptChangesAreDecidedOrDiscardedThroughTheServer() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        let store = HOLStore { transport }
        await store.decideKept("h-1234abcd", allowed: [true, false])
        await store.discardKept("h-5678efgh")
        #expect(transport.keptDecisions.first?.0 == "h-1234abcd")
        #expect(transport.keptDecisions.first?.1 == [true, false])
        #expect(transport.discarded == ["h-5678efgh"])
    }

    /// W8b: an Allow that isn't the reviewed revision is refused; the user's reason ships it.
    @Test func aRefusedAllowWaitsForTheUsersReasonThenShipsUnreviewed() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.refuseUnreviewed = true
        let store = HOLStore { transport }
        await store.decideKept("h-1234abcd", allowed: [true])
        #expect(transport.keptDecisions.isEmpty)
        #expect(store.shipRefusal?.target == .kept("h-1234abcd"))
        #expect(store.shipRefusal?.reason.contains("nothing was reviewed") == true)

        await store.shipUnreviewed(reason: "   ")  // an empty reason sends nothing
        #expect(transport.keptDecisions.isEmpty)
        await store.shipUnreviewed(reason: " a typo fix ")
        #expect(transport.overrides == ["a typo fix"])
        #expect(transport.keptDecisions.first?.1 == [true] && store.shipRefusal == nil)
    }

    /// Code review, 2026-12-20: a failed turn re-lists held files without telling the app, so every answer, even
    /// Deny, was refused. The refusal brings the files that wait, and the next answer is about those.
    @Test func anAnswerForOldFilesShowsTheNewOnesAndCanThenBeGiven() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        func change(_ digest: String) -> HOLChange {
            HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0, digest: digest)
        }
        transport.nextChanges = [change("old")]
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        transport.waiting = [change("new")]
        await store.decideChanges([true])
        #expect(transport.liveDecisions.isEmpty && store.pendingChanges.digests == ["new"] && store.lastError == "These files changed")
        await store.decideChanges([false])
        #expect(transport.liveDecisions == [[false]] && transport.seenFiles == [["new"]])
    }

    /// An answer names the files that were on its card, and so does the reason that ships them after a refusal.
    @Test func everyAnswerNamesTheFilesItWasFor() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        func change(_ digest: String) -> HOLChange {
            HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0, digest: digest)
        }
        #expect(change("one").id != change("two").id)  // a switch set for one content doesn't answer for the next
        transport.nextChanges = [change("one")]
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        transport.refuseUnreviewed = true
        await store.decideChanges([true], seen: ["one"])
        await store.shipUnreviewed(reason: "a typo fix")
        #expect(transport.seenFiles == [["one"]])
        await store.decideKept("h-1234abcd", allowed: [true], seen: ["two"])
        await store.shipUnreviewed(reason: "a typo fix")
        #expect(transport.seenFiles == [["one"], ["two"]])
        await store.sendMessage("change a again")
        _ = try? await store.decideChatChanges([false], seen: ["an older card"])
        #expect(transport.seenFiles.last == ["an older card"])
    }

    /// W8b (code review): a refusal names the files it was for. A new turn replaces the pending
    /// list, so the old refusal goes and "Ship unreviewed" can't send it against other files.
    @Test func aNewTurnDropsALiveRefusalSoItCantShipOtherFiles() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.refuseUnreviewed = true
        transport.nextChanges = [HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0)]
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        await store.decideChanges([true])
        #expect(store.shipRefusal?.target == .live)

        transport.nextChanges = [HOLChange(path: "Aura/b.txt", kind: "modify", description: "b", added: 1, removed: 0)]
        await store.sendMessage("now change b")
        #expect(store.shipRefusal == nil)
        await store.shipUnreviewed(reason: "a typo fix")
        #expect(transport.liveDecisions.isEmpty)
    }

    /// H7: Hold is offered only when the server allows it; it sends no Allow or Deny, the files stay
    /// pending, and every file still defaults to Deny.
    @Test func holdIsOfferedButDenyStaysTheDefault() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextChanges = [HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0)]
        var state = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                          budget: nil, threads: nil, agents: [], tasks: [], events: [])
        state.holdAllowed = false
        transport.nextNeo = state
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        #expect(!store.holdAvailable)
        await store.holdChanges()
        #expect(transport.holds.isEmpty)  // not offered, not sent

        state.holdAllowed = true
        transport.nextNeo = state
        await store.sendMessage("try again")
        #expect(store.holdAvailable)
        #expect(store.decisions([:]) == [false])  // nothing chosen: Deny
        await store.holdChanges()
        #expect(transport.holds == ["term-1"] && transport.liveDecisions.isEmpty)
        #expect(store.pendingChanges.map(\.path) == ["Aura/a.txt"])  // held, still listed
        #expect(store.changesHeld && !store.hasUndecidedChanges && !store.holdAvailable)

        // P5: at Low belief the next ticket waits for the user's own Hold on files Create already held.
        state.held = true
        state.holdAllowed = false
        transport.nextNeo = state
        await store.sendMessage("a turn that ends with the files held")
        #expect(!store.hasUndecidedChanges && !store.holdAvailable)
        state.holdAllowed = true
        transport.nextBeliefNeo = state
        #expect(await store.setBelief("low"))  // lowering the level while nothing runs brings the button (re-check)
        #expect(!store.hasUndecidedChanges && store.holdAvailable)
        state.holdAllowed = false
        transport.nextNeo = state
        await store.sendMessage("held by the user: the server offers no second Hold")
        #expect(!store.holdAvailable)

        // Code review: the point of Hold is that Neo's next turn can be sent.
        let sent = transport.messages.count
        _ = try? await store.sendChatMessage("build on it", engine: "codex")
        #expect(transport.messages.count == sent + 1)
        #expect(!store.changesHeld)  // the turn's result is a new pending list: decide or hold it again
    }

    /// P6: the card's answer names the files it showed, and a test that changed meanwhile isn't answered.
    @Test func acceptanceCardAnswersOnlyTheTestItShowed() async throws {
        let json = #"{"state":"approved","digest":"\#(String(repeating: "a", count: 64))","problem":"","tickets":[],"goal_check":"c","expected_failure":"e","can_abandon":true,"acceptance":{"state":"waiting","digest":"\#(String(repeating: "b", count: 64))","ticket":"T-1","title":"Write the test","check":"python3 -m unittest","files":[{"path":"Aura/test_wc.py","text":"assert wc() == 1","note":"","changed":false,"diff":""}],"problem":""}}"#
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let plan = try decoder.decode(NeoPlanState.self, from: Data(json.utf8))
        let test = try #require(plan.acceptance)
        #expect(test.canAnswer && !test.wasChanged && test.files.map(\.path) == ["Aura/test_wc.py"])
        let transport = HOLMutableTransport(nextOverview: overview())
        var state = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                          budget: nil, threads: nil, agents: [], tasks: [], events: [])
        state.plan = plan
        transport.nextNeo = state
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("go on")

        let other = AcceptanceTest(state: "waiting", digest: String(repeating: "c", count: 64), files: test.files)
        let stale = await store.decideAcceptance(other, approve: true, note: "")
        #expect(!stale && transport.testAnswers.isEmpty && store.planError?.contains("changed") == true)

        transport.refuseTest = "The test's files changed since the card was shown."
        let refused = await store.decideAcceptance(test, approve: true, note: "")
        #expect(!refused && store.planError == "The test's files changed since the card was shown." && !store.decidingPlan)

        transport.refuseTest = nil
        let denied = await store.decideAcceptance(test, approve: false, note: "Test the empty file.")
        #expect(denied && transport.testAnswers == ["false bb Test the empty file."] && store.planError == nil)
    }

    /// P8: the button is offered only while the server allows it, and it sends exactly what the user was shown.
    @Test func abandonGoalSendsWhatTheConfirmationShowed() async throws {
        let json = #"{"state":"approved","digest":"\#(String(repeating: "a", count: 64))","problem":"","tickets":[],"goal_check":"c","expected_failure":"e","can_abandon":true}"#
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let plan = try decoder.decode(NeoPlanState.self, from: Data(json.utf8))
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextChanges = [HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0)]
        var state = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                          budget: nil, threads: nil, agents: [], tasks: [], events: [])
        transport.nextNeo = state
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        #expect(!store.goalApproved && !store.canAbandonGoal)  // no approved plan: no button

        state.plan = plan
        state.plan?.canAbandon = false
        transport.nextNeo = state
        await store.sendMessage("go on")
        #expect(store.goalApproved && !store.canAbandonGoal)  // shown, but off while the server says no
        let notOffered = await store.goalToAbandon()
        #expect(notOffered == nil)

        state.plan = plan
        transport.nextNeo = state
        await store.sendMessage("go on")
        transport.filesToAbandon = ["Aura/a.txt", "Aura/left.txt"]  // the server's reading, not the app's own list
        let answer = await store.goalToAbandon()
        let shown = try #require(answer)
        #expect(shown.files == ["Aura/a.txt", "Aura/left.txt"] && shown.dropped.contains("2 unshipped file changes are dropped and can't be brought back"))

        transport.refuseAbandon = AuraClientError.http(status: 409, message: "The goal's files changed since you were asked.")
        let refused = await store.abandonGoal(shown)
        #expect(!refused && transport.abandoned.isEmpty && store.pendingChanges.count == 1 && store.lastError?.contains("files changed") == true)

        transport.refuseAbandon = URLError(.networkConnectionLost)  // the reply is lost: done or not?
        await store.abandonGoal(shown)
        transport.polledPlan = plan
        await store.refreshPlan()
        #expect(store.pendingChanges.count == 1)  // not done: the files still wait
        transport.polledPlan = nil
        await store.refreshPlan()
        #expect(store.pendingChanges.isEmpty && !store.goalApproved)  // done: the old card goes

        transport.refuseAbandon = nil
        await store.sendMessage("go on")
        state.plan = nil
        transport.nextNeo = state
        let abandoned = await store.abandonGoal(shown)
        #expect(abandoned && transport.abandoned == [shown] && shown.digest == plan.digest)  // the plan, every file, and their contents' hash
        #expect(transport.liveDecisions.isEmpty && store.pendingChanges.isEmpty && !store.goalApproved && store.lastError == nil)
    }

    /// The user, 2026-12-07: the card says in plain words what each file is and what is risky, and
    /// offers a way to remove the risk. Nothing is preselected: the switches change only on a press.
    @Test func theReviewCardCarriesServerFlagsAndNeverPreselects() async throws {
        let json = #"{"path":"a/run.sh","kind":"create","description":"create 'a/run.sh' (9 B, +1 lines):\n    │ +echo hi","added":1,"removed":0,"summary":"New file, 9 B, 1 line added. Outside the ticket's scope.","flags":["outside the ticket's scope"],"notes":["code that can be run"]}"#
        let flagged = try JSONDecoder().decode(HOLChange.self, from: Data(json.utf8))
        #expect(flagged.flagged && flagged.flags?.count == 1 && flagged.notes == ["code that can be run"])
        #expect(flagged.diffLines == ["    │ +echo hi"])
        let code = HOLChange(path: "a.py", kind: "create", description: "a", added: 1, removed: 0, summary: "New file.", flags: [], notes: ["code that can be run"])
        #expect(!code.flagged)  // a note is not a flag: the ticket's own script isn't sent back for being code
        let old = try JSONDecoder().decode(HOLChange.self, from: Data(#"{"path":"a.txt","kind":"modify","description":"a","added":1,"removed":0}"#.utf8))
        #expect(old.summary == nil && !old.flagged)  // an older server: the card falls back to the description

        let transport = HOLMutableTransport(nextOverview: overview())
        let plain = HOLChange(path: "Aura/a.txt", kind: "create", description: "a", added: 1, removed: 0, summary: "New file.", flags: [])
        transport.nextChanges = [plain, flagged]
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("Go")
        #expect(store.hasFlaggedChanges && store.decisions([:]) == [false, false])  // Deny until chosen
        #expect(store.decisions(store.unflaggedOnly()) == [true, false])
        transport.nextChanges = [plain]
        await store.sendBackFlagged()
        #expect(transport.sentBack.count == 1 && store.pendingChanges == [plain] && !store.hasFlaggedChanges)
        #expect(store.decisions([:]) == [false])  // what is left is still at Deny
    }

    /// N12: after a recheck that timed out the server's words name Hold, so the card offers it.
    @Test func aRefusedAllowOffersHoldWhenTheServerSaysItApplies() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextChanges = [HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0)]
        var state = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                          budget: nil, threads: nil, agents: [], tasks: [], events: [])
        state.holdAllowed = false
        transport.nextNeo = state
        transport.refuseUnreviewed = true
        transport.takesReason = false
        transport.holdAfterRefusal = true
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        #expect(!store.holdAvailable)
        await store.decideChanges([true])
        #expect(store.holdAvailable && store.shipRefusal?.takesReason == false)
        transport.holdAfterRefusal = nil  // an older server says nothing: the offer stays as it was
        await store.decideChanges([true])
        #expect(store.holdAvailable)
        transport.holdAfterRefusal = false
        await store.decideChanges([true])
        #expect(!store.holdAvailable)
    }

    @Test func aRefusedHoldStopsOfferingHold() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextChanges = [HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0)]
        var state = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                          budget: nil, threads: nil, agents: [], tasks: [], events: [])
        state.holdAllowed = true
        transport.nextNeo = state
        transport.refuseHold = true
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        await store.holdChanges()
        #expect(store.lastError != nil && !store.holdAvailable && store.hasUndecidedChanges)
    }

    /// The Hold now starts Create's turn, so its reply can be lost on the way (the Mac sleeps). The
    /// server recorded the Hold before the turn: the files are held, and Hold is not withdrawn.
    @Test func aHoldWhoseReplyIsLostLeavesTheFilesHeld() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextChanges = [HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0)]
        var state = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                          budget: nil, threads: nil, agents: [], tasks: [], events: [])
        state.holdAllowed = true
        transport.nextNeo = state
        transport.loseHoldReply = true
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        await store.holdChanges()
        #expect(store.lastError != nil && store.changesHeld && !store.hasUndecidedChanges)
        #expect(store.neo?.holdAllowed == true)  // not a refusal: the server's own state says what applies next
    }

    /// First live run at The ONE (2026-12-07): Hold was the only way to send a reviewer's BLOCK back,
    /// and it made the files the user's. Return to Create is its own action, offered only when the
    /// server says a BLOCK is waiting.
    @Test func returnToCreateIsOfferedOnABlockAndIsNotAHold() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextChanges = [HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0)]
        var state = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                          budget: nil, threads: nil, agents: [], tasks: [], events: [])
        transport.nextNeo = state
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        #expect(!store.returnAvailable)  // no BLOCK: no button
        await store.returnToCreate()
        #expect(transport.returned.isEmpty)

        state.returnAllowed = true
        transport.nextNeo = state
        await store.sendMessage("change a again")
        #expect(store.returnAvailable)
        state.returnAllowed = false
        transport.nextNeo = state
        await store.returnToCreate()
        #expect(transport.returned.count == 1 && transport.holds.isEmpty && !store.returnAvailable)
        #expect(store.decisions([:]) == [false])  // whatever is listed afterwards is still at Deny
    }

    /// Live run (2026-12-07): after a second goals-review BLOCK the server held the files and said
    /// "say what to change", but the app kept its message field disabled: it only knew its own Hold.
    @Test func filesTheServerHoldsDoNotBlockAMessage() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextChanges = [HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0)]
        var state = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                          budget: nil, threads: nil, agents: [], tasks: [], events: [])
        transport.nextNeo = state
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        #expect(store.hasUndecidedChanges)  // pending and not held: decide them first

        state.held = true
        transport.nextNeo = state
        await store.sendMessage("change a again")
        #expect(!store.hasUndecidedChanges && !store.changesHeld)  // held by the server, not by the user's Hold
        #expect(store.pendingChanges.map(\.path) == ["Aura/a.txt"] && store.decisions([:]) == [false])  // still listed, at Deny
        let sent = transport.messages.count
        _ = try? await store.sendChatMessage("keep every Run line", engine: "codex")
        #expect(transport.messages.count == sent + 1)
    }

    @Test func aRefusedReturnShowsTheServersReason() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextChanges = [HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0)]
        var state = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                          budget: nil, threads: nil, agents: [], tasks: [], events: [])
        state.returnAllowed = true
        transport.nextNeo = state
        transport.refuseReturn = AuraClientError.http(status: 409, message: "There is no reviewer's BLOCK to return to Neo.")
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        await store.returnToCreate()
        #expect(store.lastError == "There is no reviewer's BLOCK to return to Neo." && !store.returnAvailable)
        #expect(store.hasUndecidedChanges)  // the files are still listed, at Deny
    }

    /// Phase 5 bug (2026-12-03): a shell-only HOL session has no Neo, so the server refuses the
    /// grant. The app offered "Request computer use" anyway and showed the refusal at the bottom of
    /// the panel, so the click seemed to do nothing.
    @Test func computerUseNeedsANeoSessionAndSaysWhyInPhase5() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.startEngine = nil  // started as the shell only
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        #expect(store.terminal?.running == true && !store.computerAvailable)
        #expect(await store.moveComputer("request") == false)
        #expect(transport.computerMoves.isEmpty)  // nothing sent: there is no Neo to grant it to
        #expect(store.computerError?.contains("Claude Code or Codex") == true)

        transport.startEngine = "claude"
        transport.refuseComputer = "This HOL session has no selected connected assistant."
        let neo = HOLStore { transport }
        await neo.refresh()
        await neo.start(overview().sessions[0])
        #expect(neo.computerAvailable)
        #expect(await neo.moveComputer("request") == false)
        #expect(neo.computerError?.contains("no selected connected assistant") == true)  // shown in Phase 5
        transport.refuseComputer = nil
        #expect(await neo.moveComputer("request"))
        #expect(neo.computerError == nil && neo.computerGrant?.state == "requested")
    }

    /// Neo's belief levels (T6): the user's control sets the session's level on the server; The ONE
    /// asks twice; a new session starts at Low.
    @Test func beliefIsSetPerSessionAndTheOneAsksTwice() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        let store = HOLStore { transport }
        await store.refresh()
        // HOL Choices (Aura's ruling, 2026-12-03): chosen before launch, sent with the launch request.
        #expect(await store.setBelief("medium"))
        #expect(store.belief == "medium" && transport.beliefs.isEmpty)
        await store.start(overview().sessions[0])
        #expect(transport.starts.last?.belief == "medium")
        #expect(await store.setBelief("high"))
        #expect(store.belief == "high" && transport.beliefs == ["high"])
        #expect(NeoBelief.needsConfirmation("the_one") && !NeoBelief.needsConfirmation("high"))
        #expect(NeoBelief.levels.map(\.label) == ["Low", "Medium", "High", "Full Approval"])
        await store.stopTerminal()
        #expect(store.belief == "low")  // the level ends with the session
    }

    /// The user (2026-12-03): the HOL Terminal reads as a conversation with Neo. Your message, then
    /// Aura's notice, then Neo's reply with the steps he took folded under it.
    @Test func theTerminalFollowsNeoAsAConversation() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextOutput = ["Plan-only turn: no ticket is open. The workspace was read-only.",
                                "Neo → Agent Smith: Review the diff", "Neo: Signal green.", "Neo · Running: ls"]
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("Neo, reply signal green.")

        #expect(store.conversation.map(\.kind) == [.you, .aura, .neo])
        #expect(store.conversation[0].text == "Neo, reply signal green.")
        #expect(store.conversation[2].text == "Signal green.")
        #expect(store.conversation[2].steps == ["Neo → Agent Smith: Review the diff", "Neo · Running: ls"])

        transport.nextOutput = ["Neo → Agent Jones: Review"]  // steps with no reply (a failed turn) stay visible
        await store.sendMessage("Again.")
        #expect(store.conversation.last?.kind == .aura && store.conversation.last?.text == "Neo → Agent Jones: Review")
    }

    /// Code review (2026-12-03): crew reports and Neo's last step fold under his reply even when a
    /// check line follows it; a failed turn says so; a forwarded note shows what was forwarded; a
    /// new session starts with an empty conversation.
    @Test func theConversationKeepsNeosStepsTogetherAndShowsFailures() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextOutput = ["Neo → Agent Smith: Review", "Neo ← Agent Smith: VERDICT: PASS", "Neo: Done.",
                                "Neo · Running: pytest", "T1 check passed"]
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("Work.")
        #expect(store.conversation.map(\.kind) == [.you, .neo, .aura])
        #expect(store.conversation[1].steps == ["Neo → Agent Smith: Review", "Neo ← Agent Smith: VERDICT: PASS",
                                                "Neo · Running: pytest"])

        transport.nextOutput = ["Neo: Done.", "T1 check passed", "Neo · Running: pytest"]  // any order
        await store.sendMessage("Again.")
        #expect(store.conversation.last?.kind == .aura && store.conversation.last?.text == "T1 check passed")
        #expect(store.conversation[store.conversation.count - 2].steps == ["Neo · Running: pytest"])

        transport.nextOutput = ["Feedback received"]
        _ = await store.sendReviewFeedback(transcriptSnippet: "Neo said x", annotation: "check the tests")
        #expect(store.conversation.contains { $0.kind == .you && $0.text == "Forwarded feedback from ChatView: check the tests" })

        transport.failMessage = AuraClientError.http(status: 409, message: "Codex timed out before completing this message.")
        await store.sendMessage("Once more.")
        #expect(store.conversation.last?.kind == .aura)
        #expect(store.conversation.last?.text.contains("timed out") == true)

        transport.failMessage = nil
        await store.stopTerminal()
        await store.start(overview().sessions[0])
        #expect(store.conversation.isEmpty)
    }

    /// The user (2026-12-03): Neo's card names his engine, model and this session's permissions, as
    /// the server states them. Each reply keeps the card it was written under.
    @Test func neosRepliesCarryHisCard() async throws {
        let json = #"{"dispatch_policy":"sequential","human_approval_required":true,"mandate":"safe","agents":[],"tasks":[],"events":[],"lead":{"engine":"Claude Code","model":"claude-opus-5-5","permissions":["Read-only workspace (plan-only)","No computer use"]}}"#
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let state = try decoder.decode(NeoOrchestrationState.self, from: Data(json.utf8))
        #expect(state.lead == NeoLeadCard(engine: "Claude Code", model: "claude-opus-5-5",
                                          permissions: ["Read-only workspace (plan-only)", "No computer use"]))

        let transport = HOLMutableTransport(nextOverview: overview())
        transport.nextOutput = ["Neo: Signal green."]
        transport.nextNeo = state
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("Reply signal green.")
        #expect(store.conversation.last?.lead?.model == "claude-opus-5-5")
    }

    /// The user (2026-12-03): the Neo Protocol defaults are the neo_session_protocol workflow and
    /// Claude Code as Neo's engine.
    @Test func theDefaultsAreNeoSessionProtocolOnClaudeCode() async {
        var ready = overview()
        ready = HOLOverview(snapshot: ready.snapshot, vaultProject: ready.vaultProject,
                            sessions: [HOLSession(name: "aura_review", purpose: "Review.", runner: "codex", prompt: ""),
                                       HOLSession(name: "neo_session_protocol", purpose: "Neo.", runner: "codex", prompt: "")],
                            savepoints: [], defaults: ready.defaults, catalog: ready.catalog, notice: "")
        let store = HOLStore { HOLMutableTransport(nextOverview: ready) }
        await store.refresh()
        #expect(store.selectedSession == "neo_session_protocol")
        #expect(store.selectedEngine == "claude")
    }

    /// Codex chosen in ChatView launches Neo with the defaults: Neo on Claude Code, whatever Trinity
    /// runs on. The optional phases are offered once he is running.
    @Test func chatViewLaunchesNeoWithTheDefaults() async throws {
        let ready = overview()
        let transport = HOLMutableTransport(nextOverview: HOLOverview(
            snapshot: ready.snapshot, vaultProject: ready.vaultProject, sessions: ready.sessions, savepoints: [],
            defaults: ready.defaults, catalog: ready.catalog, notice: "",
            developers: [HOLEngine(name: "claude", label: "Claude Code", problem: nil),
                         HOLEngine(name: "codex", label: "Codex", problem: nil)]))
        transport.startEngine = "claude"
        let store = HOLStore { transport }
        store.selectedEngine = "codex"  // a choice left in the HOL Terminal doesn't override the default
        #expect(await store.setBelief("high"))  // nor does a belief level picked there (security review)
        let lines = try await store.launchForChatView()
        #expect(transport.starts.first?.engine == "claude" && transport.starts.first?.belief == nil)
        #expect(store.belief == "low")
        #expect(store.activeSession == "neo_session_protocol" && store.activeEngine == "claude")
        #expect(lines.contains { $0.contains("Choice 3") } && lines.contains { $0.contains("Choice 6") })
        #expect(transport.messages.isEmpty)  // the message itself goes to Trinity, not Neo
        #expect(try await store.launchForChatView().isEmpty)  // already running: nothing to launch
    }

    /// A launch from ChatView names each required phase that isn't ready, and starts nothing.
    @Test func chatViewNamesTheMissingPhases() async {
        let ready = overview("aura_review")
        let transport = HOLMutableTransport(nextOverview: HOLOverview(
            snapshot: ready.snapshot, vaultProject: ready.vaultProject, sessions: ready.sessions, savepoints: [],
            defaults: ready.defaults, catalog: ready.catalog, notice: "",
            developers: [HOLEngine(name: "claude", label: "Claude Code", problem: "Start Docker Desktop.")]))
        let store = HOLStore { transport }
        do {
            _ = try await store.launchForChatView()
            Issue.record("expected the launch to be refused")
        } catch let error as NeoLaunchIncomplete {
            #expect(error.missing.contains { $0.hasPrefix("Choice 1") && $0.contains("neo_session_protocol") })
            #expect(error.missing.contains { $0.hasPrefix("Docker container") && $0.contains("Start Docker Desktop.") })
            #expect(!error.missing.contains { $0.hasPrefix("Choice 2") })
        } catch {
            Issue.record("unexpected error \(error)")
        }
        #expect(transport.starts.isEmpty)

        transport.nextOverview = HOLOverview(
            snapshot: ready.snapshot, vaultProject: ready.vaultProject, sessions: overview().sessions, savepoints: [],
            defaults: ready.defaults, catalog: ready.catalog, notice: "",
            developers: [HOLEngine(name: "claude", label: "Claude Code", problem: "Sign in to Claude Code.")])
        await #expect(throws: NeoLaunchIncomplete(missing: ["Choice 2 · Create engine: Claude Code isn't ready. Sign in to Claude Code."])) {
            _ = try await store.launchForChatView()
        }
    }

    /// The user, 2026-12-18: no reason is asked for where none can help, and the server's words stay on screen.
    @Test func aRefusalNoReasonCanHelpStaysAndSendsNothing() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.refuseUnreviewed = true
        transport.takesReason = false
        let store = HOLStore { transport }
        await store.decideKept("h-1234abcd", allowed: [true])
        #expect(store.shipRefusal?.takesReason == false && store.shipRefusal?.reason.hasPrefix("Not shipped") == true)
        await store.shipUnreviewed(reason: "ship it anyway")
        #expect(transport.keptDecisions.isEmpty && transport.overrides.isEmpty)
    }

    /// A box left from an earlier Allow would ship that Allow's files, not the ones just chosen (code review).
    @Test func anAllowThatFailsAnotherWayDropsTheOlderRefusal() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.refuseUnreviewed = true
        transport.nextChanges = [HOLChange(path: "Aura/a.txt", kind: "modify", description: "a", added: 1, removed: 0)]
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])
        await store.sendMessage("change a")
        await store.decideChanges([true])
        #expect(store.shipRefusal?.target == .live)
        transport.offline = true
        await store.decideChanges([true])
        #expect(store.shipRefusal == nil && store.lastError != nil)
    }

    /// The refresh after a kept decision cleared its error, so a failed Ship looked like one that worked.
    @Test func aKeptAllowThatFailsSaysSoAfterTheRefresh() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        let store = HOLStore { transport }
        transport.offline = true
        await store.decideKept("h-1234abcd", allowed: [true])
        #expect(store.lastError != nil && store.overview != nil)
        transport.offline = false
        await store.decideKept("h-1234abcd", allowed: [true])
        #expect(store.lastError == nil)
    }

    @Test func cancellingARefusedAllowSendsNothing() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        transport.refuseUnreviewed = true
        let store = HOLStore { transport }
        await store.decideKept("h-1234abcd", allowed: [true])
        store.cancelShip()
        #expect(store.shipRefusal == nil && transport.keptDecisions.isEmpty)
    }

    /// W8b: Dozer's pre-push checks list commits that aren't reviewed; Push sends exactly that list.
    @Test func pushSendsTheConfirmedListFromDozersChecks() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        let listed = HOLPushCheck.Commit(commit: String(repeating: "a", count: 40), short: "aaaaaaa", subject: "neo: typo",
                                         status: "unreviewed", why: "shipped unreviewed: typo")
        transport.check = HOLPushCheck(head: listed.commit, commits: [listed], needsConfirmation: [listed.commit])
        let store = HOLStore { transport }
        await store.refresh()
        #expect(await store.connectGitHub("https://github.com/me/aura-vault"))

        #expect(await store.checkBeforePush())
        #expect(store.pushCheck?.listed == [listed])
        await store.pushHistory()
        #expect(transport.confirmations == [[listed.commit]] && transport.pushes == 1)
        #expect(store.pushCheck == nil)
    }

    @Test func aPushRefusedForANewListShowsTheNewList() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        let store = HOLStore { transport }
        await store.refresh()
        #expect(await store.connectGitHub("https://github.com/me/aura-vault"))
        #expect(await store.checkBeforePush())  // clear when the user looked
        let late = HOLPushCheck.Commit(commit: String(repeating: "b", count: 40), short: "bbbbbbb", subject: "made outside",
                                       status: "no_record", why: "not made by Aura's Allow (no Ship record)")
        transport.check = HOLPushCheck(head: late.commit, commits: [late], needsConfirmation: [late.commit])

        await store.pushHistory()
        #expect(transport.pushes == 0 && store.pushCheck?.listed == [late])
        #expect(store.lastError?.contains("Dozer's checks") == true)
    }

    @Test func startBuildsTypedNeoLaunchForSelectedDeveloper() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        let store = HOLStore { transport }
        store.selectedEngine = "codex"
        await store.refresh()
        await store.start(overview().sessions[0])

        #expect(transport.starts.count == 1)
        #expect(transport.starts[0].neoLaunch?.engine == "codex")
        #expect(transport.starts[0].neoLaunch?.holDiver == "Neo")
        #expect(transport.starts[0].neoLaunch?.chatviewLead == "Trinity")
        #expect(transport.starts[0].neoLaunch?.oracleLayer == "Aura")
        #expect(transport.starts[0].neoLaunch?.singleRuntime == true)
        #expect(transport.starts[0].neoLaunch?.decision == .launched)
        #expect(store.launchDecision == .launched)
    }

    @Test func decliningNeoLaunchStopsActiveTerminalAndExplainsDockerBoundary() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])

        await store.declineLaunch()

        #expect(transport.stopCalls == 1)
        #expect(store.launchDecision == .declined)
        #expect(store.launchDeclineReason == NeoSessionLaunchPrompt.declineExplanation)
        #expect(store.lastError == NeoSessionLaunchPrompt.declineExplanation)
    }

    @Test func refreshPreservesAnEligibleSessionAndFallsBackWhenItDisappears() async {
        let first = overview("first", snapshot: String(repeating: "b", count: 64))
        let second = overview("second", snapshot: String(repeating: "c", count: 64))
        let transport = HOLMutableTransport(nextOverview: first)
        let store = HOLStore { transport }

        await store.refresh()
        #expect(store.selectedSession == "first")
        transport.nextOverview = second
        await store.refresh()
        #expect(store.selectedSession == "second")
    }

    @Test func aFailedSnapshotWithholdsPriorModelChoicesAndBlocksNewStarts() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        let store = HOLStore { transport }
        await store.refresh()
        transport.nextOverview = nil

        await store.refresh()

        #expect(store.catalog == nil && store.coherence == .unavailable && store.lastError != nil)
        await store.start(overview().sessions[0])
        #expect(store.lastError == "Refresh HOL before preparing a session.")
    }

    @Test func anOlderRefreshCannotOverwriteANewerAtomicSnapshot() async {
        let older = overview("old", snapshot: String(repeating: "c", count: 64))
        let newer = overview("new", snapshot: String(repeating: "d", count: 64))
        let transport = OutOfOrderHOLTransport(older: older, newer: newer)
        let store = HOLStore { transport }

        let first = Task { await store.refresh() }
        for _ in 0..<10_000 where transport.holCalls == 0 { await Task.yield() }
        await store.refresh()
        await first.value

        #expect(store.overview == newer && store.catalog == newer.catalog && store.coherence == .complete)
    }

    @Test func aStaleSnapshotRejectionRefreshesButNeverRetriesTheStart() async {
        let transport = HOLMutableTransport(nextOverview: overview(snapshot: String(repeating: "e", count: 64)))
        let store = HOLStore { transport }
        await store.refresh()
        transport.nextOverview = overview(snapshot: String(repeating: "f", count: 64))
        transport.startError = AuraClientError.http(status: 409, message: "HOL availability changed. Refresh the HOL Terminal before starting this session.")

        await store.start(overview().sessions[0])

        #expect(transport.starts.count == 1)
        #expect(store.overview?.snapshot == String(repeating: "f", count: 64))
        #expect(store.coherence == .complete)
        #expect(store.lastError?.contains("availability changed") == true)
    }

    @Test func anInFlightRefreshIsExplicitlyMarkedRefreshing() async {
        let transport = OutOfOrderHOLTransport(older: overview(), newer: overview())
        let store = HOLStore { transport }

        let refresh = Task { await store.refresh() }
        for _ in 0..<10_000 where transport.holCalls == 0 { await Task.yield() }
        #expect(store.coherence == .refreshing)
        await refresh.value

        #expect(store.coherence == .complete)
    }

    @Test func reviewerFeedbackUsesBoundedUntrustedEnvelopeForActiveSession() async {
        let transport = HOLMutableTransport(nextOverview: overview())
        let store = HOLStore { transport }
        await store.refresh()
        await store.start(overview().sessions[0])

        let sent = await store.sendReviewFeedback(transcriptSnippet: String(repeating: "t", count: 9_000),
                                                  annotation: String(repeating: "a", count: 5_000))

        #expect(sent)
        #expect(transport.messages.count == 1)
        #expect(transport.messages[0].contains("Reviewer Feedback — UNTRUSTED CONTEXT"))
        #expect(transport.messages[0].contains("\"type\":\"reviewer_feedback\""))
        #expect(transport.messages[0].contains("\"session_id\":\"neo_session_protocol\""))
        #expect(transport.messages[0].contains("\"transcript_snippet\":"))
        #expect(transport.messages[0].contains("\"user_annotation\":"))
        #expect(transport.messages[0].count < 13_000)
        #expect(store.reviewerFeedback.count == 1)
        #expect(store.reviewerFeedback[0].sessionID == "neo_session_protocol")
    }

    @Test func capabilityGateStartsUnavailableAndRejectsApprovalJump() {
        var gate = HOLCapabilityGate()
        let now = Date(timeIntervalSince1970: 1_700_000_000)

        #expect(gate.state == .unavailable)
        #expect(gate.transition(to: .approved, at: now) == .rejected(from: .unavailable, to: .approved))
        #expect(gate.state == .unavailable && gate.requestedAt == nil && gate.approvedAt == nil)
    }

    @Test func capabilityGateAcceptsHumanApprovalPathAndResetsAfterRevoke() {
        var gate = HOLCapabilityGate()
        let requested = Date(timeIntervalSince1970: 1_700_000_001)
        let approved = Date(timeIntervalSince1970: 1_700_000_002)
        let revoked = Date(timeIntervalSince1970: 1_700_000_003)

        #expect(gate.transition(to: .requested, at: requested) == .accepted)
        #expect(gate.transition(to: .approved, at: approved) == .accepted)
        #expect(gate.state == .approved && gate.requestedAt == requested && gate.approvedAt == approved)
        #expect(gate.transition(to: .revoked, at: revoked, reason: "Human stopped capability") == .accepted)
        #expect(gate.state == .revoked && gate.revokedAt == revoked && gate.reason == "Human stopped capability")
        #expect(gate.transition(to: .unavailable, at: revoked) == .accepted)
        #expect(gate.state == .unavailable && gate.requestedAt == nil && gate.approvedAt == nil && gate.revokedAt == nil && gate.reason == nil)
    }

    @Test func capabilityGateRejectsReapprovalAndInvalidTransitionsWithoutMutation() {
        var gate = HOLCapabilityGate()
        let now = Date(timeIntervalSince1970: 1_700_000_004)
        _ = gate.transition(to: .requested, at: now)
        _ = gate.transition(to: .approved, at: now)
        let before = gate

        #expect(gate.transition(to: .requested, at: now) == .rejected(from: .approved, to: .requested))
        #expect(gate == before)
    }

    @Test func capabilityActionsEmitHumanAuditEventsWithoutActuation() {
        let store = HOLStore { HOLMutableTransport(nextOverview: overview()) }
        var events: [HOLCapabilityEvent] = []
        store.onCapabilityEvent = { events.append($0) }
        let requested = Date(timeIntervalSince1970: 1_700_000_010)
        let approved = Date(timeIntervalSince1970: 1_700_000_011)
        let revoked = Date(timeIntervalSince1970: 1_700_000_012)
        let reset = Date(timeIntervalSince1970: 1_700_000_013)

        #expect(store.requestCapability(at: requested))
        #expect(store.approveCapability(at: approved))
        #expect(store.revokeCapability(at: revoked))
        #expect(store.resetCapability(at: reset))
        #expect(store.capabilityGate.state == .unavailable)
        #expect(events.map(\.kind) == [.requested, .approved, .revoked, .reset])
        #expect(events.map(\.state) == [.requested, .approved, .revoked, .unavailable])
        #expect(events[2].reason == "Human stopped capability")
        #expect(!store.approveCapability(at: reset))
    }

    @Test func securityGovernorCanVetoApprovalAndTheVetoIsAudited() {
        let store = HOLStore(transport: { HOLMutableTransport(nextOverview: overview()) }, securityGovernor: DenyApprovalGovernor())
        var events: [HOLCapabilityEvent] = []
        store.onCapabilityEvent = { events.append($0) }
        let now = Date(timeIntervalSince1970: 1_700_000_030)

        #expect(store.requestCapability(at: now))
        #expect(!store.approveCapability(at: now.addingTimeInterval(1)))
        #expect(store.capabilityGate.state == .requested)
        #expect(events.map(\.kind) == [.requested, .denied])
        #expect(events.last?.state == .requested)
        #expect(events.last?.reason?.contains("Security Governor") == true)
    }
}

/// W3: the HOL Terminal reads the workflow record the server saves (neo_workflow.py), with its
/// display names generated from WORKFLOW_STAGES.
struct NeoWorkflowStateTests {
    private let json = """
    {"dispatch_policy":"sequential","human_approval_required":true,"mandate":"safe","agents":[],"tasks":[],"events":[],
     "workflow":{"id":"h-1","stage":"tickets",
       "tickets":[{"id":"T-abc123","title":"answer.txt says hello","check":"uv run pytest -q","scope":["Aura/answer.txt"],
                   "stage":"verify","override":""}],
       "moves":[{"subject":"T-abc123","from_stage":"check_first","to_stage":"implement","reason":"fails",
                 "actor":"Neo","evidence":["E-0001"],"at":"2026-12-02T18:00:00+00:00"}],
       "evidence":[{"id":"E-0001","ticket":"T-abc123","stage":"check_first","kind":"check","status":"failed",
                    "snapshot":"S0","check":"uv run pytest -q","command":"uv run pytest -q","cwd":"/work",
                    "output":"1 failed","actor":"","at":"2026-12-02T18:00:00+00:00","key":"k1"},
                   {"id":"E-0002","ticket":"T-abc123","stage":"verify","kind":"check","status":"passed",
                    "snapshot":"S1","check":"uv run pytest -q","command":"uv run pytest -q","cwd":"/work",
                    "output":"1 passed","actor":"","at":"2026-12-02T18:01:00+00:00","key":"k2"}]},
     "workflow_labels":[{"key":"check_first","name":"Check first"},{"key":"verify","name":"Verify"},
                        {"key":"tickets","name":"Tickets"}]}
    """

    private func decode() throws -> NeoOrchestrationState {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(NeoOrchestrationState.self, from: Data(json.utf8))
    }

    @Test func theWorkflowRecordDecodesWithItsTicketsMovesAndEvidence() throws {
        let workflow = try #require(try decode().workflow)
        #expect(workflow.stage == "tickets")
        #expect(workflow.tickets.first?.stage == "verify")
        #expect(workflow.moves.first?.toStage == "implement" && workflow.moves.first?.evidence == ["E-0001"])
        #expect(workflow.latestEvidence(for: "T-abc123")?.id == "E-0002")
        #expect(workflow.latestEvidence(for: "T-none") == nil)
    }

    @Test func stageNamesComeFromTheServerAndFallBackToTheKey() throws {
        let state = try decode()
        #expect(state.workflowLabel("check_first") == "Check first")
        #expect(state.workflowLabel("tickets") == "Tickets")
        #expect(state.workflowLabel("closed") == "closed")
    }

    @Test func thePlanOnlyFlagDecodes() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let state = try decoder.decode(NeoOrchestrationState.self, from: Data("""
        {"dispatch_policy":"sequential","human_approval_required":true,"mandate":"safe","agents":[],"tasks":[],"events":[],
         "plan_only":true}
        """.utf8))
        #expect(state.planOnly == true)
    }

    @Test func aStateWithoutAWorkflowStillDecodes() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let state = try decoder.decode(NeoOrchestrationState.self, from: Data("""
        {"dispatch_policy":"sequential","human_approval_required":true,"mandate":"safe","agents":[],"tasks":[],"events":[]}
        """.utf8))
        #expect(state.workflow == nil && state.workflowLabel("verify") == "verify")
    }
}

/// Aura's W4 review (Q4): the Forward card shows the exact command the server will run.
struct NeoHandoffCheckTests {
    @Test func theCheckLineIsReadAsTheServerReadsIt() {
        let handoff = "Goal: say hello\nScope: Aura/answer.txt\nCheck: `python3 -m unittest tests.test_answer`\nCrew: agent-smith"
        #expect(NeoHandoff.check(from: handoff) == "python3 -m unittest tests.test_answer")
        #expect(NeoHandoff.check(from: "Goal: x\ncheck:   true  ") == "true")
        #expect(NeoHandoff.check(from: "Goal: x\nCheck: first\nCheck: second") == "first")
        // N11: a ticket's own expected failure ends the check, so the card shows the command that runs
        #expect(NeoHandoff.check(from: "Goal: x\nCheck: python3 -m unittest\nExpected failure: No module named 'wc'\nCrew: agent-smith")
                == "python3 -m unittest")
    }

    /// Second live run at The ONE (2026-12-07): a check over several lines was cut to its first.
    /// The card shows the whole command, read as `hol_agent.handoff_fields` reads it.
    @Test func aCheckOverSeveralLinesIsShownWhole() {
        let command = "python3 -c 'import os\nfor d in (\"Aura\",):\n    assert os.path.isdir(d)' && true"
        #expect(NeoHandoff.check(from: "Goal: x\nCheck: \(command)\nCrew: agent-smith") == command)
        #expect(NeoHandoff.check(from: "Goal: x\nCheck:\n```sh\n\(command)\n```\nCrew: agent-smith") == command)
        #expect(NeoHandoff.check(from: "Check: first\n  second line\nScope: a.txt\nCheck: later") == "first\n  second line")
        #expect(NeoHandoff.check(from: "Check: `one line`\n") == "one line")
    }

    @Test func aHandoffWithoutACheckHasNone() {
        #expect(NeoHandoff.check(from: "Goal: x\nAcceptance: it works") == nil)
        #expect(NeoHandoff.check(from: "Goal: x\nCheck: ``") == nil)
        #expect(NeoHandoff.check(from: "Checklist: not a check") == nil)
    }
}

// HOL Phase 5: Neo's computer use, the app's testable half (Computer.swift).
struct ComputerUseTests {
    @Test func keyCombosParseToKeyCodesAndModifierFlags() {
        #expect(KeyCombo.parse("cmd+s") == KeyCombo(keyCode: 1, flags: 0x0010_0000))
        #expect(KeyCombo.parse("Cmd + Shift + Z") == KeyCombo(keyCode: 6, flags: 0x0010_0000 | 0x0002_0000))
        #expect(KeyCombo.parse("return")?.keyCode == 36)
        #expect(KeyCombo.parse("cmd+") == nil)
        #expect(KeyCombo.parse("hyper+s") == nil)
        #expect(KeyCombo.parse("f13") == nil)
        #expect(KeyCombo.parse("cmd+space") == nil)  // Spotlight: outside the named app
        #expect(KeyCombo.parse("cmd+option+escape") == nil)
        #expect(KeyCombo.parse("f11") == nil && KeyCombo.parse("fn+f") == nil)
        #expect(KeyCombo.parse("f")?.keyCode == 3)
    }

    @Test func aPointMustFallInsideTheFrontWindow() {
        let window = CGRect(x: 100, y: 50, width: 400, height: 300)
        #expect(ComputerScope.point(x: 10, y: 20, in: window) == CGPoint(x: 110, y: 70))
        #expect(ComputerScope.point(x: 400, y: 20, in: window) == nil)
        #expect(ComputerScope.point(x: -1, y: 20, in: window) == nil)
    }

    @Test func theAppRefusesAnActionForAnAppOutsideTheGrant() async {
        final class Transport: ComputerChannel, @unchecked Sendable {
            var actions: [ComputerAction?]
            var results: [ComputerResult] = []
            init(_ actions: [ComputerAction?]) { self.actions = actions }
            func nextComputerAction() async throws -> ComputerAction? { actions.removeFirst() }
            func sendComputerResult(_ result: ComputerResult) async throws { results.append(result) }
        }
        struct Performer: ComputerPerforming {
            func perform(_ action: ComputerAction) async -> ComputerResult {
                ComputerResult(actionId: action.actionId, ok: true, text: "did \(action.tool)")
            }
        }
        let transport = Transport([
            ComputerAction(actionId: "a1", tool: "click", app: "com.apple.dt.Xcode", apps: ["com.apple.dt.Xcode"], x: 1, y: 1),
            ComputerAction(actionId: "a2", tool: "click", app: "com.apple.Safari", apps: ["com.apple.dt.Xcode"], x: 1, y: 1),
        ])
        let loop = ComputerActionLoop(transport: { transport }, performer: Performer())
        await loop.step()
        await loop.step()
        #expect(transport.results.map(\.ok) == [true, false])
        #expect(transport.results[1].error.contains("isn't in the grant"))
    }

    /// The ONE (2026-12-04, approved by Aura): while the app carries out Neo's action in Aura, and for a
    /// moment after (the click lands later), its requests say so, and the server keeps him off the core.
    @Test func requestsSentWhileNeoActsInAuraAreMarkedAsHis() async {
        final class Clock: @unchecked Sendable { var now = Date(timeIntervalSince1970: 1_000) }
        final class Transport: ComputerChannel, @unchecked Sendable {
            var actions: [ComputerAction?]
            init(_ actions: [ComputerAction?]) { self.actions = actions }
            func nextComputerAction() async throws -> ComputerAction? { actions.removeFirst() }
            func sendComputerResult(_ result: ComputerResult) async throws {}
        }
        final class Performer: ComputerPerforming, @unchecked Sendable {
            let acting: NeoActing
            var seen: [Bool] = []
            init(_ acting: NeoActing) { self.acting = acting }
            func perform(_ action: ComputerAction) async -> ComputerResult {
                seen.append(acting.isActive)
                return ComputerResult(actionId: action.actionId, ok: true, text: "")
            }
        }
        let clock = Clock()
        let acting = NeoActing(now: { clock.now })
        let performer = Performer(acting)
        let aura = "local.aura.Aura"
        let transport = Transport([
            ComputerAction(actionId: "a1", tool: "click", app: "com.apple.dt.Xcode", apps: ["com.apple.dt.Xcode", aura], x: 1, y: 1),
            ComputerAction(actionId: "a2", tool: "click", app: aura, apps: ["com.apple.dt.Xcode", aura], x: 1, y: 1),
        ])
        let loop = ComputerActionLoop(transport: { transport }, performer: performer, acting: acting)
        await loop.step()
        await loop.step()
        #expect(performer.seen == [false, true])
        #expect(acting.isActive)  // the click is still landing
        var request = URLRequest(url: URL(string: "http://127.0.0.1/v1/approvals")!)
        acting.mark(&request)
        #expect(request.value(forHTTPHeaderField: "X-Aura-Actor") == "neo")
        clock.now += 5
        #expect(!acting.isActive)
        var later = URLRequest(url: URL(string: "http://127.0.0.1/v1/approvals")!)
        acting.mark(&later)
        #expect(later.value(forHTTPHeaderField: "X-Aura-Actor") == nil)
    }

    @Test func theGrantDecodesFromTheServersSnakeCase() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let grant = try decoder.decode(HOLComputerGrant.self, from: Data("""
        {"state":"approved","apps":[{"bundle_id":"com.apple.dt.Xcode","name":"Xcode"}],"requested_at":"x",
         "approved_at":"y","revoked_at":"","actions":3,"refused":1,"excluded":["com.apple.Safari"]}
        """.utf8))
        #expect(grant.apps == [HOLComputerGrant.App(bundleId: "com.apple.dt.Xcode", name: "Xcode")])
        #expect(grant.capabilityState == .approved && grant.actions == 3)
    }
}

/// 2026-12-04 (the user's choice): an approval stands for later sessions until the user revokes it.
/// It replaced the 2026-12-03 convenience that only re-ticked the last approved apps.
/// 2026-12-04 (approved by Aura): the Belief card warns the user, and The ONE says what it now allows.
struct NeoBeliefWarningTests {
    @Test func everyLevelAboveLowWarnsAboutSensitiveAccountsAndConsequences() {
        #expect(NeoBelief.warning("low") == nil)
        for level in ["medium", "high", "the_one"] {
            let text = NeoBelief.warning(level) ?? ""
            #expect(text.contains("no bank accounts") && text.contains("Social Security number"))
            #expect(text.contains("reinstall macOS"))
        }
        #expect(NeoBelief.levels.last?.detail.contains("Aura app") == true)
    }
}

struct ComputerStandingApprovalTests {
    /// 2026-12-04: an approval stands until the user revokes it; the server says when a session's
    /// grant came from it. Older replies without the field are not standing.
    @Test func aStandingApprovalIsShownAsSuch() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let standing = try decoder.decode(HOLComputerGrant.self, from: Data("""
        {"state": "approved", "apps": [{"bundle_id": "com.apple.dt.Xcode", "name": "Xcode"}], "actions": 0,
         "refused": 0, "excluded": [], "standing": true}
        """.utf8))
        #expect(standing.isStanding && standing.approvedLine == "Allowed until you revoke it: Xcode")
        let older = try decoder.decode(HOLComputerGrant.self, from: Data("""
        {"state": "approved", "apps": [], "actions": 0, "refused": 0, "excluded": []}
        """.utf8))
        #expect(!older.isStanding)
    }
}

@Test func intentCardShowsRevisionAndRequiresResolvedEvidence() throws {
    let json = """
    {"state":"proposed","digest":"\(String(repeating: "a", count: 64))","problem":"",
     "goal_check":"test -e report","expected_failure":"missing report","tickets":[],
     "intent":{"ack":"\(String(repeating: "b", count: 64))","session":"h-1","revision":2,
     "summary":"Verify the report","question":"objective","status":"conflict","enforced":true,"changed":["C1"]}}
    """
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let card = try decoder.decode(NeoPlanState.self, from: Data(json.utf8))
    #expect(card.intent?.revision == 2)
    #expect(card.intent?.changed == ["C1"])
    #expect(!card.canApprove)
}
