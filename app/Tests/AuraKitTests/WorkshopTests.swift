import Foundation
import Testing
@testable import AuraKit

/// A fake Workshop server: one inbox skill; proposing creates a task; deciding records the flag.
final class FakeWorkshop: AuraTransport, @unchecked Sendable {
    var taskList: [TaskInfo] = []
    var decisions: [(String, Bool)] = []
    var running = false
    var actions: [String] = []
    var agentRequests: [(AgentCandidateRequest, Bool)] = []
    /// A full drive: the decision takes effect, then the server answers 507 with this text.
    var unrecorded: String?

    func uninstall(_ skill: String) async throws {
        actions.append("uninstall \(skill)")
        if let unrecorded { throw AuraClientError.http(status: 507, message: unrecorded) }
    }
    func keepFlagged(_ skill: String) async throws { actions.append("keep \(skill)") }
    func auditNow() async throws { actions.append("audit") }

    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.badServerResponse) }

    func skills() async throws -> SkillsOverview {
        SkillsOverview(installed: [], inbox: [InboxItem(name: "pdf_text", version: "1.0.0", purpose: "Extract PDF text.", error: nil)])
    }

    func agents() async throws -> AgentsOverview { AgentsOverview(installed: [], inbox: []) }

    func createAgent(_ request: AgentCandidateRequest, imported: Bool) async throws -> AgentInfo {
        agentRequests.append((request, imported))
        return AgentInfo(name: request.name, version: "1.0.0", purpose: request.purpose,
                         origin: imported ? "imported" : "created", error: nil)
    }

    func propose(_ skill: String) async throws -> TaskInfo {
        let task = TaskInfo(id: "t1", skill: skill, stage: running ? "auditing" : "awaiting", message: "",
                            report: running ? nil : Self.report)
        taskList = [task]
        return task
    }

    func auditAgain(_ skill: String) async throws -> TaskInfo {
        actions.append("audit again \(skill)")
        let task = TaskInfo(id: "t2", skill: skill, stage: "auditing", message: "", report: nil)
        taskList = [task]
        return task
    }

    func requestModule(_ name: String, version: String) async throws -> TaskInfo {
        actions.append("module \(name) \(version)")
        taskList = [TaskInfo(id: "m1", skill: "\(name) \(version)", kind: "module", stage: "auditing", message: "")]
        return taskList[0]
    }

    func tasks() async throws -> [TaskInfo] { taskList }
    func task(_ id: String) async throws -> TaskInfo { taskList.first { $0.id == id }! }

    func decide(_ id: String, approve: Bool) async throws -> TaskInfo {
        decisions.append((id, approve))
        taskList = taskList.map { TaskInfo(id: $0.id, skill: $0.skill, stage: approve ? "deployed" : "rejected", message: "") }
        if let unrecorded { throw AuraClientError.http(status: 507, message: unrecorded) }
        return taskList[0]
    }

    func cancelAudit(_ id: String) async throws -> TaskInfo {
        actions.append("cancel \(id)")
        taskList = taskList.map { TaskInfo(id: $0.id, skill: $0.skill, stage: "cancelled", message: "Cancelled.") }
        return taskList[0]
    }

    func cleanCopy(_ id: String) async throws -> CleanCopyInfo {
        actions.append("clean \(id)")
        taskList = []
        return CleanCopyInfo(name: "pdf_text", removed: ["README.md: 1 hidden characters"])
    }

    static let report = AuditReportInfo(
        skill: "pdf_text", version: "1.0.0", purpose: "Extract PDF text.",
        findings: [Finding(check: "write-scope", severity: "pass", message: "only skills/pdf_text/ changed")],
        tests: [TestResult(name: "test_extracts", status: "passed")],
        suite: SuiteResult(passed: 213, failed: 0, summary: "213 passed"), risk: "green", blocked: false)
}

@MainActor
struct WorkshopStoreTests {
    /// F7: a field note is approved, never deployed, and the card says Aura writes nothing in the repository.
    @Test func theAuditCardWordsAFieldNoteAsAnApprovalNotADeploy() {
        #expect(WorkshopWording.approve(kind: "field_note") == "Approve Note")
        #expect(WorkshopWording.approve(kind: "skill") == "Approve & Deploy" && WorkshopWording.approve(kind: nil) == "Approve & Deploy")
        #expect(WorkshopWording.waiting(kind: "field_note").contains("writes nothing in the repository"))
        #expect(WorkshopWording.waiting(kind: "agent") == "Nothing is installed until you approve.")
        #expect(WorkshopWording.blocked(kind: "field_note").contains("can't be approved"))
        #expect(WorkshopWording.blocked(kind: "agent").contains("agent candidate") && WorkshopWording.blocked(kind: nil).contains("skill"))
    }

