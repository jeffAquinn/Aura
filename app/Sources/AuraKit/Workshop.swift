import Foundation
import Observation

// MARK: - models (mirroring the server's Workshop API)

public struct SkillInfo: Codable, Sendable, Equatable, Identifiable {
    public struct Permissions: Codable, Sendable, Equatable {
        public let network: Bool?
        public let vault: String?
    }

    public var id: String { name }
    public let name: String
    public let status: String  // approved | changed | unapproved | invalid
    public let enabled: Bool  // the user's switch
    public let loaded: Bool?  // available to Aura: approved, switched on, not flagged
    public let flag: SkillFlag?  // set by the Continuous Audit
    public let error: String?
    public let version: String
    public let purpose: String
    public let permissions: Permissions?
    public let dependencies: [String]?
    /// Whether the installed manifest declares a governed HOL session.
    public let hol: Bool?

    /// The built-in session every HOL launch runs on (`HOLStore.defaultWorkflow`).
    public static let builtinSession = "neo_session_protocol"
    /// Whether the Workshop offers Uninstall (the user, 2026-12-12): any installed skill, flagged or
    /// not, except the built-in session.
    public var canUninstall: Bool { name != Self.builtinSession }
}

/// The Continuous Audit found a red problem in an installed skill; it is unloaded until cleared.
public struct SkillFlag: Codable, Sendable, Equatable {
    public let since: String
    public let kind: String  // quick | deep
    public let findings: [Finding]
    public let acknowledged: Bool
}

/// "Warning: The pdf_text skill has been flagged with a new vulnerability. Would you like to uninstall it?"
public struct SkillAlert: Codable, Sendable, Equatable, Identifiable {
    public var id: String { skill }
    public let skill: String
    public let message: String
    public let findings: [Finding]
    public let since: String
    public let acknowledged: Bool

    public init(skill: String, message: String, findings: [Finding], since: String = "", acknowledged: Bool = false) {
        self.skill = skill
        self.message = message
        self.findings = findings
        self.since = since
        self.acknowledged = acknowledged
    }

    /// The alerts that still need the user: those they haven't chosen to keep.
    public static func pending(_ alerts: [SkillAlert]) -> [SkillAlert] { alerts.filter { !$0.acknowledged } }

    public var menuTitle: String { "⚠︎ \(skill): new security problem. Review…" }
}

/// What the Continuous Audit last learned about the packages Aura itself runs on (its uv.lock), asked of
/// OSV at every pass. Shown, and switched off by nothing: upgrading one is the user's decision.
public struct OwnPackages: Codable, Sendable, Equatable {
    public struct Vulnerable: Codable, Sendable, Equatable, Identifiable {
        public let name: String
        public let version: String
        public let count: Int
        public let ids: [String]
        public var id: String { "\(name) \(version)" }

        public init(name: String, version: String, count: Int, ids: [String]) {
            self.name = name
            self.version = version
            self.count = count
            self.ids = ids
        }

        /// "urllib3 1.26.4: 3 known (GHSA-…, PYSEC-…)".
        public var line: String { "\(name) \(version): \(count) known (\(ids.joined(separator: ", "))\(count > ids.count ? ", …" : ""))" }
    }

    public var checked: Int? = nil
    public var at: String? = nil
    public var vulnerable: [Vulnerable]? = nil
    /// Why the last look couldn't be finished; what is shown beside it is then the look before.
    public var error: String? = nil

    public init(checked: Int? = nil, at: String? = nil, vulnerable: [Vulnerable]? = nil, error: String? = nil) {
        self.checked = checked
        self.at = at
        self.vulnerable = vulnerable
        self.error = error
    }

    /// One line for the Workshop.
    public var summary: String {
        guard let checked else {
            return error == nil ? "Aura's own packages: not checked yet" : "Aura's own packages: couldn't be checked yet"
        }
        let found = vulnerable ?? []
        let said = found.isEmpty ? "none has a known vulnerability"
            : "\(found.count) \(found.count == 1 ? "has" : "have") known vulnerabilities"
        return "Aura's own packages: \(checked) checked, \(said)" + (error == nil ? "" : " (the last look couldn't finish; this is the one before)")
    }