    /// The module allowlist (M5): a flag offers the request, and the module's card never speaks of a deploy.
    @Test func aFlagOnAnUnlistedModuleStartsItsRequest() async throws {
        let json = #"{"check":"modules","severity":"red","message":"m","detail":"","why":"w","fix":"f","request":"pyyaml==6.0.2"}"#
        let flag = try JSONDecoder().decode(Finding.self, from: Data(json.utf8))
        #expect(flag.requested?.name == "pyyaml" && flag.requested?.version == "6.0.2")
        #expect(Finding(check: "a", severity: "red", message: "m", request: "sqlite3").requested?.version == "")
        #expect(Finding(check: "a", severity: "red", message: "m").requested == nil)
        let fake = FakeWorkshop()
        let store = WorkshopStore { fake }
        await store.requestModule(flag)
        #expect(await fake.actions == ["module pyyaml 6.0.2"] && store.selectedTaskID == "m1")
        #expect(WorkshopWording.approve(kind: "module") == "Add to the List")
        #expect(WorkshopWording.blocked(kind: "module").contains("can't be added"))
        #expect(WorkshopWording.title(TaskInfo(id: "m", skill: "sqlite3", kind: "module", stage: "awaiting", message: "")) == "Module: sqlite3")
    }

    @Test func creatingAnImportUsesTheQuarantineEndpointShape() async {
        let fake = FakeWorkshop()
        let store = WorkshopStore { fake }
        let request = AgentCandidateRequest(name: "research_scout", purpose: "Summarize public sources.",
                                            provenance: "User-supplied template metadata.",
                                            intentDelta: "Unmeasured.", memory: "No memory imported.")
        let created = await store.createAgent(request, imported: true)
        #expect(created)
        #expect(fake.agentRequests.count == 1)
        #expect(fake.agentRequests[0].0 == request && fake.agentRequests[0].1)
    }

    @Test func proposingSelectsTheNewAuditAndDecidingSendsTheChoice() async {
        let fake = FakeWorkshop()
        let store = WorkshopStore { fake }
        await store.refresh()
        #expect(store.inbox.map(\.name) == ["pdf_text"])

        await store.propose("pdf_text")
        #expect(store.selectedTaskID == "t1")
        for _ in 0..<10_000 where store.selected == nil { await Task.yield() }
        #expect(store.selected?.awaitsDecision == true && store.selected?.report?.risk == "green")

        await store.decide(approve: false)  // the default answer
        #expect(fake.decisions.count == 1 && fake.decisions[0] == ("t1", false))
        #expect(store.tasks.first?.stage == "rejected")
    }

    @Test func auditingAnInstalledSkillAgainAsksTheServerAndSelectsItsCard() async {
        let fake = FakeWorkshop()
        let store = WorkshopStore { fake }
        await store.auditAgain("diff_scope_review")
        #expect(fake.actions == ["audit again diff_scope_review"])
        #expect(store.selectedTaskID == "t2")
    }

    @Test func onlyASuccessfulApprovalSignalsOtherSurfacesToRefresh() async {
        let fake = FakeWorkshop()
        let store = WorkshopStore { fake }
        var deployments = 0
        store.onDeployed = { deployments += 1 }

        await store.propose("pdf_text")
        for _ in 0..<10_000 where store.selected == nil { await Task.yield() }
        await store.decide(approve: false)
        #expect(deployments == 0)

        await store.propose("pdf_text")
        for _ in 0..<10_000 where store.selected == nil { await Task.yield() }
        await store.decide(approve: true)
        #expect(deployments == 1)
    }

    @Test func cancellingAnAuditCallsTheServer() async {
        let fake = FakeWorkshop()
        fake.running = true
        let store = WorkshopStore { fake }
        await store.propose("pdf_text")
        await store.cancelAudit("t1")
        #expect(fake.actions == ["cancel t1"])
        #expect(store.tasks.first?.stage == "cancelled")
    }

    @Test func aCleanCopyClosesTheCardAndIsShownUntilClosed() async {
        let fake = FakeWorkshop()
        let store = WorkshopStore { fake }
        await store.cleanCopy("t1")
        #expect(fake.actions == ["clean t1"])
        #expect(store.selected == nil && store.cleaned?.removed.count == 1)
        store.closeCleaned()
        #expect(store.cleaned == nil)
    }