    public var hasFindings: Bool { !(vulnerable ?? []).isEmpty }
}

/// When installed skills were last re-checked (quick: at startup; deep: daily).
public struct AuditClock: Codable, Sendable, Equatable {
    public let lastQuick: String?
    public let lastDeep: String?
    public let lastError: String?
    public let running: Bool
    /// Aura's own packages, checked at the same passes (nil: an older server, or not checked yet).
    public var own: OwnPackages? = nil

    public init(lastQuick: String? = nil, lastDeep: String? = nil, lastError: String? = nil, running: Bool = false,
                own: OwnPackages? = nil) {
        self.lastQuick = lastQuick
        self.lastDeep = lastDeep
        self.lastError = lastError
        self.running = running
        self.own = own
    }

    /// The most recent successful check of either kind.
    public var lastChecked: Date? {
        let f = ISO8601DateFormatter()
        return [lastQuick, lastDeep].compactMap { $0.flatMap(f.date(from:)) }.max()
    }
}

public struct AlertsInfo: Codable, Sendable, Equatable {
    public let alerts: [SkillAlert]
    public let continuousAudit: AuditClock
    public let builds: [BuildAlert]?  // the Developer's builds: running, or ready for review

    public init(alerts: [SkillAlert], continuousAudit: AuditClock, builds: [BuildAlert]? = nil) {
        self.alerts = alerts
        self.continuousAudit = continuousAudit
        self.builds = builds
    }
}

public struct InboxItem: Codable, Sendable, Equatable, Identifiable {
    public var id: String { name }
    public let name: String
    public let version: String
    public let purpose: String
    public let error: String?
    /// What else the user should know before deciding on it: an edit of the installed copy that waits.
    public var note: String? = nil
}

public struct SkillsOverview: Codable, Sendable, Equatable {
    public let installed: [SkillInfo]
    public let inbox: [InboxItem]
}

/// A Workstation agent is a recognized, non-executable manifest.  It is not a connected bot.
public struct AgentInfo: Codable, Sendable, Equatable, Identifiable {
    public var id: String { name }
    public let name: String
    public let version: String
    public let purpose: String
    public let origin: String
    public let error: String?
    public let state: String?
    public let reviewBy: String?
    /// Why a later check suspended it, with the solutions (T7e). Nil when there is nothing to say.
    public let findings: [Finding]?

    public init(name: String, version: String, purpose: String, origin: String, error: String?,
                state: String? = nil, reviewBy: String? = nil, findings: [Finding]? = nil) {
        self.findings = findings
        self.name = name
        self.version = version
        self.purpose = purpose
        self.origin = origin
        self.error = error
        self.state = state
        self.reviewBy = reviewBy
    }
}

public struct AgentsOverview: Codable, Sendable, Equatable {
    public let installed: [AgentInfo]
    public let inbox: [AgentInfo]
    public let retired: [AgentInfo]?

    public init(installed: [AgentInfo], inbox: [AgentInfo], retired: [AgentInfo]? = nil) {
        self.installed = installed
        self.inbox = inbox
        self.retired = retired
    }
}

/// The user-visible metadata accepted for a local agent candidate or quarantined import.
/// It deliberately has no code, path, connector, credential, or executable-content field.
public struct AgentCandidateRequest: Codable, Sendable, Equatable {
    public let name: String
    public let purpose: String
    public let provenance: String
    public let intentDelta: String
    public let memory: String

    public init(name: String, purpose: String, provenance: String,
                intentDelta: String = "Unmeasured: candidate has not been evaluated.",
                memory: String = "No memory imported.") {
        self.name = name
        self.purpose = purpose
        self.provenance = provenance
        self.intentDelta = intentDelta
        self.memory = memory
    }
}

public struct Finding: Codable, Sendable, Equatable, Hashable {
    public let check: String
    public let severity: String  // pass | info | yellow | red | reject
    public let message: String
    public let detail: String
    /// Why it can't be used, and what would make it usable (T7c). Nil from an older server; empty on a pass.
    public let why: String?
    public let fix: String?
    /// A module the user can ask to have audited for this flag: "sqlite3" or "pyyaml==6.0.2".
    public let request: String?

    public init(check: String, severity: String, message: String, detail: String = "", why: String? = nil, fix: String? = nil,
                request: String? = nil) {
        self.check = check
        self.severity = severity
        self.message = message
        self.detail = detail
        self.why = why
        self.fix = fix
        self.request = request
    }

    /// The module to ask for, as the server takes it: a name, and a version when it is a package.
    public var requested: (name: String, version: String)? {
        guard let request, !request.isEmpty else { return nil }
        let parts = request.components(separatedBy: "==")
        return (parts[0], parts.count > 1 ? parts[1] : "")
    }

    /// Something the user has to look at: shown first, with its reason and its solution.
    public var isFlag: Bool { ["yellow", "red", "reject"].contains(severity) }
    public var blocks: Bool { ["red", "reject"].contains(severity) }
}

/// What **Make a clean copy** did (T7d): what was removed, what still needs a repair, and the brief for it.
public struct CleanCopyInfo: Codable, Sendable, Equatable {
    public let name: String
    public let removed: [String]
    public let remaining: [Finding]
    public let brief: String
    /// What happened to the installed copy, in words. Empty when nothing did.
    public let installed: String?
    /// Where the flagged original is now, in words.
    public let original: String?

    public init(name: String, removed: [String], remaining: [Finding] = [], brief: String = "", installed: String? = nil,
                original: String? = nil) {
        self.original = original
        self.installed = installed
        self.name = name
        self.removed = removed
        self.remaining = remaining
        self.brief = brief
    }
}

public struct TestResult: Codable, Sendable, Equatable, Hashable {
    public let name: String
    public let status: String
    public let detail: String

    public init(name: String, status: String, detail: String = "") {
        self.name = name
        self.status = status
        self.detail = detail
    }
}

public struct SuiteResult: Codable, Sendable, Equatable {
    public let passed: Int?
    public let failed: Int?
    public let summary: String?

    public init(passed: Int?, failed: Int?, summary: String?) {
        self.passed = passed
        self.failed = failed
        self.summary = summary
    }
}

public struct AuditReportInfo: Codable, Sendable, Equatable {
    public let skill: String
    public let version: String
    public let purpose: String
    public let findings: [Finding]
    public let tests: [TestResult]
    public let suite: SuiteResult
    public let image: String
    public let risk: String  // green | yellow | red
    public let blocked: Bool

    public init(skill: String, version: String, purpose: String, findings: [Finding], tests: [TestResult],
                suite: SuiteResult, image: String = "", risk: String, blocked: Bool) {
        self.skill = skill
        self.version = version
        self.purpose = purpose
        self.findings = findings
        self.tests = tests
        self.suite = suite
        self.image = image
        self.risk = risk
        self.blocked = blocked
    }
}

public struct DiffRow: Codable, Sendable, Equatable, Hashable {
    public let left: String?
    public let right: String?
    public let kind: String  // same | added | removed | changed

    public init(left: String?, right: String?, kind: String) {
        self.left = left
        self.right = right
        self.kind = kind
    }
}

public struct FileDiff: Codable, Sendable, Equatable, Identifiable {
    public var id: String { file }
    public let file: String
    public let status: String  // added | modified | removed | binary
    public let rows: [DiffRow]

    public init(file: String, status: String, rows: [DiffRow]) {
        self.file = file
        self.status = status
        self.rows = rows
    }
}

/// Who wrote a skill the Developer built: shown as "Built by" on its Audit Card.
public struct TaskOrigin: Codable, Sendable, Equatable {
    public let build: String
    public let engine: String  // the label, e.g. "Claude Code"
    public let round: Int
    public let costUsd: Double
    public let specification: String
    public let improve: Bool