    @Test func theInstalledCopysOutcomeAndAWaitingEditAreReadAndMayBeMissing() throws {
        let copy = try JSONDecoder().decode(CleanCopyInfo.self, from: Data(#"{"name": "a", "removed": [], "remaining": [], "brief": "", "installed": "Switched off.", "original": "It is in the Trash."}"#.utf8))
        #expect(copy.installed == "Switched off." && copy.original == "It is in the Trash.")
        let item = try JSONDecoder().decode(InboxItem.self, from: Data(#"{"name": "a", "version": "1.0.0", "purpose": "p", "error": null, "note": "You also edited it."}"#.utf8))
        #expect(item.note == "You also edited it.")
        let older = try JSONDecoder().decode(InboxItem.self, from: Data(#"{"name": "a", "version": "1.0.0", "purpose": "p", "error": null}"#.utf8))
        #expect(older.note == nil)
    }

    @Test func aFlagCarriesItsReasonAndSolutionAndAnOlderServersHasNone() throws {
        let new = try JSONDecoder().decode(Finding.self, from: Data(#"{"check": "quarantine", "severity": "red", "message": "is a Mac program", "detail": "x/tool", "why": "It can't be read.", "fix": "Remove it."}"#.utf8))
        #expect(new.why == "It can't be read." && new.fix == "Remove it." && new.isFlag && new.blocks)
        let old = try JSONDecoder().decode(Finding.self, from: Data(#"{"check": "manifest", "severity": "pass", "message": "valid", "detail": ""}"#.utf8))
        #expect(old.why == nil && !old.isFlag)
    }

    @Test func decodesTheServersJSON() throws {
        let json = """
        {"id": "ab12", "skill": "pdf_text", "stage": "awaiting", "message": "Ready for your review.",
         "created": "2026-11-22T06:24:54+00:00",
         "report": {"skill": "pdf_text", "version": "1.0.0", "purpose": "Extract text.",
                    "findings": [{"check": "provenance", "severity": "red", "message": "4 known vulnerabilities", "detail": "GHSA-x"}],
                    "tests": [], "suite": {}, "image": "", "risk": "red", "blocked": true},
         "diff": [{"file": "skill.py", "status": "added", "rows": [{"left": null, "right": "def run(args):", "kind": "added"}]}]}
        """
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        let task = try d.decode(TaskInfo.self, from: Data(json.utf8))
        #expect(task.report?.blocked == true && task.report?.findings.first?.detail == "GHSA-x")
        #expect(task.diff?.first?.rows.first == DiffRow(left: nil, right: "def run(args):", kind: "added"))
        let status = try d.decode(SystemStatus.self, from: Data("""
        {"model": "gemma4:26b", "model_loaded": true, "server_memory_mb": 420, "docker": true,
         "skills": {"enabled": 1, "installed": 1}, "tasks_running": 0}
        """.utf8))
        #expect(status.serverMemoryMb == 420 && status.skills.enabled == 1)
    }

    @Test func taskEventsParseIntoAChatCard() {
        var parser = SSEParser()
        let events = ["event: task", #"data: {"id": "ab12", "skill": "pdf_text", "stage": "staging"}"#].compactMap { parser.feed($0) }
        #expect(events == [.task(id: "ab12", skill: "pdf_text")])
        let chat = ChatStore()
        chat.apply(events[0])
        #expect(chat.items.last?.role == .task && chat.items.last?.text == "pdf_text")
    }

    @Test func continuousAuditAlertsDecodeAndOnlyUnansweredOnesArePending() throws {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        let info = try d.decode(AlertsInfo.self, from: Data("""
        {"alerts": [
          {"skill": "pdf_text", "message": "Warning: The pdf_text skill has been flagged with a new vulnerability. Would you like to uninstall it?",
           "findings": [{"check": "provenance", "severity": "red", "message": "1 known vulnerabilities in pypdf 7.1.1", "detail": "GHSA-1"}],
           "since": "2026-11-22T07:00:00+00:00", "acknowledged": false},
          {"skill": "old_tool", "message": "Warning: ...", "findings": [], "since": "2026-11-20T07:00:00+00:00", "acknowledged": true}],
         "continuous_audit": {"last_quick": "2026-11-22T07:00:00+00:00", "last_deep": "2026-11-21T03:00:00+00:00",
                              "last_error": null, "running": false}}
        """.utf8))
        #expect(SkillAlert.pending(info.alerts).map(\.skill) == ["pdf_text"])
        #expect(info.alerts[0].menuTitle == "⚠︎ pdf_text: new security problem. Review…")
        #expect(info.continuousAudit.lastChecked == ISO8601DateFormatter().date(from: "2026-11-22T07:00:00Z"))

        let skill = try d.decode(SkillInfo.self, from: Data("""
        {"name": "pdf_text", "status": "approved", "enabled": true, "loaded": false, "error": null,
         "flag": {"since": "2026-11-22T07:00:00+00:00", "kind": "quick", "acknowledged": false,
                  "findings": [{"check": "provenance", "severity": "red", "message": "1 known vulnerabilities", "detail": "GHSA-1"}]},
         "version": "1.0.0", "purpose": "Extract PDF text.", "permissions": {"network": false, "vault": "read"}, "dependencies": []}
        """.utf8))
        #expect(skill.enabled && skill.loaded == false && skill.flag?.findings.first?.detail == "GHSA-1")
    }

    /// The user, 2026-12-12: any installed skill can be uninstalled from the Workshop, not only a
    /// flagged one. The built-in session every HOL launch runs on can't be.
    @Test func everyInstalledSkillButTheBuiltInSessionCanBeUninstalled() throws {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        func skill(_ name: String) throws -> SkillInfo {
            try d.decode(SkillInfo.self, from: Data("""
            {"name": "\(name)", "status": "approved", "enabled": true, "loaded": true, "error": null,
             "version": "1.3.0", "purpose": "A skill.", "hol": true}
            """.utf8))
        }
        #expect(try skill("aura_session_review").canUninstall)
        #expect(try skill("pdf_text").canUninstall)
        #expect(try !skill("neo_session_protocol").canUninstall)
        #expect(SkillInfo.builtinSession == HOLStore.defaultWorkflow)
    }

    @Test func uninstallingRefreshesHOLAndNeverSendsTheBuiltInSession() async {
        let fake = FakeWorkshop()
        let store = WorkshopStore { fake }
        var holRefreshes = 0
        store.onDeployed = { holRefreshes += 1 }
        await store.uninstall("neo_session_protocol")
        #expect(fake.actions.isEmpty && holRefreshes == 0)
        #expect(store.lastError?.contains("can't be uninstalled") == true)
        await store.uninstall("aura_session_review")
        #expect(fake.actions == ["uninstall aura_session_review"])
        #expect(holRefreshes == 1 && store.lastError == nil && store.lastNotice == "aura_session_review is uninstalled.")
    }

    /// Aura's condition (2026-12-13): on a full drive a decision can take effect without its audit
    /// entry. The app says so, in the server's words, and shows the decision as done.
    @Test func aDecisionThatTookEffectWithoutItsAuditEntryIsShownAsDone() async {
        let fake = FakeWorkshop()
        let store = WorkshopStore { fake }
        var holRefreshes = 0, menuBarUpdates = 0
        store.onDeployed = { holRefreshes += 1 }
        store.onAlertsChanged = { menuBarUpdates += 1 }
        fake.unrecorded = "The removal took effect: pdf_text is uninstalled. Its audit entry couldn't be saved (No space left on device); free some disk space."
        await store.uninstall("pdf_text")
        #expect(store.unrecordedDecision == fake.unrecorded && store.lastNotice == nil)
        #expect(holRefreshes == 1 && menuBarUpdates == 1)
        await store.refresh()  // the poll's refresh, a second later: the message stays
        #expect(store.unrecordedDecision == fake.unrecorded)

        fake.unrecorded = nil
        await store.propose("pdf_text")
        for _ in 0..<10_000 where store.selected == nil { await Task.yield() }
        fake.unrecorded = "The rejection took effect: pdf_text wasn't installed. Its audit entry couldn't be saved (No space left on device); free some disk space."
        await store.decide(approve: false)
        #expect(store.unrecordedDecision == fake.unrecorded)
        #expect(store.selected == nil && store.selectedTaskID == nil)
        fake.unrecorded = nil
        await store.uninstall("pdf_text")  // the next decision clears it
        #expect(store.unrecordedDecision == nil)
    }

    /// Code review, 2026-12-13: an agent card's unrecorded reject closes the card and keeps the
    /// server's text (the Workstation's detail pane shows it; see WorkstationDetailErrorTests).
    @Test func anAgentRejectThatWasntRecordedKeepsTheServersText() async {
        let fake = FakeWorkshop()
        let store = WorkshopStore { fake }
        fake.taskList = [TaskInfo(id: "a1", skill: "scout", kind: "agent", stage: "awaiting", message: "",
                                  report: FakeWorkshop.report)]
        await store.refresh()
        store.selectedTaskID = "a1"
        for _ in 0..<10_000 where store.selected == nil { await Task.yield() }
        fake.unrecorded = "The rejection took effect: scout wasn't installed. Its audit entry couldn't be saved (No space left on device); free some disk space."
        await store.decide(approve: false)
        #expect(store.unrecordedDecision == fake.unrecorded && store.selected == nil)
    }

    @Test func answeringAnAlertCallsTheServerAndUpdatesTheMenuBar() async {
        let fake = FakeWorkshop()
        let store = WorkshopStore { fake }
        var menuBarUpdates = 0
        store.onAlertsChanged = { menuBarUpdates += 1 }
        await store.keep("pdf_text")
        await store.uninstall("pdf_text")
        await store.checkNow()
        #expect(fake.actions == ["keep pdf_text", "uninstall pdf_text", "audit"])
        #expect(menuBarUpdates >= 3)
    }
}