    public init(build: String, engine: String, round: Int, costUsd: Double, specification: String, improve: Bool = false) {
        self.build = build
        self.engine = engine
        self.round = round
        self.costUsd = costUsd
        self.specification = specification
        self.improve = improve
    }
}

public struct TaskInfo: Codable, Sendable, Equatable, Identifiable {
    public let id: String
    public let skill: String
    public let kind: String?
    public let stage: String  // staging | auditing | awaiting | deployed | rejected | failed | discarded
    public let message: String
    public let created: String
    public let report: AuditReportInfo?
    public let diff: [FileDiff]?
    public let origin: TaskOrigin?  // set when the Developer built it
    /// The Governor's current audit phase (not a model-generated estimate).
    public let progress: Int?
    public let phase: String?
    /// A concrete, bounded error when staging or the audit infrastructure failed.
    public let error: String?

    public init(id: String, skill: String, kind: String? = nil, stage: String, message: String, created: String = "",
                report: AuditReportInfo? = nil, diff: [FileDiff]? = nil, origin: TaskOrigin? = nil,
                progress: Int? = nil, phase: String? = nil, error: String? = nil) {
        self.id = id
        self.skill = skill
        self.kind = kind
        self.stage = stage
        self.message = message
        self.created = created
        self.report = report
        self.diff = diff
        self.origin = origin
        self.progress = progress
        self.phase = phase
        self.error = error
    }

    public var isRunning: Bool { stage == "staging" || stage == "auditing" }
    public var awaitsDecision: Bool { stage == "awaiting" }
    /// A build's failed round, wiped by the Governor (Gemma: nothing that failed is presented).
    public var isDiscarded: Bool { stage == "discarded" }
}

public struct SystemStatus: Codable, Sendable, Equatable {
    public struct Skills: Codable, Sendable, Equatable {
        public let enabled: Int
        public let installed: Int
    }

    public let model: String
    public let modelLoaded: Bool?
    public let serverMemoryMb: Int
    public let docker: Bool
    public let skills: Skills
    public let tasksRunning: Int
    public let alerts: [SkillAlert]?
    public let continuousAudit: AuditClock?
}

// MARK: - state

/// The Workshop: skills, audits awaiting the user, and the Approve & Deploy decision.
@MainActor
@Observable
public final class WorkshopStore {
    public private(set) var skills: [SkillInfo] = []
    public private(set) var inbox: [InboxItem] = []

    // ── A gap's Request, from HOL Choice 1 (hol-blueprint-design.md, D8) ──────────────────────
    public enum SkillRequestRoute: Equatable { case inbox, installed, build }
    public struct SkillDraft: Equatable, Identifiable {
        public var id: String { name }
        public let name: String
        public let spec: String
    }
    /// A New Skill draft the Workshop opens with, filled from a blueprint's gap. Building it is still
    /// the user's click in the sheet; the audit and the approval follow as always.
    public var draft: SkillDraft?
    /// The Inbox or installed skill a gap asked for, shown highlighted in the sidebar.
    public private(set) var requestedSkill: String?

    /// Route a gap: an installed skill (disabled, flagged or changed) to its row, an Inbox skill to
    /// its audit, otherwise a New Skill draft. Call after `refresh()`, so both lists are current.
    @discardableResult
    public func request(skill name: String, why: String) -> SkillRequestRoute {
        if skills.contains(where: { $0.name == name }) {
            requestedSkill = name
            draft = nil
            return .installed
        }
        if inbox.contains(where: { $0.name == name }) {
            requestedSkill = name
            draft = nil
            return .inbox
        }
        let goal = "A skill that can \(why.trimmingCharacters(in: .whitespacesAndNewlines)), requested from a HOL "
            + "blueprint's gap (HOL Terminal, Choice 1). It is used by \(DisplayNames.agent(.neo)) and its crew in the \(DisplayNames.agent(.neo)) session."
        draft = SkillDraft(name: name, spec: Specification.template.replacingOccurrences(of: "## Goal\n",
                                                                                          with: "## Goal\n\(goal)\n"))
        requestedSkill = nil
        return .build
    }
    public private(set) var agents: [AgentInfo] = []
    public private(set) var agentInbox: [AgentInfo] = []
    public private(set) var retiredAgents: [AgentInfo] = []
    /// Governance evidence rendered by the Workstation.  It is fetched from the existing
    /// read-only health endpoint and never grants registry authority.
    public private(set) var agentHealth: AgentGovernanceHealth?
    public private(set) var agentError: String?
    public private(set) var tasks: [TaskInfo] = []
    public private(set) var status: SystemStatus?
    /// The Improvement Scout's last report (a failed read keeps the last one).
    public internal(set) var scout: ScoutReport?
    public private(set) var developer: DeveloperInfo?
    public var selectedTaskID: String? {
        didSet { if selectedTaskID != oldValue { Task { await loadSelected() } } }
    }
    public private(set) var selected: TaskInfo?
    /// The build shown in the detail pane (instead of an Audit Card).
    public var selectedBuildID: String?
    public private(set) var lastError: String?
    public private(set) var lastNotice: String? = nil
    /// A decision that took effect but whose audit entry couldn't be saved (the server's 507). Kept
    /// until the next decision: refresh(), which polls every second during an audit, never clears it
    /// (Aura's condition, 2026-12-13: the user must see it).
    public private(set) var unrecordedDecision: String?
    /// The last clean copy made, shown until the user closes it.
    public private(set) var cleaned: CleanCopyInfo?
    public private(set) var isCleaning = false
    /// Why the last build couldn't start (shown in the New Skill sheet).
    public private(set) var buildError: String?

    public var builds: [BuildInfo] { developer?.builds ?? [] }
    /// Work a restart interrupted: builds (Retry or Dismiss) and vault jobs (Dismiss).
    public var recovery: [RecoveryItem] { developer?.recovery ?? [] }
    public var engines: [EngineInfo] { developer?.engines ?? EngineInfo.known }
    public var selectedBuild: BuildInfo? { selectedBuildID.flatMap { id in builds.first { $0.id == id } } }
    /// The Audits list is an action queue, not history. Completed decisions are in the audit log;
    /// only work that is running, needs a decision, or needs a failure diagnosis stays visible.
    public var visibleTasks: [TaskInfo] {
        // "approved": a field note the user approved, whose command to apply it is still to be run (F7)
        tasks.filter { !$0.isDiscarded && ($0.isRunning || $0.awaitsDecision || $0.stage == "failed" || $0.stage == "approved") }
    }
    /// Called after anything that can change alerts (so the menu bar updates at once).
    @ObservationIgnored public var onAlertsChanged: () -> Void = {}
    /// A successful explicit deployment may make another open surface's approved-skill view stale.
    /// The receiver chooses the narrow refresh; Workshop never owns or mutates that other state.
    @ObservationIgnored public var onDeployed: () -> Void = {}

    public var alerts: [SkillAlert] { status?.alerts ?? [] }

    @ObservationIgnored private let transport: () -> (any AuraTransport)?
    @ObservationIgnored private var polling: Task<Void, Never>?

    public init(transport: @escaping () -> (any AuraTransport)?) {
        self.transport = transport
    }

    /// For previews and snapshot tests.
    public init(skills: [SkillInfo] = [], inbox: [InboxItem] = [], agents: [AgentInfo] = [], agentInbox: [AgentInfo] = [], retiredAgents: [AgentInfo] = [], agentHealth: AgentGovernanceHealth? = nil, tasks: [TaskInfo] = [], selected: TaskInfo? = nil,
                status: SystemStatus? = nil, developer: DeveloperInfo? = nil, selectedBuildID: String? = nil) {
        transport = { nil }
        self.skills = skills
        self.inbox = inbox
        self.agents = agents
        self.agentInbox = agentInbox
        self.retiredAgents = retiredAgents
        self.agentHealth = agentHealth
        self.tasks = tasks
        self.selected = selected
        selectedTaskID = selected?.id
        self.status = status
        self.developer = developer
        self.selectedBuildID = selectedBuildID
    }

    /// Show a task's Audit Card or a build ("b-…"), e.g. from the chat or the menu bar.
    public func select(_ id: String) {
        if id.hasPrefix("b-") {
            selectedBuildID = id
            selectedTaskID = nil
            selected = nil
        } else {
            selectedBuildID = nil
            selectedTaskID = id
        }
    }

    public func refresh() async {
        guard let t = transport() else { return }
        do {
            let overview = try await t.skills()
            skills = overview.installed
            inbox = overview.inbox
            let agentOverview = try await t.agents()
            agents = agentOverview.installed
            agentInbox = agentOverview.inbox
            retiredAgents = agentOverview.retired ?? []
            tasks = try await t.tasks()
            status = try? await t.status()
            if let health = try? await t.health() {
                agentHealth = health.governanceHealth?.agent
            } else {
                agentHealth = nil
            }
            developer = try? await t.developer()
            if let report = try? await t.scout() { scout = report }
            lastError = nil
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
        await loadSelected()
        if isBusy { startPolling() }
    }

    /// Something is in progress that the Workshop should follow live.
    public var isBusy: Bool { tasks.contains(where: \.isRunning) || builds.contains(where: \.isRunning) }

    /// The New Skill / Improve sheet's Build button: the user's click, with the specification,
    /// the Developer, the limits and what leaves this Mac in view, is the approval. Returns
    /// whether the build started.
    public func startBuild(_ request: BuildRequest) async -> Bool {
        guard let t = transport() else { return false }
        do {
            let build = try await t.startBuild(request)
            buildError = nil
            await refresh()
            select(build.id)
            onAlertsChanged()  // the menu bar follows the build, to say when it's ready
            return true
        } catch let AuraClientError.http(_, message) {
            buildError = message
        } catch {
            buildError = FriendlyMessage.describe(error)
        }
        return false
    }

    public func clearBuildError() { buildError = nil }

    public func stopBuild(_ id: String) async {
        await act { _ = try await $0.stopBuild(id) }
    }

    /// Retry an interrupted build: the same specification, Developer and limits (the user's click).
    public func retry(_ id: String) async {
        guard let t = transport() else { return }
        do {
            let build = try await t.retryBuild(id)
            await refresh()
            select(build.id)
            onAlertsChanged()
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    public func dismissRecovery(_ id: String) async {
        await act { try await $0.dismissRecovery(id) }
    }

    /// From a ready build to its Audit Card (Code Review).
    public func review(_ build: BuildInfo) {
        guard let task = build.taskId else { return }
        select(task)
    }

    public func propose(_ skill: String) async {
        guard let t = transport() else { return }
        do {
            let task = try await t.propose(skill)
            await refresh()
            selectedTaskID = task.id
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    /// Audit an installed, unchanged skill again. Its card appears like any other; approving it makes
    /// the approval anew and installs nothing.
    public func auditAgain(_ skill: String) async {
        guard let t = transport() else { return }
        do {
            let task = try await t.auditAgain(skill)
            await refresh()
            selectedTaskID = task.id
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    /// Copy an approved, enabled live skill into the Skills Inbox with a declarative HOL block.
    /// The server keeps it out of the live registry until the ordinary audit and human decision.
    public func prepareHOLSession(_ skill: String) async {
        guard let t = transport() else { return }
        do {
            let result = try await t.prepareHOLSession(skill)
            lastNotice = "\(result.name) \(result.version) is staged in Skills Inbox. Audit and approve it before refreshing HOL."
            lastError = nil
            await refresh()
        } catch {
            lastError = FriendlyMessage.describe(error)
            lastNotice = nil
        }
    }

    /// An agent import follows the same shadow-audit and explicit deployment path as a skill.
    /// Ask for a module to join the approved list. Its audit opens as a card of its own, for the user's decision.
    public func requestModule(_ finding: Finding) async {
        guard let t = transport(), let wanted = finding.requested else { return }
        do {
            let task = try await t.requestModule(wanted.name, version: wanted.version)
            await refresh()
            selectedTaskID = task.id
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    public func proposeAgent(_ name: String) async {
        guard let t = transport() else { return }
        do {
            let task = try await t.proposeAgent(name)
            await refresh()
            selectedTaskID = task.id
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    /// Create or quarantine an import only after the user submits this form. It still needs an
    /// independent audit and an explicit Approve & Deploy decision before recognition.
    public func createAgent(_ request: AgentCandidateRequest, imported: Bool) async -> Bool {
        guard let t = transport() else { return false }
        do {
            _ = try await t.createAgent(request, imported: imported)
            agentError = nil
            await refresh()
            return true
        } catch {
            agentError = FriendlyMessage.describe(error)
            return false
        }
    }

    public func clearAgentError() { agentError = nil }

    public func suspendAgent(_ name: String) async {
        await agentAction { try await $0.suspendAgent(name, reason: "suspected_breach") }
    }

    public func retireAgent(_ name: String) async {
        await agentAction { try await $0.retireAgent(name, reason: "user_retirement") }
    }

    public func revalidateAgent(_ name: String) async {
        guard let t = transport() else { return }
        do {
            let task = try await t.revalidateAgent(name)
            await refresh()
            selectedTaskID = task.id
        } catch {
            agentError = FriendlyMessage.describe(error)
        }
    }

    private func agentAction(_ action: (any AuraTransport) async throws -> AgentInfo) async {
        guard let t = transport() else { return }
        do {
            _ = try await action(t)
            agentError = nil
            await refresh()
        } catch {
            agentError = FriendlyMessage.describe(error)
        }
    }

    /// The Audit Card decision. Deploy only ever follows an explicit approve.
    public func decide(approve: Bool) async {
        guard let t = transport(), let id = selected?.id else { return }
        unrecordedDecision = nil
        do {
            let decided = try await t.decide(id, approve: approve)
            await refresh()
            if approve && decided.stage == "deployed" { onDeployed() }
            // An approved field note stays open: its card now says which command writes it (F7).
            if decided.stage == "approved" { selected = decided; return }
            // A completed deployment/rejection is deliberately removed from the action queue.
            selectedTaskID = nil
            selected = nil
        } catch where Self.tookEffect(error) {
            await refresh()  // done, only unrecorded: the card closes and the server's text is shown
            selectedTaskID = nil
            selected = nil
            unrecordedDecision = FriendlyMessage.describe(error)  // shown by the Workshop and the Workstation
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    /// The server's 507: the decision took effect, but its audit entry couldn't be saved.
    static func tookEffect(_ error: Error) -> Bool {
        if case let .http(status, _)? = error as? AuraClientError { return status == 507 }
        return false
    }

    /// Requests cancellation. The server stops at the next safe checkpoint and never installs a skill.
    /// Replace a blocked candidate with a clean copy. It waits in the inbox: the user starts its audit.
    public func cleanCopy(_ id: String) async {
        guard let t = transport(), !isCleaning else { return }
        isCleaning = true
        defer { isCleaning = false }
        do {
            cleaned = try await t.cleanCopy(id)
            selectedTaskID = nil
            selected = nil
            await refresh()
        } catch where Self.tookEffect(error) {  // done, only unrecorded: the card closes and the server's text is shown
            selectedTaskID = nil
            selected = nil
            await refresh()
            unrecordedDecision = FriendlyMessage.describe(error)
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    public func closeCleaned() { cleaned = nil }

    public func cancelAudit(_ id: String) async {
        await act { _ = try await $0.cancelAudit(id) }
    }

    public func setEnabled(_ skill: String, _ enabled: Bool) async {
        guard let t = transport() else { return }
        do {
            try await t.toggleSkill(skill, enabled: enabled)
            await refresh()
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    /// Remove an installed skill (the Continuous Audit's alert, or the Workshop's Uninstall, after the
    /// user's yes). The built-in session is never removed; the server refuses it too. HOL refreshes,
    /// so a removed session leaves its picker.
    public func uninstall(_ skill: String) async {
        guard skill != SkillInfo.builtinSession else {
            lastError = "\(skill) is the built-in session every HOL launch runs on, so it can't be uninstalled."
            return
        }
        guard let t = transport() else { return }
        unrecordedDecision = nil
        do {
            try await t.uninstall(skill)
            lastError = nil
            lastNotice = "\(skill) is uninstalled."
            await refresh()
            onAlertsChanged()
            onDeployed()
        } catch where Self.tookEffect(error) {
            await refresh()  // removed, only unrecorded: the skill leaves the list and HOL
            onAlertsChanged()
            onDeployed()
            unrecordedDecision = FriendlyMessage.describe(error)
            lastNotice = nil
        } catch {
            lastError = FriendlyMessage.describe(error)
            lastNotice = nil
        }
    }

    /// ... or keep it, switched off, and stop the alert.
    public func keep(_ skill: String) async {
        await act { try await $0.keepFlagged(skill) }
    }

    /// The user picks one of the Scout's items: the goal to start from comes back, and nothing is started.
    /// Nil when the server didn't take it.
    public func pickScoutItem(_ key: String) async -> String? {
        guard let t = transport() else { return nil }
        do {
            let answer = try await t.decideScout(key, adopt: true)
            scout = answer
            lastError = nil
            return answer.goal
        } catch {
            lastError = FriendlyMessage.describe(error)
            return nil
        }
    }

    /// The user dismisses one of the Scout's items: it leaves the report and is not listed again.
    public func dismissScoutItem(_ key: String) async {
        guard let t = transport() else { return }
        do {
            scout = try await t.decideScout(key, adopt: false)
            lastError = nil
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    /// The user switches one of the Scout's sources off or on. It takes effect at the next report.
    public func switchScoutSource(_ source: String, on: Bool) async {
        guard let t = transport() else { return }
        do {
            scout = try await t.switchScoutSource(source, on: on)
            lastError = nil
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    /// Re-check every installed skill against PyPI and OSV now, then show the result.
    public func checkNow() async {
        await act { try await $0.auditNow() }
        for _ in 0..<60 where status?.continuousAudit?.running == true {
            try? await Task.sleep(for: .seconds(1))
            await refresh()
        }
        onAlertsChanged()
    }

    private func act(_ action: (any AuraTransport) async throws -> Void) async {
        guard let t = transport() else { return }
        do {
            try await action(t)
            await refresh()
            onAlertsChanged()
        } catch {
            lastError = FriendlyMessage.describe(error)
        }
    }

    private func loadSelected() async {
        guard let id = selectedTaskID, let t = transport() else { return }
        selected = try? await t.task(id)
    }

    private func startPolling() {
        guard polling == nil else { return }
        polling = Task { [weak self] in
            while let self, !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                await self.refresh()
                if !self.isBusy { break }
            }
            self?.polling = nil
        }
    }
}

/// What the Audit Card says for each kind of task. A field note (F7) is approved, never deployed:
/// Aura's server writes nothing in the repository, and the card must not suggest it does.
public enum WorkshopWording {
    public static func approve(kind: String?) -> String {
        switch kind {
        case "field_note": "Approve Note"
        case "module": "Add to the List"
        default: "Approve & Deploy"
        }
    }

    public static func waiting(kind: String?) -> String {
        switch kind {
        case "field_note": "Approving records your decision only. Aura writes nothing in the repository; scripts/field-notes.py apply does."
        case "module": "Every skill may then use it. Afterwards, reject the skill's blocked card and audit the skill again."
        default: "Nothing is installed until you approve."
        }
    }

    public static func title(_ task: TaskInfo) -> String {
        switch task.kind {
        case "skill_edit": "Edited: \(task.skill)"
        case "field_note": "Field note: \(task.skill)"
        case "module": "Module: \(task.skill)"
        default: task.skill
        }
    }

    public static func blocked(kind: String?) -> String {
        switch kind {
        case "agent": "This agent candidate is blocked and can't be recognized."
        case "field_note": "This field note is blocked and can't be approved."
        case "module": "This module is blocked and can't be added to the list."
        default: "This skill is blocked and can't be deployed."
        }
    }
}
