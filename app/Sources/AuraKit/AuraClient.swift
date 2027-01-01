import Foundation

/// What the chat UI needs from the server. `AuraClient` is the real one; tests use a fake.
public protocol AuraTransport: ComputerChannel {
    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error>
    /// A message the user handed to a Developer in the chat box ("claude" or "codex"; nil: Aura decides).
    func chat(_ text: String, developer: String?) -> AsyncThrowingStream<AuraEvent, Error>
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error>
    /// The same, where an answer can approve with edits (the Specification Approval card).
    func approve(decisions: [ApprovalDecision]) -> AsyncThrowingStream<AuraEvent, Error>
    /// The same, naming the request on the card that was pressed: the server refuses any other.
    func approve(decisions: [ApprovalDecision], approvalID: String?) -> AsyncThrowingStream<AuraEvent, Error>
    func newConversation() async throws
    /// Files dropped into ChatView (T4): copy them into the Vault, or let Aura read them where they are.
    func attachFiles(_ paths: [String], mode: DropMode) async throws -> [DroppedFileResult]
    func warmup() async throws
    /// The chat box picked this model: load it now (and unload llama-server's model if it's another).
    func prepareModel(_ choice: ModelChoice) async throws
    func health() async throws -> Health
    func settings() async throws -> AppSettings
    func models() async throws -> ModelCatalog
    func updateModels(_ update: ModelRoutingUpdate) async throws -> ModelCatalog
    func updateCodingEngine(_ engine: String) async throws -> ModelCatalog
    /// Refresh the account-visible Anthropic model list after an explicit user action.
    func syncCloudModels() async throws -> ModelCatalog
    func updateSleepMode(_ mode: SleepMode) async throws -> ModelCatalog
    /// A user-confirmed download through the local Ollama daemon; never an agent action.
    func pullLocalModel(_ model: String) async throws -> ModelCatalog
    /// A user-confirmed download through Ollama or into the llama.cpp GGUF folder.
    func pullLocalModel(_ choice: ModelChoice) async throws -> ModelCatalog
    /// A user-confirmed deletion through a local model provider's manager or models folder.
    func deleteLocalModel(_ choice: ModelChoice) async throws -> ModelCatalog
    /// Install a missing local provider after the person confirms in Models → Local.
    func installProvider(_ provider: String) async throws -> LocalModels
    /// Current progress for a provider or model download.
    func downloadProgress() async throws -> DownloadProgress
    /// An explicit model applies to this Aura turn only. Developer turns do not accept it.
    func chat(_ text: String, developer: String?, model: ModelChoice?) -> AsyncThrowingStream<AuraEvent, Error>
    /// A message for Trinity on `engine` during a Neo session. The server refuses it if the session
    /// has ended, rather than handing it to that Developer (code review, 2026-12-03).
    func trinityChat(_ text: String, engine: String) -> AsyncThrowingStream<AuraEvent, Error>
    /// The planning request for the live Create session (P2). It carries no text: the server builds the
    /// request from the blueprint it stored at launch. `engine` is Trinity's, as for `trinityChat`.
    func planChat(engine: String) -> AsyncThrowingStream<AuraEvent, Error>
    /// The active model's safe composer capacity, after history and reply headroom are reserved.
    func chatInputCapacity() async throws -> ChatInputCapacity
    func registerVoices(_ voices: [VoiceInfo]) async throws
    func updateVoice(_ patch: VoicePatch) async throws -> VoiceProfile
    func resetPersona() async throws -> PersonaInfo
    func voices() async throws -> [VoiceInfo]
    func speech(_ text: String, voice: String, speed: Double) async throws -> Data
    func skills() async throws -> SkillsOverview
    func agents() async throws -> AgentsOverview
    func createAgent(_ request: AgentCandidateRequest, imported: Bool) async throws -> AgentInfo
    func suspendAgent(_ name: String, reason: String) async throws -> AgentInfo
    func revalidateAgent(_ name: String) async throws -> TaskInfo
    func retireAgent(_ name: String, reason: String) async throws -> AgentInfo
    func toggleSkill(_ name: String, enabled: Bool) async throws
    func prepareHOLSession(_ name: String) async throws -> HOLSessionCandidate
    func propose(_ skill: String) async throws -> TaskInfo
    /// Audit an installed, unchanged skill again, so its approval is made anew (the Workshop's "Audit again").
    func auditAgain(_ skill: String) async throws -> TaskInfo
    func proposeAgent(_ name: String) async throws -> TaskInfo
    func requestModule(_ name: String, version: String) async throws -> TaskInfo
    func tasks() async throws -> [TaskInfo]
    func task(_ id: String) async throws -> TaskInfo
    func decide(_ id: String, approve: Bool) async throws -> TaskInfo
    func cancelAudit(_ id: String) async throws -> TaskInfo
    func cleanCopy(_ id: String) async throws -> CleanCopyInfo
    func status() async throws -> SystemStatus
    func alerts() async throws -> AlertsInfo
    func uninstall(_ skill: String) async throws
    func keepFlagged(_ skill: String) async throws
    func auditNow() async throws
    /// The Improvement Scout's report, the user's pick or dismissal of one item, and their switch of one
    /// source (improvement-scout-design.md). The Scout itself changes nothing.
    func scout() async throws -> ScoutReport
    func decideScout(_ key: String, adopt: Bool) async throws -> ScoutReport
    func switchScoutSource(_ source: String, on: Bool) async throws -> ScoutReport
    /// The user's Off / Ask / Allowed for each capability (permissions-design.md). Only the user changes one.
    func permissions() async throws -> PermissionList
    func changePermissions(_ changes: [PermissionChange]) async throws -> PermissionList
    /// `scope`: a family's name, or "all".
    func resetPermissions(_ scope: String) async throws -> PermissionList
    /// Custom servers (Settings → Connections): the list, adding one, its review, the card's answer, removing one.
    func customServers() async throws -> CustomServerList
    /// `token`: handed over once, for the server to keep in the Keychain.
    func addCustomServer(id: String, name: String, url: String, token: String?) async throws -> ConnectionReview
    func connectionReview(_ id: String) async throws -> ConnectionReview
    func decideCustomServer(_ id: String, task: String, approve: Bool, tools: [String]) async throws -> ConnectionReview
    func removeCustomServer(_ id: String) async throws
    func developer() async throws -> DeveloperInfo
    /// A user-requested, no-write verification of the signed-in Claude Code or Codex account.
    func checkDeveloper(_ engine: String) async throws -> EngineInfo
    /// The model and effort one Developer runs on (PUT /v1/developer/{engine}/model): scope "chat" for the
    /// ChatView (Model settings), "create" for the HOL Terminal.
    func setDeveloperModel(_ engine: String, model: String, effort: String, scope: String) async throws -> EngineInfo
    func startBuild(_ request: BuildRequest) async throws -> BuildInfo
    func stopBuild(_ id: String) async throws -> BuildInfo
    func secrets() async throws -> [SecretInfo]
    func setSecret(_ name: String, value: String) async throws -> SecretInfo
    func deleteSecret(_ name: String) async throws
    func connections() async throws -> [ConnectionInfo]
    func saveConnectionCredentials(_ id: String, _ credentials: ConnectionCredentials) async throws -> ConnectionInfo
    func removeConnectionCredentials(_ id: String) async throws -> ConnectionInfo
    func connect(_ id: String, services: [String]) async throws -> SignInStart
    func checkConnection(_ id: String) async throws -> ConnectionInfo
    func disconnect(_ id: String) async throws -> ConnectionInfo
    func saveLiveTokens(_ id: String, _ tokens: LiveTokens) async throws -> ConnectionInfo
    func removeLiveTokens(_ id: String) async throws -> ConnectionInfo
    func setChat(_ id: String, _ chat: ChatSwitch) async throws -> ConnectionInfo
    /// Live messages newer than `after`, waiting up to `wait` seconds for one (a long poll).
    func messages(after: Int, wait: Int) async throws -> MessagesPage
    /// Stop the turn being streamed. Returns once the server has cleaned it up (true), or false
    /// when nothing was stopped (the caller then closes the stream, which the server treats as a stop).
    func stopTurn() async throws -> Bool
    /// Stop a turn this app didn't start (a Slack command shown from the mirror feed).
    func stopTurn(id: String) async throws -> Bool
    /// The mirror feed: every turn's frames from `after` (-1: from now). Ends after a while, or
    /// when the connection drops: call again with the last seq seen.
    func mirror(after: Int) -> AsyncThrowingStream<MirrorFrame, Error>
    /// The Observer's history: the newest audit entries, and the feed's number to follow from.
    func activity(limit: Int) async throws -> ActivityPage
    /// The Trust Ledger (T8): agent changes, newest first, filtered (empty: no filter).
    func changes(actor: String, session: String, path: String) async throws -> [ChangeRecord]
    /// One change with its earlier content and the file now.
    func change(_ id: String) async throws -> ChangeDetail
    /// Undo it. Over a later change the server answers with the newer state (`changeConflict`) until the
    /// user confirms that state (`confirmSha256`).
    func undoChange(_ id: String, confirmSha256: String?) async throws -> String
    /// Save the user's own version over the state they opened.
    func editChange(_ id: String, content: String, expectedSha256: String?) async throws -> String
    func flagChange(_ id: String, note: String) async throws
    /// What finished plans taught, and the user's decision on one entry (resolution-design.md).
    func moments(_ decision: MomentDecision) async throws -> MomentReview
    func chat(_ text: String, model: ModelChoice?, expression: TurnExpression) -> AsyncThrowingStream<AuraEvent, Error>
    func resolution() async throws -> ResolutionList
    func decideResolution(_ id: String, _ action: ResolutionAction, text: String?) async throws
    /// The review findings ranked for a session's active ticket, and the user's choice of them
    /// (`entries` nil: back to the best-ranked). review-findings-memory-design.md.
    func holFindings(_ id: String) async throws -> ReviewFindingChoice
    func chooseHOLFindings(_ id: String, entries: [String]?) async throws -> ReviewFindingChoice
    /// The Concept Ledger, and the user's decision on one concept (reflective-synthesis.md).
    func concepts() async throws -> ConceptList
    /// A saved or archived chat's messages, read without opening it (chat-read-aloud.md).
    func chatMessages(_ id: String) async throws -> [ConversationInfo.Message]
    func decideConcept(_ id: String, _ action: ConceptAction, edits: ConceptEdits?) async throws
    func corrections() async throws -> [CorrectionInfo]
    func addCorrection(text: String, scope: String, fence: String?, changes: [String]) async throws -> CorrectionInfo
    func retireCorrection(_ id: String) async throws -> CorrectionInfo
    /// Proof of Integrity: whether the ledger is intact.
    func integrity() async throws -> IntegrityReport
    /// The user's private security cases (Security T6). Refused while Neo acts in the app.
    func securityCases() async throws -> SecurityCaseList
    /// The conversation the server kept (after a restart: the history, and any approval still waiting).
    func conversation() async throws -> ConversationInfo
    /// The card that waits now, or nil: the contract's core route for it (`GET /v1/approvals/pending`),
    /// which every client has. Asked after an answer that decided nothing.
    func waitingApproval() async throws -> PendingApproval?
    /// The local models for the Models window's Local page.
    func localModels() async throws -> LocalModels
    /// One model's settings, and saving them (empty: back to its recommended values or defaults).
    func modelSettings(_ choice: ModelChoice) async throws -> ModelSettingsInfo
    func updateModelSettings(_ choice: ModelChoice, _ values: [String: JSONValue]) async throws -> ModelSettingsInfo
    /// Free the Mac's memory: unload every local model (POST /v1/models/unload). Returns their names.
    func unloadModels() async throws -> [String]
    /// The local models' disk caches and their total (GET /v1/disk-caches).
    func diskCaches() async throws -> DiskCaches
    /// Clear the chosen disk caches (POST /v1/disk-caches/clear): cached files only, never a model.
    func clearDiskCaches(_ ids: [String], listing: String?) async throws -> DiskCaches
    /// Use model advice "for this task" (scope "task") or from now on for Chat ("role"): POST /v1/advice.
    func useAdvice(id: String, scope: String) async throws
    /// The saved chats (vault Chats/), newest first, and which is open.
    func chats() async throws -> SavedChats
    /// The running plan, if any (docs/orchestration.md T5).
    func activePlan() async throws -> ActivePlan?
    /// Stop the running plan: the steps not finished are skipped (T7). Returns the plan stopped, if any.
    func stopPlan() async throws -> String?
    /// The running plan and, when none runs, the newest plan if it stopped itself (Creative Process T4).
    func planStatus() async throws -> ActivePlanReply
    /// The user's choice for a gap of the running plan: "python", "workshop" or "skip" (T7).
    func answerGap(name: String, choice: String) async throws
    /// Make a saved chat the current conversation again.
    func openChat(_ id: String) async throws -> ConversationInfo
    /// Archive or restore a saved chat transcript.
    func archiveChat(_ id: String, archived: Bool) async throws -> SavedChats
    /// Delete a saved chat transcript. Deleting the open chat starts a fresh conversation.
    func deleteChat(_ id: String) async throws -> ConversationInfo
    func retryBuild(_ id: String) async throws -> BuildInfo
    func dismissRecovery(_ id: String) async throws
    func hol() async throws -> HOLOverview
    func startHOL(_ name: String, request: HOLStart) async throws -> HOLRun
    func createHOLSavepoint(_ label: String) async throws -> HOLSavepoint
    func restoreHOLSavepoint(_ id: String) async throws -> HOLSavepoint
    func restoreHOLOriginal() async throws
    func holTerminal(_ id: String, after: Int) async throws -> HOLTerminalState
    func sendHOLCommand(_ id: String, command: String) async throws -> HOLTerminalState
    func sendHOLMessage(_ id: String, message: String, stagedPath: String?) async throws -> HOLMessageResult
    /// `override`: the user's reason to ship files that aren't the reviewed revision (W8b); empty
    /// otherwise. Without one, such an Allow is refused with `AuraClientError.shipRefused`.
    func decideHOLChanges(_ id: String, allowed: [Bool], seen: [String], override: String) async throws -> HOLMessageResult
    func decideKeptHOL(_ id: String, allowed: [Bool], seen: [String], override: String) async throws -> HOLMessageResult
    /// H7: Hold the live session's pending files for Neo's next turn (no Allow, no Deny).
    func holdHOLChanges(_ id: String) async throws -> HOLMessageResult
    /// The review card: drop every flagged pending file and reopen the ticket with the flags as the reason.
    func sendBackHOLChanges(_ id: String) async throws -> HOLMessageResult
    func returnHOLTicket(_ id: String) async throws -> HOLMessageResult
    /// The plan card's content for a running session, and the user's answer to it (P3/P4).
    func holPlan(_ id: String) async throws -> HOLPlanAnswer
    func clarifyHOLPlan(_ id: String, intent: CreateIntent, answer: String) async throws -> HOLPlanAnswer
    func decideBoundPlan(_ id: String, digest: String, approve: Bool, ack: String, needs: String) async throws -> HOLMessageResult
    func decideHOLPlan(_ id: String, digest: String, approve: Bool) async throws -> HOLMessageResult
    /// P6: the user's answer to the acceptance-test card, with what Create should change on a Deny.
    func decideHOLAcceptance(_ id: String, digest: String, approve: Bool, note: String) async throws -> HOLMessageResult
    /// P9: the user's answer between two cycles of a goal.
    func answerHOLGoal(_ id: String, ack: String, answer: String) async throws -> HOLMessageResult
    func holGoalToAbandon(_ id: String) async throws -> GoalToAbandon
    func abandonHOLGoal(_ id: String, _ shown: GoalToAbandon) async throws -> HOLMessageResult
    func holHistory() async throws -> HOLHistory
    /// S6: the sandbox's state, and Check again for one session's journal (returns the job's id, to poll).
    /// `timeout`: the most this read may take, in seconds (10 at most while a wait is on).
    func holSandbox(timeout: TimeInterval) async throws -> HOLSandboxState
    func checkHOLSandboxAgain(_ session: String) async throws -> String
    func setHOLRemote(_ url: String) async throws -> HOLHistory
    /// Dozer's pre-push checks (W8b): what the user sees before pressing Push.
    func holHistoryCheck() async throws -> HOLPushCheck
    /// `confirm`: the full hashes of the listed commits the user confirmed. A stale or partial
    /// list is refused with `AuraClientError.pushCheck` and the current list.
    func pushHOLHistory(confirm: [String]) async throws -> HOLHistory
    func discardKeptHOL(_ id: String) async throws
    func stopHOLTerminal(_ id: String) async throws -> HOLTerminalState
    /// Phase 5 (Neo's computer use): the session's grant, and the user's explicit moves of it.
    func holComputer(_ id: String) async throws -> HOLComputerGrant
    func moveHOLComputer(_ id: String, action: String, apps: [HOLComputerGrant.App]) async throws -> HOLComputerGrant
    /// Neo's belief level for this session (the user's control only); returns the level the server set.
    func setHOLBelief(_ id: String, level: String) async throws -> HOLBeliefReply
    /// Choice 1 · Goal and Blueprint: Aura's proposal for a goal (and the staged source, described).
    func proposeHOLBlueprint(goal: String, stagedPath: String?) async throws -> NeoBlueprint
    /// The approved, enabled team skills a blueprint may name.
    func holSkills() async throws -> [HOLSkillInfo]
    /// The HOL window opened: load Aura's startup model now, so Choice 1's proposal doesn't wait for it.
    func prepareStartupModel() async throws
    /// The user's Add to session: one approved skill joins the running blueprint.
    func addHOLSkill(_ id: String, name: String) async throws -> NeoOrchestrationState?
    /// The Web Reader (Firecrawl Local): the sites the user approved, and the ones Neo or Trinity
    /// are waiting to read; the user's answer to one (Deny unless `allow`); removing an approval.
    func webSites() async throws -> WebSites
    func decideSite(_ requestID: String, allow: Bool) async throws
    /// The searches Aura's session is waiting to make, and the user's answer to one (Deny unless `allow`).
    func webSearches() async throws -> WebSearches
    /// Stage J: the project the open chat is about, for the panel beside the chat, or none.
    func journey() async throws -> Journey?
    func decideSearch(_ requestID: String, allow: Bool) async throws
    func removeSite(_ host: String) async throws
    /// HOL Phase 4: crawl up to 50 pages under `url` into Neo's Incoming folder, as a staged source.
    /// With a `goal`, the pages whose addresses match it best are the ones staged ("" for none).
    func stageSite(_ url: String, goal: String) async throws -> StagedSite
    /// S5: Neo's image pull cards waiting for the user, and the answer to one (Deny unless `allow`; an
    /// Allow names the pull card's digest, none on the lookup card).
    func sandboxPulls() async throws -> [SandboxPullRequest]
    func decidePull(_ requestID: String, allow: Bool, digest: String?) async throws
}

/// The user's choice for files dropped from outside the Vault (T4). Cancel sends nothing.
public enum DropMode: String, Codable, Sendable {
    case copy  // into the Vault's Dropped/YYYY-MM-DD/
    case read  // read-only, where it is, for this conversation
}

/// What the server did with one dropped file: "vault" (already there), "copied", "granted" or "refused".
public struct DroppedFileResult: Codable, Sendable, Equatable {
    public let path: String
    public let status: String
    public let vaultPath: String?
    public let grantedPath: String?
    public let reason: String?

    public init(path: String, status: String, vaultPath: String? = nil, grantedPath: String? = nil, reason: String? = nil) {
        self.path = path
        self.status = status
        self.vaultPath = vaultPath
        self.grantedPath = grantedPath
        self.reason = reason
    }
}

/// Defaults so test fakes only implement what they exercise.
extension AuraTransport {
    public func attachFiles(_ paths: [String], mode: DropMode) async throws -> [DroppedFileResult] {
        throw AuraClientError.badResponse
    }
    public func chat(_ text: String, developer: String?) -> AsyncThrowingStream<AuraEvent, Error> { chat(text) }
    public func settings() async throws -> AppSettings { throw AuraClientError.badResponse }
    public func prepareModel(_ choice: ModelChoice) async throws {}
    public func models() async throws -> ModelCatalog { throw AuraClientError.badResponse }
    public func updateModels(_ update: ModelRoutingUpdate) async throws -> ModelCatalog { throw AuraClientError.badResponse }
    public func updateCodingEngine(_ engine: String) async throws -> ModelCatalog { throw AuraClientError.badResponse }
    public func syncCloudModels() async throws -> ModelCatalog { throw AuraClientError.badResponse }
    public func updateSleepMode(_ mode: SleepMode) async throws -> ModelCatalog { throw AuraClientError.badResponse }
    public func pullLocalModel(_ model: String) async throws -> ModelCatalog { throw AuraClientError.badResponse }
    public func pullLocalModel(_ choice: ModelChoice) async throws -> ModelCatalog {
        try await pullLocalModel(choice.model)
    }
    public func deleteLocalModel(_ choice: ModelChoice) async throws -> ModelCatalog { throw AuraClientError.badResponse }
    public func installProvider(_ provider: String) async throws -> LocalModels { throw AuraClientError.badResponse }
    public func downloadProgress() async throws -> DownloadProgress { throw AuraClientError.badResponse }
    public func chat(_ text: String, developer: String?, model: ModelChoice?) -> AsyncThrowingStream<AuraEvent, Error> {
        chat(text, developer: developer)
    }
    public func chatInputCapacity() async throws -> ChatInputCapacity { throw AuraClientError.badResponse }
    public func registerVoices(_ voices: [VoiceInfo]) async throws {}
    public func updateVoice(_ patch: VoicePatch) async throws -> VoiceProfile { throw AuraClientError.badResponse }
    public func resetPersona() async throws -> PersonaInfo { throw AuraClientError.badResponse }
    public func voices() async throws -> [VoiceInfo] { [] }
    public func speech(_ text: String, voice: String, speed: Double) async throws -> Data { throw AuraClientError.badResponse }
    public func skills() async throws -> SkillsOverview { SkillsOverview(installed: [], inbox: []) }
    public func agents() async throws -> AgentsOverview { AgentsOverview(installed: [], inbox: []) }
    public func createAgent(_ request: AgentCandidateRequest, imported: Bool) async throws -> AgentInfo { throw AuraClientError.badResponse }
    public func suspendAgent(_ name: String, reason: String) async throws -> AgentInfo { throw AuraClientError.badResponse }
    public func revalidateAgent(_ name: String) async throws -> TaskInfo { throw AuraClientError.badResponse }
    public func retireAgent(_ name: String, reason: String) async throws -> AgentInfo { throw AuraClientError.badResponse }
    public func toggleSkill(_ name: String, enabled: Bool) async throws {}
    public func prepareHOLSession(_ name: String) async throws -> HOLSessionCandidate { throw AuraClientError.badResponse }
    public func propose(_ skill: String) async throws -> TaskInfo { throw AuraClientError.badResponse }
    public func auditAgain(_ skill: String) async throws -> TaskInfo { throw AuraClientError.badResponse }
    public func proposeAgent(_ name: String) async throws -> TaskInfo { throw AuraClientError.badResponse }
    public func requestModule(_ name: String, version: String) async throws -> TaskInfo { throw AuraClientError.badResponse }
    public func tasks() async throws -> [TaskInfo] { [] }
    public func task(_ id: String) async throws -> TaskInfo { throw AuraClientError.badResponse }
    public func decide(_ id: String, approve: Bool) async throws -> TaskInfo { throw AuraClientError.badResponse }
    public func cancelAudit(_ id: String) async throws -> TaskInfo { throw AuraClientError.badResponse }
    public func cleanCopy(_ id: String) async throws -> CleanCopyInfo { throw AuraClientError.badResponse }
    public func status() async throws -> SystemStatus { throw AuraClientError.badResponse }
    public func alerts() async throws -> AlertsInfo { AlertsInfo(alerts: [], continuousAudit: AuditClock()) }
    public func uninstall(_ skill: String) async throws {}
    public func keepFlagged(_ skill: String) async throws {}
    public func auditNow() async throws {}
    public func scout() async throws -> ScoutReport { ScoutReport() }
    public func decideScout(_ key: String, adopt: Bool) async throws -> ScoutReport { throw AuraClientError.badResponse }
    public func switchScoutSource(_ source: String, on: Bool) async throws -> ScoutReport { throw AuraClientError.badResponse }
    public func permissions() async throws -> PermissionList { PermissionList() }
    public func changePermissions(_ changes: [PermissionChange]) async throws -> PermissionList { throw AuraClientError.badResponse }
    public func resetPermissions(_ scope: String) async throws -> PermissionList { throw AuraClientError.badResponse }
    public func customServers() async throws -> CustomServerList { CustomServerList() }
    public func addCustomServer(id: String, name: String, url: String, token: String?) async throws -> ConnectionReview {
        throw AuraClientError.badResponse
    }
    public func connectionReview(_ id: String) async throws -> ConnectionReview { throw AuraClientError.badResponse }
    public func decideCustomServer(_ id: String, task: String, approve: Bool, tools: [String]) async throws -> ConnectionReview {
        throw AuraClientError.badResponse
    }
    public func removeCustomServer(_ id: String) async throws { throw AuraClientError.badResponse }
    public func approve(decisions: [ApprovalDecision]) -> AsyncThrowingStream<AuraEvent, Error> {
        approve(decisions.map(\.approved))
    }
    public func approve(decisions: [ApprovalDecision], approvalID: String?) -> AsyncThrowingStream<AuraEvent, Error> {
        let edited = decisions.contains { if case .allowEdited = $0 { true } else { false } }
        return edited ? approve(decisions: decisions) : approve(decisions.map(\.approved))
    }
    public func developer() async throws -> DeveloperInfo { throw AuraClientError.badResponse }
    public func checkDeveloper(_ engine: String) async throws -> EngineInfo { throw AuraClientError.badResponse }
    public func setDeveloperModel(_ engine: String, model: String, effort: String, scope: String) async throws -> EngineInfo {
        throw AuraClientError.badResponse
    }
    public func startBuild(_ request: BuildRequest) async throws -> BuildInfo { throw AuraClientError.badResponse }
    public func stopBuild(_ id: String) async throws -> BuildInfo { throw AuraClientError.badResponse }
    public func secrets() async throws -> [SecretInfo] { [] }
    public func setSecret(_ name: String, value: String) async throws -> SecretInfo { throw AuraClientError.badResponse }
    public func deleteSecret(_ name: String) async throws {}
    public func connections() async throws -> [ConnectionInfo] { [] }
    public func saveConnectionCredentials(_ id: String, _ credentials: ConnectionCredentials) async throws -> ConnectionInfo {
        throw AuraClientError.badResponse
    }
    public func removeConnectionCredentials(_ id: String) async throws -> ConnectionInfo { throw AuraClientError.badResponse }
    public func connect(_ id: String, services: [String]) async throws -> SignInStart { throw AuraClientError.badResponse }
    public func checkConnection(_ id: String) async throws -> ConnectionInfo { throw AuraClientError.badResponse }
    public func disconnect(_ id: String) async throws -> ConnectionInfo { throw AuraClientError.badResponse }
    public func saveLiveTokens(_ id: String, _ tokens: LiveTokens) async throws -> ConnectionInfo { throw AuraClientError.badResponse }
    public func removeLiveTokens(_ id: String) async throws -> ConnectionInfo { throw AuraClientError.badResponse }
    public func setChat(_ id: String, _ chat: ChatSwitch) async throws -> ConnectionInfo { throw AuraClientError.badResponse }
    public func messages(after: Int, wait: Int) async throws -> MessagesPage { MessagesPage(messages: [], latest: after) }
    public func stopTurn() async throws -> Bool { false }
    public func stopTurn(id: String) async throws -> Bool { false }
    public func mirror(after: Int) -> AsyncThrowingStream<MirrorFrame, Error> {
        AsyncThrowingStream { $0.finish() }
    }
    public func activity(limit: Int) async throws -> ActivityPage { ActivityPage(entries: [], latest: -1) }
    public func changes(actor: String, session: String, path: String) async throws -> [ChangeRecord] { [] }
    public func change(_ id: String) async throws -> ChangeDetail { throw AuraClientError.badResponse }
    public func undoChange(_ id: String, confirmSha256: String?) async throws -> String { throw AuraClientError.badResponse }
    public func editChange(_ id: String, content: String, expectedSha256: String?) async throws -> String {
        throw AuraClientError.badResponse
    }
    public func flagChange(_ id: String, note: String) async throws { throw AuraClientError.badResponse }
    public func moments(_ decision: MomentDecision) async throws -> MomentReview { throw AuraClientError.badResponse }
    public func chat(_ text: String, model: ModelChoice?, expression: TurnExpression) -> AsyncThrowingStream<AuraEvent, Error> {
        chat(text, developer: nil, model: model)
    }
    public func resolution() async throws -> ResolutionList { ResolutionList() }
    public func holFindings(_ id: String) async throws -> ReviewFindingChoice { ReviewFindingChoice() }
    public func chooseHOLFindings(_ id: String, entries: [String]?) async throws -> ReviewFindingChoice { throw AuraClientError.badResponse }
    public func concepts() async throws -> ConceptList { ConceptList() }
    public func chatMessages(_ id: String) async throws -> [ConversationInfo.Message] { throw AuraClientError.badResponse }
    public func decideConcept(_ id: String, _ action: ConceptAction, edits: ConceptEdits?) async throws { throw AuraClientError.badResponse }
    public func decideResolution(_ id: String, _ action: ResolutionAction, text: String?) async throws { throw AuraClientError.badResponse }
    public func corrections() async throws -> [CorrectionInfo] { [] }
    public func addCorrection(text: String, scope: String, fence: String?, changes: [String]) async throws -> CorrectionInfo {
        throw AuraClientError.badResponse
    }
    public func retireCorrection(_ id: String) async throws -> CorrectionInfo { throw AuraClientError.badResponse }
    public func integrity() async throws -> IntegrityReport { throw AuraClientError.badResponse }
    public func securityCases() async throws -> SecurityCaseList { throw AuraClientError.badResponse }
    public func conversation() async throws -> ConversationInfo { throw AuraClientError.badResponse }
    public func waitingApproval() async throws -> PendingApproval? { try await conversation().pending }
    public func chats() async throws -> SavedChats { throw AuraClientError.badResponse }
    public func activePlan() async throws -> ActivePlan? { nil }
    public func stopPlan() async throws -> String? { nil }
    public func localModels() async throws -> LocalModels { throw AuraClientError.badResponse }
    public func modelSettings(_ choice: ModelChoice) async throws -> ModelSettingsInfo { throw AuraClientError.badResponse }
    public func updateModelSettings(_ choice: ModelChoice, _ values: [String: JSONValue]) async throws -> ModelSettingsInfo {
        throw AuraClientError.badResponse
    }
    public func openChat(_ id: String) async throws -> ConversationInfo { throw AuraClientError.badResponse }
    public func archiveChat(_ id: String, archived: Bool) async throws -> SavedChats { throw AuraClientError.badResponse }
    public func deleteChat(_ id: String) async throws -> ConversationInfo { throw AuraClientError.badResponse }
    public func unloadModels() async throws -> [String] { [] }
    public func diskCaches() async throws -> DiskCaches { throw AuraClientError.badResponse }
    public func clearDiskCaches(_ ids: [String], listing: String?) async throws -> DiskCaches { throw AuraClientError.badResponse }
    public func useAdvice(id: String, scope: String) async throws { throw AuraClientError.badResponse }
    public func retryBuild(_ id: String) async throws -> BuildInfo { throw AuraClientError.badResponse }
    public func dismissRecovery(_ id: String) async throws {}
    public func hol() async throws -> HOLOverview { throw AuraClientError.badResponse }
    public func startHOL(_ name: String, request: HOLStart) async throws -> HOLRun { throw AuraClientError.badResponse }
    public func createHOLSavepoint(_ label: String) async throws -> HOLSavepoint { throw AuraClientError.badResponse }
    public func restoreHOLSavepoint(_ id: String) async throws -> HOLSavepoint { throw AuraClientError.badResponse }
    public func restoreHOLOriginal() async throws {}
    public func holTerminal(_ id: String, after: Int) async throws -> HOLTerminalState { throw AuraClientError.badResponse }
    public func sendHOLCommand(_ id: String, command: String) async throws -> HOLTerminalState { throw AuraClientError.badResponse }
    public func sendHOLMessage(_ id: String, message: String, stagedPath: String?) async throws -> HOLMessageResult { throw AuraClientError.badResponse }
    public func decideHOLChanges(_ id: String, allowed: [Bool], seen: [String], override: String) async throws -> HOLMessageResult { throw AuraClientError.badResponse }
    public func decideKeptHOL(_ id: String, allowed: [Bool], seen: [String], override: String) async throws -> HOLMessageResult { throw AuraClientError.badResponse }
    public func holdHOLChanges(_ id: String) async throws -> HOLMessageResult { throw AuraClientError.badResponse }
    public func sendBackHOLChanges(_ id: String) async throws -> HOLMessageResult { throw AuraClientError.badResponse }
    public func returnHOLTicket(_ id: String) async throws -> HOLMessageResult { throw AuraClientError.badResponse }
    public func holPlan(_ id: String) async throws -> HOLPlanAnswer { HOLPlanAnswer(plan: nil) }
    public func clarifyHOLPlan(_ id: String, intent: CreateIntent, answer: String) async throws -> HOLPlanAnswer {
        throw AuraClientError.badResponse
    }
    public func decideBoundPlan(_ id: String, digest: String, approve: Bool, ack: String, needs: String) async throws -> HOLMessageResult {
        throw AuraClientError.badResponse
    }
    public func decideHOLPlan(_ id: String, digest: String, approve: Bool) async throws -> HOLMessageResult { throw AuraClientError.badResponse }
    public func decideHOLAcceptance(_ id: String, digest: String, approve: Bool, note: String) async throws -> HOLMessageResult {
        throw AuraClientError.badResponse
    }
    public func answerHOLGoal(_ id: String, ack: String, answer: String) async throws -> HOLMessageResult {
        throw AuraClientError.badResponse
    }
    public func holGoalToAbandon(_ id: String) async throws -> GoalToAbandon { throw AuraClientError.badResponse }
    public func abandonHOLGoal(_ id: String, _ shown: GoalToAbandon) async throws -> HOLMessageResult {
        throw AuraClientError.badResponse
    }
    public func holHistory() async throws -> HOLHistory { throw AuraClientError.badResponse }
    public func holSandbox(timeout: TimeInterval) async throws -> HOLSandboxState { throw AuraClientError.badResponse }
    public func holSandbox() async throws -> HOLSandboxState { try await holSandbox(timeout: HOLSandboxCheck.readSeconds) }
    public func checkHOLSandboxAgain(_ session: String) async throws -> String { throw AuraClientError.badResponse }
    public func setHOLRemote(_ url: String) async throws -> HOLHistory { throw AuraClientError.badResponse }
    public func holHistoryCheck() async throws -> HOLPushCheck { throw AuraClientError.badResponse }
    public func pushHOLHistory(confirm: [String]) async throws -> HOLHistory { throw AuraClientError.badResponse }
    public func discardKeptHOL(_ id: String) async throws { throw AuraClientError.badResponse }
    public func stopHOLTerminal(_ id: String) async throws -> HOLTerminalState { throw AuraClientError.badResponse }
    public func holComputer(_ id: String) async throws -> HOLComputerGrant { throw AuraClientError.badResponse }
    public func moveHOLComputer(_ id: String, action: String, apps: [HOLComputerGrant.App]) async throws -> HOLComputerGrant { throw AuraClientError.badResponse }
    public func setHOLBelief(_ id: String, level: String) async throws -> HOLBeliefReply { throw AuraClientError.badResponse }
    public func proposeHOLBlueprint(goal: String, stagedPath: String?) async throws -> NeoBlueprint { throw AuraClientError.badResponse }
    public func holSkills() async throws -> [HOLSkillInfo] { [] }
    public func prepareStartupModel() async throws {}
    public func addHOLSkill(_ id: String, name: String) async throws -> NeoOrchestrationState? { throw AuraClientError.badResponse }
    public func webSites() async throws -> WebSites { WebSites(hosts: [], pending: []) }
    public func decideSite(_ requestID: String, allow: Bool) async throws { throw AuraClientError.badResponse }
    public func webSearches() async throws -> WebSearches { WebSearches(pending: []) }
    public func journey() async throws -> Journey? { nil }
    public func decideSearch(_ requestID: String, allow: Bool) async throws { throw AuraClientError.badResponse }
    public func removeSite(_ host: String) async throws { throw AuraClientError.badResponse }
    public func stageSite(_ url: String, goal: String) async throws -> StagedSite { throw AuraClientError.badResponse }
    public func sandboxPulls() async throws -> [SandboxPullRequest] { [] }
    public func decidePull(_ requestID: String, allow: Bool, digest: String?) async throws {
        throw AuraClientError.badResponse
    }
    public func nextComputerAction() async throws -> ComputerAction? { nil }
    public func sendComputerResult(_ result: ComputerResult) async throws {}
}

/// The ids that bind what the user does to what the server is doing: the turn being streamed
/// (for Stop) and the approval card on screen (so an answer can never approve a different request).
final class TurnIDs: @unchecked Sendable {
    private let lock = NSLock()
    private var _turn: String?
    private var _approval: String?

    var turn: String? {
        get { lock.withLock { _turn } }
        set { lock.withLock { _turn = newValue } }
    }

    var approval: String? {
        get { lock.withLock { _approval } }
        set { lock.withLock { _approval = newValue } }
    }
}

public enum AuraClientError: Error, LocalizedError, Equatable {
    case http(status: Int, message: String)
    /// The answer named other files than the ones that wait: nothing was decided, and `now` is what waits.
    case filesChanged(message: String, now: HOLMessageResult)
    /// W8b: Allow was refused because the files aren't the reviewed revision; the message says why.
    /// `holdAllowed`: whether Hold applies to the live files now; a refusal can change that (N12).
    case shipRefused(message: String, takesReason: Bool = true, holdAllowed: Bool? = nil)
    /// W8b: Push was refused until the user confirms Dozer's current list.
    case pushCheck(message: String, check: HOLPushCheck)
    /// T8: an Undo met a later change; the file now, for the user to look at and confirm.
    case changeConflict(message: String, current: String?, currentSha256: String?)
    /// An answer to a card was not sent, because the client holds no id for the card: the server takes
    /// no answer that names no card (the contract's approval-no-id). Nothing was decided.
    case noCardID
    /// A line of a stream couldn't be read: its bytes were not text, it was longer than a line may be,
    /// or it was an event this app knows whose data it couldn't read. What the stream showed is then
    /// not taken at its word: the chat panel asks the server what waits.
    case unreadableStream
    /// A saved chat was asked for by something that is no id (letters, digits, `_` and `-`). Nothing was sent.
    case noSuchChat
    /// A request's path had a part that is empty, `.` or `..`, so it would not have gone to the route
    /// it was written for. Nothing was sent.
    case notSent
    case badResponse

    public var errorDescription: String? {
        switch self {
        case let .http(status, message): "Aura Server said \(status): \(message)"
        case let .filesChanged(message, _), let .shipRefused(message, _, _), let .pushCheck(message, _), let .changeConflict(message, _, _): message
        case .noCardID: Self.noCardIDWords
        case .unreadableStream: Self.unreadableWords
        case .noSuchChat: Self.noSuchChatWords
        case .notSent: "Aura's app didn't send a request whose address was not what it should be."
        case .badResponse: "Aura Server sent an unexpected response."
        }
    }
}

extension AuraClientError {
    /// What the user reads when an answer couldn't be sent for want of the card's id.
    /// What the user reads when part of a turn's stream couldn't be read.
    public static let unreadableWords = "Part of what Aura sent couldn't be read, so this reply may be incomplete. A request that still waits for your answer is shown again."
    /// The server's own words for a saved chat it doesn't have.
    public static let noSuchChatWords = "There's no saved chat with that id."
    public static let noCardIDWords = "Aura couldn't tell which request this answer was for, so nothing was decided. The request is shown again if it still waits."
}

/// HTTP + SSE client for the local Aura Server. Every request carries the per-launch token.
public final class AuraClient: AuraTransport {
    public let baseURL: URL
    private let token: String
    private let session: URLSession
    let ids = TurnIDs()  // not private: a test sets the last card seen, to show an answer never falls back to it

    /// The longest line of a stream this client takes (`StreamLines`); a test gives a shorter one.
    private let longestLine: Int

    public init(port: Int, token: String, session: URLSession = .shared, longestLine: Int = StreamLines.longest) {
        baseURL = URL(string: "http://127.0.0.1:\(port)")!
        self.token = token
        self.session = session
        self.longestLine = longestLine
    }

    public func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> {
        stream("/v1/chat", body: ["text": text])
    }

    public func chat(_ text: String, developer: String?) -> AsyncThrowingStream<AuraEvent, Error> {
        chat(text, developer: developer, model: nil)
    }

    public func chat(_ text: String, developer: String?, model: ModelChoice?) -> AsyncThrowingStream<AuraEvent, Error> {
        struct Body: Encodable, Sendable { let text: String; let developer: String?; let model: ModelChoice? }
        return stream("/v1/chat", body: Body(text: text, developer: developer, model: model))
    }

    public func trinityChat(_ text: String, engine: String) -> AsyncThrowingStream<AuraEvent, Error> {
        struct Body: Encodable, Sendable { let text: String; let developer: String; let trinity: Bool }
        return stream("/v1/chat", body: Body(text: text, developer: engine, trinity: true))
    }

    public func planChat(engine: String) -> AsyncThrowingStream<AuraEvent, Error> {
        struct Body: Encodable, Sendable { let text: String; let developer: String; let trinity: Bool; let plan: Bool }
        // `text` is required by the route and ignored for a plan: the server writes the request itself.
        return stream("/v1/chat", body: Body(text: "plan", developer: engine, trinity: true, plan: true))
    }

    /// An answer to a card: the decisions, and the id of the card they answer. The id is never left
    /// out: an answer that named no card would be taken for whichever card waits (Aura's ruling, 2026-12-25).
    struct Answer<A: Encodable & Sendable>: Encodable, Sendable {
        let approvals: A
        let approval_id: String
    }

    /// Send an answer for the card with this id, or send nothing: with no id the stream fails at once
    /// with `noCardID`, and no request is made.
    private func answer<A: Encodable & Sendable>(_ approvals: A, card id: String?) -> AsyncThrowingStream<AuraEvent, Error> {
        guard let id, !id.isEmpty else { return AsyncThrowingStream { $0.finish(throwing: AuraClientError.noCardID) } }
        return stream("/v1/approvals", body: Answer(approvals: approvals, approval_id: id))
    }

    /// For a caller that follows one conversation and has one card at a time (the smoke tool): the
    /// answer names the last card this client was shown.
    public func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> {
        answer(approvals, card: ids.approval)
    }

    public func approve(decisions: [ApprovalDecision]) -> AsyncThrowingStream<AuraEvent, Error> {
        answer(decisions, card: ids.approval)
    }

    /// For the chat panel, where two cards can wait at once: the answer names the card that was
    /// pressed and no other. With no id it is not sent. It never falls back to the last card this
    /// client was shown, which may be another one (code review, 2026-12-25).
    public func approve(decisions: [ApprovalDecision], approvalID: String?) -> AsyncThrowingStream<AuraEvent, Error> {
        answer(decisions, card: approvalID)
    }

    public func stopTurn() async throws -> Bool {
        guard let turn = ids.turn else { return false }
        return try await stopTurn(id: turn)
    }

    public func stopTurn(id turn: String) async throws -> Bool {
        struct Body: Encodable { let turn_id: String? }
        struct Reply: Decodable { let stopped: Bool }
        var r = request("/v1/stop", body: Body(turn_id: turn))
        r.timeoutInterval = 45  // the server waits for the turn's cleanup (up to 30 s)
        return try Self.decoder.decode(Reply.self, from: await send(r)).stopped
    }

    public func conversation() async throws -> ConversationInfo {
        let info = try Self.decoder.decode(ConversationInfo.self, from: await send(request("/v1/conversation")))
        ids.approval = info.pending?.approvalId
        return info
    }

    public func waitingApproval() async throws -> PendingApproval? {
        struct Waiting: Decodable { let pending: PendingApproval? }
        let waiting = try Self.decoder.decode(Waiting.self, from: await send(request("/v1/approvals/pending"))).pending
        ids.approval = waiting?.approvalId
        return waiting
    }

    public func chats() async throws -> SavedChats {
        try Self.decoder.decode(SavedChats.self, from: await send(request("/v1/chats")))
    }

    public func activePlan() async throws -> ActivePlan? {
        try await planStatus().plan
    }

    public func journey() async throws -> Journey? {
        try Self.decoder.decode(JourneyReply.self, from: await send(request("/v1/creations/current"))).creation
    }

    public func planStatus() async throws -> ActivePlanReply {
        try Self.decoder.decode(ActivePlanReply.self, from: await send(request("/v1/plans/active")))
    }

    public func answerGap(name: String, choice: String) async throws {
        _ = try await send(request("/v1/plans/gap", body: ["name": name, "choice": choice]))
    }

    public func stopPlan() async throws -> String? {
        struct Reply: Decodable { let stopped: String? }
        return try Self.decoder.decode(Reply.self, from: await send(request("/v1/plans/stop", body: [String: String]()))).stopped
    }

    public func localModels() async throws -> LocalModels {
        try Self.decoder.decode(LocalModels.self, from: await send(request("/v1/models/local")))
    }

    public func downloadProgress() async throws -> DownloadProgress {
        try Self.decoder.decode(DownloadProgress.self, from: await send(request("/v1/download-progress")))
    }

    // A plain decoder: snake_case conversion would rename the settings' own keys (max_reply_tokens).
    public func modelSettings(_ choice: ModelChoice) async throws -> ModelSettingsInfo {
        var r = request("/v1/models/settings")
        r.url = r.url?.appending(queryItems: [URLQueryItem(name: "provider", value: choice.provider),
                                              URLQueryItem(name: "model", value: choice.model)])
        return try JSONDecoder().decode(ModelSettingsInfo.self, from: await send(r))
    }

    public func useAdvice(id: String, scope: String) async throws {
        _ = try await send(request("/v1/advice", body: ["id": id, "scope": scope]))
    }

    public func unloadModels() async throws -> [String] {
        struct Unloaded: Decodable { let unloaded: [String] }
        return try JSONDecoder().decode(Unloaded.self, from: await send(request("/v1/models/unload", body: [String: String]()))).unloaded
    }

    public func diskCaches() async throws -> DiskCaches {
        try Self.decoder.decode(DiskCaches.self, from: await send(request("/v1/disk-caches")))
    }

    /// `listing` names the /private/tmp listing the user confirmed: the server removes nothing else.
    public func clearDiskCaches(_ ids: [String], listing: String?) async throws -> DiskCaches {
        struct Body: Encodable { let ids: [String]; let listing: String? }
        return try Self.decoder.decode(DiskCaches.self, from: await send(request("/v1/disk-caches/clear",
                                                                               body: Body(ids: ids, listing: listing))))
    }

    public func updateModelSettings(_ choice: ModelChoice, _ values: [String: JSONValue]) async throws -> ModelSettingsInfo {
        var r = request("/v1/models/settings", body: ModelSettingsUpdate(provider: choice.provider, model: choice.model,
                                                                         settings: values))
        r.httpMethod = "PUT"
        return try JSONDecoder().decode(ModelSettingsInfo.self, from: await send(r))
    }

    public func openChat(_ id: String) async throws -> ConversationInfo {
        let info = try Self.decoder.decode(ConversationInfo.self,
                                           from: await send(request("/v1/chats/open", body: ["id": id])))
        ids.approval = info.pending?.approvalId
        return info
    }

    public func archiveChat(_ id: String, archived: Bool) async throws -> SavedChats {
        struct Body: Encodable { let id: String; let archived: Bool }
        return try Self.decoder.decode(SavedChats.self,
                                       from: await send(request("/v1/chats/archive",
                                                                body: Body(id: id, archived: archived))))
    }

    public func deleteChat(_ id: String) async throws -> ConversationInfo {
        let info = try Self.decoder.decode(ConversationInfo.self,
                                           from: await send(request("/v1/chats/delete", body: ["id": id])))
        ids.approval = info.pending?.approvalId
        return info
    }

    public func retryBuild(_ id: String) async throws -> BuildInfo {
        try Self.decoder.decode(BuildInfo.self, from: await send(request("/v1/builds/\(id)/retry", body: [String: String]())))
    }

    public func dismissRecovery(_ id: String) async throws {
        _ = try await send(request("/v1/recovery/\(id)/dismiss", body: [String: String]()))
    }

    public func hol() async throws -> HOLOverview {
        try Self.decoder.decode(HOLOverview.self, from: await send(request("/v1/hol")))
    }

    public func startHOL(_ name: String, request body: HOLStart) async throws -> HOLRun {
        try Self.decoder.decode(HOLRun.self, from: await send(request("/v1/hol/\(name)/start", body: body)))
    }

    public func createHOLSavepoint(_ label: String) async throws -> HOLSavepoint {
        struct Body: Encodable { let label: String }
        return try Self.decoder.decode(HOLSavepoint.self, from: await send(request("/v1/hol/savepoints", body: Body(label: label))))
    }

    public func restoreHOLSavepoint(_ id: String) async throws -> HOLSavepoint {
        try Self.decoder.decode(HOLSavepoint.self, from: await send(request("/v1/hol/savepoints/\(id)/restore", body: [String: String]())))
    }

    public func restoreHOLOriginal() async throws {
        _ = try await send(request("/v1/hol/restore-original", body: ["confirmation": "RESTORE"]))
    }

    public func holTerminal(_ id: String, after: Int) async throws -> HOLTerminalState {
        var r = request("/v1/hol/terminals/\(id)")
        r.url = r.url?.appending(queryItems: [URLQueryItem(name: "after", value: String(after))])
        return try Self.decoder.decode(HOLTerminalState.self, from: await send(r))
    }

    public func sendHOLCommand(_ id: String, command: String) async throws -> HOLTerminalState {
        try Self.decoder.decode(HOLTerminalState.self, from: await send(request("/v1/hol/terminals/\(id)/command", body: ["command": command])))
    }

    public func sendHOLMessage(_ id: String, message: String, stagedPath: String?) async throws -> HOLMessageResult {
        var body = ["message": message]
        if let stagedPath { body["staged_path"] = stagedPath }
        var r = request("/v1/hol/terminals/\(id)/message", body: body)
        // The reply arrives whole when the work stops: Neo's turn, the server's check and review, and
        // any turns the server starts itself. The server starts no turn that could end after this wait
        // (CLIENT_WAIT in hol_agent.py: keep the two numbers the same).
        r.timeoutInterval = 14_400
        return try Self.decoder.decode(HOLMessageResult.self, from: await send(r))
    }

    private struct Decision: Encodable { let allowed: [Bool]; let seen: [String]; let override: String }

    /// An Allow runs every passed ticket's check again before the server answers, up to 300 seconds each
    /// (CHECK_TIMEOUT): with the ordinary wait the app gave up just as a hung check ended, and its refusal was lost.
    func decision(_ path: String, _ allowed: [Bool], _ seen: [String], _ override: String) -> URLRequest {
        var r = request(path, body: Decision(allowed: allowed, seen: seen, override: override))
        r.timeoutInterval = 14_400  // the same wait as a message (CLIENT_WAIT)
        return r
    }

    public func decideHOLChanges(_ id: String, allowed: [Bool], seen: [String], override: String) async throws -> HOLMessageResult {
        try Self.decoder.decode(HOLMessageResult.self, from: await send(decision("/v1/hol/terminals/\(id)/decide", allowed, seen, override)))
    }

    public func decideKeptHOL(_ id: String, allowed: [Bool], seen: [String], override: String) async throws -> HOLMessageResult {
        try Self.decoder.decode(HOLMessageResult.self, from: await send(decision("/v1/hol/kept/\(id)/decide", allowed, seen, override)))
    }

    public func holdHOLChanges(_ id: String) async throws -> HOLMessageResult {
        var r = request("/v1/hol/terminals/\(id)/decide", body: ["hold": true])
        r.timeoutInterval = 14_400  // the Hold starts Create's next turn: the same wait as a message (CLIENT_WAIT)
        return try Self.decoder.decode(HOLMessageResult.self, from: await send(r))
    }

    public func sendBackHOLChanges(_ id: String) async throws -> HOLMessageResult {
        try Self.decoder.decode(HOLMessageResult.self, from: await send(request(
            "/v1/hol/terminals/\(id)/send-back", body: [String: String]())))
    }

    public func returnHOLTicket(_ id: String) async throws -> HOLMessageResult {
        var r = request("/v1/hol/terminals/\(id)/return", body: [String: String]())
        r.timeoutInterval = 14_400  // it starts Create's turn: the same wait as a message (CLIENT_WAIT)
        return try Self.decoder.decode(HOLMessageResult.self, from: await send(r))
    }

    public func holPlan(_ id: String) async throws -> HOLPlanAnswer {
        try Self.decoder.decode(HOLPlanAnswer.self, from: await send(request("/v1/hol/terminals/\(id)/plan")))
    }

    public func decideHOLPlan(_ id: String, digest: String, approve: Bool) async throws -> HOLMessageResult {
        try await decideBoundPlan(id, digest: digest, approve: approve, ack: "", needs: "")
    }

    public func clarifyHOLPlan(_ id: String, intent: CreateIntent, answer: String) async throws -> HOLPlanAnswer {
        struct Body: Encodable { let session: String; let revision: Int; let ack: String; let answer: String }
        let body = Body(session: intent.session, revision: intent.revision, ack: intent.ack, answer: answer)
        return try Self.decoder.decode(HOLPlanAnswer.self, from: await send(request("/v1/hol/terminals/\(id)/plan/clarify", body: body)))
    }

    public func decideBoundPlan(_ id: String, digest: String, approve: Bool, ack: String, needs: String) async throws -> HOLMessageResult {
        struct Body: Encodable { let digest: String; let approve: Bool; let intent_ack: String?; let needs_ack: String? }
        let body = Body(digest: digest, approve: approve, intent_ack: ack.isEmpty ? nil : ack, needs_ack: needs.isEmpty ? nil : needs)
        var r = request("/v1/hol/terminals/\(id)/plan", body: body)
        r.timeoutInterval = 14_400  // Approve starts Create's turn: the same wait as a message (CLIENT_WAIT)
        return try Self.decoder.decode(HOLMessageResult.self, from: await send(r))
    }

    public func decideHOLAcceptance(_ id: String, digest: String, approve: Bool, note: String) async throws -> HOLMessageResult {
        struct Body: Encodable { let digest: String; let approve: Bool; let note: String }
        var r = request("/v1/hol/terminals/\(id)/plan/acceptance", body: Body(digest: digest, approve: approve, note: note))
        r.timeoutInterval = 14_400  // it starts Create's turn: the same wait as a message (CLIENT_WAIT)
        return try Self.decoder.decode(HOLMessageResult.self, from: await send(r))
    }

    public func answerHOLGoal(_ id: String, ack: String, answer: String) async throws -> HOLMessageResult {
        struct Body: Encodable { let ack: String; let answer: String }
        return try Self.decoder.decode(HOLMessageResult.self, from: await send(request(
            "/v1/hol/terminals/\(id)/plan/goal", body: Body(ack: ack, answer: answer))))
    }

    public func holGoalToAbandon(_ id: String) async throws -> GoalToAbandon {
        try Self.decoder.decode(GoalToAbandon.self, from: await send(request("/v1/hol/terminals/\(id)/plan/abandon")))
    }

    public func abandonHOLGoal(_ id: String, _ shown: GoalToAbandon) async throws -> HOLMessageResult {
        try Self.decoder.decode(HOLMessageResult.self, from: await send(request(
            "/v1/hol/terminals/\(id)/plan/abandon", body: shown)))
    }

    public func discardKeptHOL(_ id: String) async throws {
        _ = try await send(request("/v1/hol/kept/\(id)/discard", body: [String: String]()))
    }

    public func holHistory() async throws -> HOLHistory {
        try Self.decoder.decode(HOLHistory.self, from: await send(request("/v1/hol/history")))
    }

    /// Answered at once by the server. `timeout` is the whole request's limit on the wall clock:
    /// URLSession's own timeout only counts the wait between bytes, and each byte that arrives starts
    /// it again (Aura's post-build review of S6). At the limit the request is cancelled and this throws.
    public func holSandbox(timeout: TimeInterval) async throws -> HOLSandboxState {
        var r = request("/v1/hol/sandbox")
        r.timeoutInterval = timeout
        let request = r
        let data = try await withThrowingTaskGroup(of: Data.self) { group in
            group.addTask { try await self.send(request) }
            group.addTask {
                try await Task.sleep(for: .seconds(timeout))
                throw URLError(.timedOut)
            }
            defer { group.cancelAll() }  // the loser: the request at the limit, or the timer
            guard let first = try await group.next() else { throw URLError(.timedOut) }
            return first
        }
        return try Self.decoder.decode(HOLSandboxState.self, from: data)
    }

    public func checkHOLSandboxAgain(_ session: String) async throws -> String {
        struct Started: Decodable { let job: String }
        var r = request("/v1/hol/sandbox/\(session)/check-again", body: [String: String]())
        r.timeoutInterval = 10  // 202 at once: the job runs on the server's own thread
        return try Self.decoder.decode(Started.self, from: await send(r)).job
    }

    public func setHOLRemote(_ url: String) async throws -> HOLHistory {
        try Self.decoder.decode(HOLHistory.self, from: await send(request("/v1/hol/history/remote", body: ["url": url])))
    }

    public func holHistoryCheck() async throws -> HOLPushCheck {
        try Self.decoder.decode(HOLPushCheck.self, from: await send(request("/v1/hol/history/check")))
    }

    public func pushHOLHistory(confirm: [String]) async throws -> HOLHistory {
        try Self.decoder.decode(HOLHistory.self, from: await send(request("/v1/hol/history/push", body: ["confirm": confirm])))
    }

    public func stopHOLTerminal(_ id: String) async throws -> HOLTerminalState {
        try Self.decoder.decode(HOLTerminalState.self, from: await send(request("/v1/hol/terminals/\(id)/stop", body: [String: String]())))
    }

    public func holComputer(_ id: String) async throws -> HOLComputerGrant {
        try Self.decoder.decode(HOLComputerGrant.self, from: await send(request("/v1/hol/terminals/\(id)/computer")))
    }

    public func moveHOLComputer(_ id: String, action: String, apps: [HOLComputerGrant.App]) async throws -> HOLComputerGrant {
        struct Body: Encodable {
            struct App: Encodable { let bundle_id: String; let name: String }
            let action: String
            let apps: [App]
        }
        let body = Body(action: action, apps: apps.map { Body.App(bundle_id: $0.bundleId, name: $0.name) })
        return try Self.decoder.decode(HOLComputerGrant.self,
                                       from: await send(request("/v1/hol/terminals/\(id)/computer", body: body)))
    }

    public func setHOLBelief(_ id: String, level: String) async throws -> HOLBeliefReply {
        struct Body: Encodable { let level: String }
        return try Self.decoder.decode(HOLBeliefReply.self, from: await send(request("/v1/hol/terminals/\(id)/belief",
                                                                                     body: Body(level: level))))
    }

    public func proposeHOLBlueprint(goal: String, stagedPath: String?) async throws -> NeoBlueprint {
        struct Body: Encodable { let goal: String; let staged_path: String? }  // swiftlint:disable:this identifier_name
        return try Self.decoder.decode(NeoBlueprint.self, from: await send(request("/v1/hol/blueprint",
                                                                                   body: Body(goal: goal, staged_path: stagedPath))))
    }

    public func prepareStartupModel() async throws {
        struct Body: Encodable {}
        _ = try await send(request("/v1/models/startup/prepare", body: Body()))
    }

    public func holSkills() async throws -> [HOLSkillInfo] {
        struct Reply: Decodable { let skills: [HOLSkillInfo] }
        return try Self.decoder.decode(Reply.self, from: await send(request("/v1/hol/skills"))).skills
    }

    public func addHOLSkill(_ id: String, name: String) async throws -> NeoOrchestrationState? {
        struct Reply: Decodable { let neo: NeoOrchestrationState? }
        return try Self.decoder.decode(Reply.self, from: await send(request("/v1/hol/terminals/\(id)/skills",
                                                                            body: ["name": name]))).neo
    }

    public func webSites() async throws -> WebSites {
        try Self.decoder.decode(WebSites.self, from: await send(request("/v1/web/sites")))
    }

    public func decideSite(_ requestID: String, allow: Bool) async throws {
        _ = try await send(request("/v1/web/sites/requests/\(requestID)", body: ["allow": allow]))
    }

    public func webSearches() async throws -> WebSearches {
        try Self.decoder.decode(WebSearches.self, from: await send(request("/v1/web/searches")))
    }

    public func decideSearch(_ requestID: String, allow: Bool) async throws {
        _ = try await send(request("/v1/web/searches/requests/\(requestID)", body: ["allow": allow]))
    }

    public func sandboxPulls() async throws -> [SandboxPullRequest] {
        struct Reply: Decodable { let pending: [SandboxPullRequest] }
        return try Self.decoder.decode(Reply.self, from: await send(request("/v1/sandbox/pulls"))).pending
    }

    public func decidePull(_ requestID: String, allow: Bool, digest: String?) async throws {
        struct Answer: Encodable { let allow: Bool; let digest: String? }  // a nil digest is left out
        _ = try await send(request("/v1/sandbox/pulls/requests/\(requestID)",
                                   body: Answer(allow: allow, digest: allow ? digest : nil)))
    }

    public func removeSite(_ host: String) async throws {
        var r = request("/v1/web/sites/\(host)")
        r.httpMethod = "DELETE"
        _ = try await send(r)
    }

    public func stageSite(_ url: String, goal: String) async throws -> StagedSite {
        var r = request("/v1/web/stage-site", body: NeoIntake.stageSiteBody(url: url, goal: goal))
        // The reader's limits and a minute over: ten minutes for 50 pages, and with a goal two more for the site's map first.
        r.timeoutInterval = goal.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? 660 : 780
        return try Self.decoder.decode(StagedSite.self, from: await send(r))
    }

    public func nextComputerAction() async throws -> ComputerAction? {
        var r = request("/v1/computer/next")
        r.timeoutInterval = 40  // the server answers 204 after 20 seconds without an action
        guard r.url != nil else { throw AuraClientError.notSent }
        let (data, response) = try await session.data(for: r)
        if (response as? HTTPURLResponse)?.statusCode == 204 { return nil }
        try Self.check(response, data)
        return try Self.decoder.decode(ComputerAction.self, from: data)
    }

    public func sendComputerResult(_ result: ComputerResult) async throws {
        _ = try await send(request("/v1/computer/result", body: result))
    }

    public func newConversation() async throws {
        _ = try await send(request("/v1/conversation/new", body: [String: String]()))
    }

    public func warmup() async throws {
        _ = try await send(request("/v1/warmup", body: [String: String]()))
    }

    public func attachFiles(_ paths: [String], mode: DropMode) async throws -> [DroppedFileResult] {
        struct Body: Encodable { let paths: [String]; let mode: DropMode }
        struct Reply: Decodable { let files: [DroppedFileResult] }
        let data = try await send(request("/v1/chat/attach", body: Body(paths: paths, mode: mode)))
        return try Self.decoder.decode(Reply.self, from: data).files
    }

    public func prepareModel(_ choice: ModelChoice) async throws {
        _ = try await send(request("/v1/models/prepare", body: choice))
    }

    public func chatInputCapacity() async throws -> ChatInputCapacity {
        try Self.decoder.decode(ChatInputCapacity.self,
                                from: await send(request("/v1/chat/capacity", body: [String: String]())))
    }

    public func health() async throws -> Health {
        let data = try await send(request("/v1/health"))
        let json = JSONDecoder()
        json.keyDecodingStrategy = .convertFromSnakeCase
        return try json.decode(Health.self, from: data)
    }

    public func settings() async throws -> AppSettings {
        try Self.decoder.decode(AppSettings.self, from: await send(request("/v1/settings")))
    }

    public func models() async throws -> ModelCatalog {
        try Self.decoder.decode(ModelCatalog.self, from: await send(request("/v1/models")))
    }

    public func updateModels(_ update: ModelRoutingUpdate) async throws -> ModelCatalog {
        var r = request("/v1/models", body: update)
        r.httpMethod = "PUT"
        return try Self.decoder.decode(ModelCatalog.self, from: await send(r))
    }

    public func updateCodingEngine(_ engine: String) async throws -> ModelCatalog {
        struct Body: Encodable { let engine: String }
        var r = request("/v1/models/coding-engine", body: Body(engine: engine))
        r.httpMethod = "PUT"
        return try Self.decoder.decode(ModelCatalog.self, from: await send(r))
    }

    public func syncCloudModels() async throws -> ModelCatalog {
        try Self.decoder.decode(ModelCatalog.self, from: await send(request("/v1/models/sync-cloud", body: [String: String]())))
    }

    public func updateSleepMode(_ mode: SleepMode) async throws -> ModelCatalog {
        var r = request("/v1/models/sleep", body: mode)
        r.httpMethod = "PUT"
        return try Self.decoder.decode(ModelCatalog.self, from: await send(r))
    }

    public func pullLocalModel(_ model: String) async throws -> ModelCatalog {
        try await pullLocalModel(ModelChoice(provider: "ollama", model: model))
    }

    public func pullLocalModel(_ choice: ModelChoice) async throws -> ModelCatalog {
        var r = request("/v1/models/pull", body: choice)
        r.timeoutInterval = 3_600  // a first local model download can be large
        return try Self.decoder.decode(ModelCatalog.self, from: await send(r))
    }

    public func deleteLocalModel(_ choice: ModelChoice) async throws -> ModelCatalog {
        var r = request("/v1/models/delete", body: choice)
        r.httpMethod = "POST"
        return try Self.decoder.decode(ModelCatalog.self, from: await send(r))
    }

    public func installProvider(_ provider: String) async throws -> LocalModels {
        struct Body: Encodable { let provider: String; let confirmation: String }
        var r = request("/v1/providers/install", body: Body(provider: provider, confirmation: "INSTALL"))
        r.httpMethod = "POST"
        r.timeoutInterval = 1_200
        return try Self.decoder.decode(LocalModels.self, from: await send(r))
    }

    public func registerVoices(_ voices: [VoiceInfo]) async throws {
        struct Body: Encodable { let voices: [VoiceInfo] }
        _ = try await send(request("/v1/voices", body: Body(voices: voices)))
    }

    public func updateVoice(_ patch: VoicePatch) async throws -> VoiceProfile {
        var r = request("/v1/voice", body: patch)
        r.httpMethod = "PUT"
        return try Self.decoder.decode(VoiceProfile.self, from: await send(r))
    }

    public func resetPersona() async throws -> PersonaInfo {
        try Self.decoder.decode(PersonaInfo.self, from: await send(request("/v1/persona/reset", body: [String: String]())))
    }

    public func voices() async throws -> [VoiceInfo] {
        try Self.decoder.decode([VoiceInfo].self, from: await send(request("/v1/voices")))
    }

    /// One sentence of audio (WAV) in one of Aura's neural voices.
    public func speech(_ text: String, voice: String, speed: Double) async throws -> Data {
        struct Body: Encodable { let text: String; let voice: String; let speed: Double }
        return try await send(request("/v1/speech", body: Body(text: text, voice: voice, speed: speed)))
    }

    // MARK: - the Workshop

    public func skills() async throws -> SkillsOverview {
        try Self.decoder.decode(SkillsOverview.self, from: await send(request("/v1/skills")))
    }

    public func agents() async throws -> AgentsOverview {
        try Self.decoder.decode(AgentsOverview.self, from: await send(request("/v1/agents")))
    }

    public func createAgent(_ candidate: AgentCandidateRequest, imported: Bool) async throws -> AgentInfo {
        let route = imported ? "/v1/agents/imports" : "/v1/agents/candidates"
        return try Self.decoder.decode(AgentInfo.self, from: await send(request(route, body: candidate)))
    }

    public func suspendAgent(_ name: String, reason: String) async throws -> AgentInfo {
        try Self.decoder.decode(AgentInfo.self, from: await send(request("/v1/agents/\(name)/suspend", body: ["reason": reason])))
    }

    public func revalidateAgent(_ name: String) async throws -> TaskInfo {
        try Self.decoder.decode(TaskInfo.self, from: await send(request("/v1/agents/\(name)/revalidate", body: [String: String]())))
    }

    public func retireAgent(_ name: String, reason: String) async throws -> AgentInfo {
        try Self.decoder.decode(AgentInfo.self, from: await send(request("/v1/agents/\(name)/retire", body: ["reason": reason])))
    }

    public func toggleSkill(_ name: String, enabled: Bool) async throws {
        var r = request("/v1/skills/\(name)", body: ["enabled": enabled])
        r.httpMethod = "PATCH"
        _ = try await send(r)
    }

    public func propose(_ skill: String) async throws -> TaskInfo {
        try Self.decoder.decode(TaskInfo.self, from: await send(request("/v1/tasks", body: ["skill": skill])))
    }

    public func auditAgain(_ skill: String) async throws -> TaskInfo {
        try Self.decoder.decode(TaskInfo.self, from: await send(request("/v1/skills/\(skill)/audit", body: [String: String]())))
    }

    public func prepareHOLSession(_ name: String) async throws -> HOLSessionCandidate {
        try Self.decoder.decode(HOLSessionCandidate.self, from: await send(request("/v1/hol/sessions/candidate", body: ["name": name])))
    }

    public func requestModule(_ name: String, version: String) async throws -> TaskInfo {
        try Self.decoder.decode(TaskInfo.self, from: await send(request("/v1/modules", body: ["name": name, "version": version])))
    }

    public func proposeAgent(_ name: String) async throws -> TaskInfo {
        try Self.decoder.decode(TaskInfo.self, from: await send(request("/v1/agents/\(name)/audit", body: [String: String]())))
    }

    public func tasks() async throws -> [TaskInfo] {
        try Self.decoder.decode([TaskInfo].self, from: await send(request("/v1/tasks")))
    }

    public func task(_ id: String) async throws -> TaskInfo {
        try Self.decoder.decode(TaskInfo.self, from: await send(request("/v1/tasks/\(id)")))
    }

    public func decide(_ id: String, approve: Bool) async throws -> TaskInfo {
        try Self.decoder.decode(TaskInfo.self, from: await send(request("/v1/tasks/\(id)/decision", body: ["approve": approve])))
    }

    public func cleanCopy(_ id: String) async throws -> CleanCopyInfo {
        try Self.decoder.decode(CleanCopyInfo.self, from: await send(request("/v1/tasks/\(id)/clean", body: [String: String]())))
    }

    public func cancelAudit(_ id: String) async throws -> TaskInfo {
        try Self.decoder.decode(TaskInfo.self, from: await send(request("/v1/tasks/\(id)/cancel", body: [String: String]())))
    }

    public func status() async throws -> SystemStatus {
        try Self.decoder.decode(SystemStatus.self, from: await send(request("/v1/status")))
    }

    // MARK: - the Continuous Audit

    public func alerts() async throws -> AlertsInfo {
        try Self.decoder.decode(AlertsInfo.self, from: await send(request("/v1/alerts")))
    }

    public func uninstall(_ skill: String) async throws {
        var r = request("/v1/skills/\(skill)")
        r.httpMethod = "DELETE"
        _ = try await send(r)
    }

    public func keepFlagged(_ skill: String) async throws {
        _ = try await send(request("/v1/skills/\(skill)/acknowledge", body: [String: String]()))
    }

    public func auditNow() async throws {
        _ = try await send(request("/v1/audit", body: [String: String]()))
    }

    public func scout() async throws -> ScoutReport {
        try Self.decoder.decode(ScoutReport.self, from: await send(request("/v1/scout")))
    }

    public func decideScout(_ key: String, adopt: Bool) async throws -> ScoutReport {
        struct Body: Encodable { let action: String }
        return try Self.decoder.decode(ScoutReport.self,
                                       from: await send(request("/v1/scout/items/\(key)", body: Body(action: adopt ? "adopt" : "dismiss"))))
    }

    public func switchScoutSource(_ source: String, on: Bool) async throws -> ScoutReport {
        struct Body: Encodable { let on: Bool }
        return try Self.decoder.decode(ScoutReport.self, from: await send(request("/v1/scout/sources/\(source)", body: Body(on: on))))
    }

    // MARK: - permissions (Sprint 7, phase 1)

    public func permissions() async throws -> PermissionList {
        try Self.decoder.decode(PermissionList.self, from: await send(request("/v1/permissions")))
    }

    public func changePermissions(_ changes: [PermissionChange]) async throws -> PermissionList {
        struct Body: Encodable { let changes: [PermissionChange] }
        var r = request("/v1/permissions", body: Body(changes: changes))
        r.httpMethod = "PUT"
        return try Self.decoder.decode(PermissionList.self, from: await send(r))
    }

    public func resetPermissions(_ scope: String) async throws -> PermissionList {
        struct Body: Encodable { let reset: String }
        var r = request("/v1/permissions", body: Body(reset: scope))
        r.httpMethod = "PUT"
        return try Self.decoder.decode(PermissionList.self, from: await send(r))
    }

    public func customServers() async throws -> CustomServerList {
        try Self.decoder.decode(CustomServerList.self, from: await send(request("/v1/mcp")))
    }

    public func addCustomServer(id: String, name: String, url: String, token: String?) async throws -> ConnectionReview {
        struct Body: Encodable { let id: String; let name: String; let url: String; let token: String? }
        return try Self.decoder.decode(ConnectionReview.self,
                                       from: await send(request("/v1/mcp", body: Body(id: id, name: name, url: url, token: token))))
    }

    public func connectionReview(_ id: String) async throws -> ConnectionReview {
        try Self.decoder.decode(ConnectionReview.self, from: await send(request("/v1/tasks/\(id)")))
    }

    public func decideCustomServer(_ id: String, task: String, approve: Bool, tools: [String]) async throws -> ConnectionReview {
        struct Body: Encodable { let task: String; let approve: Bool; let tools: [String] }
        return try Self.decoder.decode(ConnectionReview.self, from: await send(
            request("/v1/mcp/\(id)/decide", body: Body(task: task, approve: approve, tools: tools))))
    }

    public func removeCustomServer(_ id: String) async throws {
        var r = request("/v1/mcp/\(id)")
        r.httpMethod = "DELETE"
        _ = try await send(r)
    }

    // MARK: - the Developer and keys (Sprint 6)

    public func developer() async throws -> DeveloperInfo {
        try Self.decoder.decode(DeveloperInfo.self, from: await send(request("/v1/developer")))
    }

    public func checkDeveloper(_ engine: String) async throws -> EngineInfo {
        var r = request("/v1/developer/\(engine)/check", body: [String: String]())
        r.timeoutInterval = 120  // runs a single answer through the isolated Developer container
        return try Self.decoder.decode(EngineInfo.self, from: await send(r))
    }

    public func setDeveloperModel(_ engine: String, model: String, effort: String, scope: String) async throws -> EngineInfo {
        var r = request("/v1/developer/\(engine)/model", body: ["model": model, "effort": effort, "scope": scope])
        r.httpMethod = "PUT"
        return try Self.decoder.decode(EngineInfo.self, from: await send(r))
    }

    public func startBuild(_ request: BuildRequest) async throws -> BuildInfo {
        try Self.decoder.decode(BuildInfo.self, from: await send(self.request("/v1/builds", body: request)))
    }

    public func stopBuild(_ id: String) async throws -> BuildInfo {
        try Self.decoder.decode(BuildInfo.self, from: await send(request("/v1/builds/\(id)/stop", body: [String: String]())))
    }

    public func secrets() async throws -> [SecretInfo] {
        try Self.decoder.decode([SecretInfo].self, from: await send(request("/v1/secrets")))
    }

    /// The value goes to the local server only, which stores it in the macOS Keychain.
    public func setSecret(_ name: String, value: String) async throws -> SecretInfo {
        var r = request("/v1/secrets/\(name)", body: ["value": value])
        r.httpMethod = "PUT"
        return try Self.decoder.decode(SecretInfo.self, from: await send(r))
    }

    public func deleteSecret(_ name: String) async throws {
        var r = request("/v1/secrets/\(name)")
        r.httpMethod = "DELETE"
        _ = try await send(r)
    }

    // MARK: - connections (Settings → Connections)

    public func connections() async throws -> [ConnectionInfo] {
        try Self.decoder.decode([ConnectionInfo].self, from: await send(request("/v1/connections")))
    }

    /// The client secret goes to the local server only, which stores it in the macOS Keychain.
    public func saveConnectionCredentials(_ id: String, _ credentials: ConnectionCredentials) async throws -> ConnectionInfo {
        var r = request("/v1/connections/\(id)/credentials", body: credentials)
        r.httpMethod = "PUT"
        return try Self.decoder.decode(ConnectionInfo.self, from: await send(r))
    }

    public func removeConnectionCredentials(_ id: String) async throws -> ConnectionInfo {
        var r = request("/v1/connections/\(id)/credentials")
        r.httpMethod = "DELETE"
        return try Self.decoder.decode(ConnectionInfo.self, from: await send(r))
    }

    public func connect(_ id: String, services: [String]) async throws -> SignInStart {
        try Self.decoder.decode(SignInStart.self, from: await send(request("/v1/connections/\(id)/connect", body: ["services": services])))
    }

    public func checkConnection(_ id: String) async throws -> ConnectionInfo {
        try Self.decoder.decode(ConnectionInfo.self, from: await send(request("/v1/connections/\(id)/check", body: [String: String]())))
    }

    public func disconnect(_ id: String) async throws -> ConnectionInfo {
        try Self.decoder.decode(ConnectionInfo.self, from: await send(request("/v1/connections/\(id)/disconnect", body: [String: String]())))
    }

    public func saveLiveTokens(_ id: String, _ tokens: LiveTokens) async throws -> ConnectionInfo {
        var r = request("/v1/connections/\(id)/live", body: tokens)
        r.httpMethod = "PUT"
        return try Self.decoder.decode(ConnectionInfo.self, from: await send(r))
    }

    public func removeLiveTokens(_ id: String) async throws -> ConnectionInfo {
        var r = request("/v1/connections/\(id)/live")
        r.httpMethod = "DELETE"
        return try Self.decoder.decode(ConnectionInfo.self, from: await send(r))
    }

    public func setChat(_ id: String, _ chat: ChatSwitch) async throws -> ConnectionInfo {
        var r = request("/v1/connections/\(id)/chat", body: chat)
        r.httpMethod = "PUT"
        return try Self.decoder.decode(ConnectionInfo.self, from: await send(r))
    }

    public func messages(after: Int, wait: Int) async throws -> MessagesPage {
        var r = request("/v1/messages")
        r.url = r.url?.appending(queryItems: [URLQueryItem(name: "after", value: String(after)),
                                              URLQueryItem(name: "wait", value: String(wait))])
        r.timeoutInterval = TimeInterval(wait + 30)  // the server holds the request open while it waits
        return try Self.decoder.decode(MessagesPage.self, from: await send(r))
    }

    public func activity(limit: Int) async throws -> ActivityPage {
        var r = request("/v1/activity")
        r.url = r.url?.appending(queryItems: [URLQueryItem(name: "limit", value: String(limit))])
        // A plain decoder: snake_case conversion would rename the entries' own keys (exit_code).
        return try JSONDecoder().decode(ActivityPage.self, from: await send(r))
    }

    // MARK: the Trust Ledger (T8)

    public func changes(actor: String, session: String, path: String) async throws -> [ChangeRecord] {
        struct Reply: Decodable { let changes: [ChangeRecord] }
        var r = request("/v1/changes")
        r.url = r.url?.appending(queryItems: [URLQueryItem(name: "actor", value: actor),
                                              URLQueryItem(name: "session", value: session),
                                              URLQueryItem(name: "path", value: path)])
        return try Self.decoder.decode(Reply.self, from: await send(r)).changes
    }

    public func change(_ id: String) async throws -> ChangeDetail {
        try Self.decoder.decode(ChangeDetail.self, from: await send(request("/v1/changes/\(id)")))
    }

    private struct Output: Decodable { let output: String }

    public func undoChange(_ id: String, confirmSha256: String?) async throws -> String {
        struct Body: Encodable { let confirm_sha256: String? }
        return try Self.decoder.decode(Output.self, from: await send(request("/v1/changes/\(id)/undo",
                                                                             body: Body(confirm_sha256: confirmSha256)))).output
    }

    public func editChange(_ id: String, content: String, expectedSha256: String?) async throws -> String {
        struct Body: Encodable { let content: String; let expected_sha256: String? }
        return try Self.decoder.decode(Output.self, from: await send(request(
            "/v1/changes/\(id)/edit", body: Body(content: content, expected_sha256: expectedSha256)))).output
    }

    public func flagChange(_ id: String, note: String) async throws {
        _ = try await send(request("/v1/changes/\(id)/flag", body: ["note": note]))
    }

    public func moments(_ decision: MomentDecision) async throws -> MomentReview {
        try Self.decoder.decode(MomentReview.self, from: await send(request("/v1/moments", body: decision)))
    }

    public func chat(_ text: String, model: ModelChoice?, expression: TurnExpression) -> AsyncThrowingStream<AuraEvent, Error> {
        struct Body: Encodable, Sendable { let text: String; let model: ModelChoice?; let expression: TurnExpression }
        return stream("/v1/chat", body: Body(text: text, model: model, expression: expression))
    }

    public func resolution() async throws -> ResolutionList {
        try Self.decoder.decode(ResolutionList.self, from: await send(request("/v1/resolution")))
    }

    public func securityCases() async throws -> SecurityCaseList {
        try Self.decoder.decode(SecurityCaseList.self, from: await send(request("/v1/security/cases")))
    }

    public func decideResolution(_ id: String, _ action: ResolutionAction, text: String?) async throws {
        struct Body: Encodable { let action: ResolutionAction; let text: String? }
        _ = try await send(request("/v1/resolution/\(id)", body: Body(action: action, text: text)))
    }

    public func holFindings(_ id: String) async throws -> ReviewFindingChoice {
        try Self.decoder.decode(ReviewFindingChoice.self, from: await send(request("/v1/hol/terminals/\(id)/findings")))
    }

    public func chooseHOLFindings(_ id: String, entries: [String]?) async throws -> ReviewFindingChoice {
        struct Body: Encodable { let entries: [String]? }  // nil is left out: the server goes back to the best-ranked
        return try Self.decoder.decode(ReviewFindingChoice.self,
                                       from: await send(request("/v1/hol/terminals/\(id)/findings", body: Body(entries: entries))))
    }

    public func concepts() async throws -> ConceptList {
        try Self.decoder.decode(ConceptList.self, from: await send(request("/v1/concepts")))
    }

    public func chatMessages(_ id: String) async throws -> [ConversationInfo.Message] {
        struct Reply: Decodable { let messages: [ConversationInfo.Message] }
        // The list of chats passes on whatever a file in the Vault's Chats folder says its id is, and
        // `..` in a path would ask another route. So only an id goes into the path, and anything else
        // is no chat: nothing is sent, and nothing is written some other way (code review, 2026-12-26).
        guard Self.isID(id) else { throw AuraClientError.noSuchChat }
        return try Self.decoder.decode(Reply.self, from: await send(request("/v1/chats/\(id)/messages"))).messages
    }

    /// An id as the server makes them, and as the Windows library takes one (`Requests.Named`): 1 to 64
    /// ASCII letters, digits, `_` and `-`. The server's own are 32.
    static func isID(_ id: String) -> Bool {
        (1...64).contains(id.utf8.count) && id.utf8.allSatisfy { byte in
            (0x30...0x39).contains(byte) || (0x41...0x5A).contains(byte) || (0x61...0x7A).contains(byte) || byte == 0x5F || byte == 0x2D
        }
    }

    public func decideConcept(_ id: String, _ action: ConceptAction, edits: ConceptEdits?) async throws {
        struct Body: Encodable { let action: ConceptAction; let edits: ConceptEdits? }
        _ = try await send(request("/v1/concepts/\(id)", body: Body(action: action, edits: edits)))
    }

    public func corrections() async throws -> [CorrectionInfo] {
        struct Reply: Decodable { let corrections: [CorrectionInfo] }
        return try Self.decoder.decode(Reply.self, from: await send(request("/v1/corrections"))).corrections
    }

    private struct OneCorrection: Decodable { let correction: CorrectionInfo }

    public func addCorrection(text: String, scope: String, fence: String?, changes: [String]) async throws -> CorrectionInfo {
        struct Body: Encodable { let text: String; let scope: String; let fence: String?; let changes: [String] }
        return try Self.decoder.decode(OneCorrection.self, from: await send(request(
            "/v1/corrections", body: Body(text: text, scope: scope, fence: fence, changes: changes)))).correction
    }

    public func retireCorrection(_ id: String) async throws -> CorrectionInfo {
        try Self.decoder.decode(OneCorrection.self, from: await send(request("/v1/corrections/\(id)",
                                                                              body: ["retired": true]))).correction
    }

    public func integrity() async throws -> IntegrityReport {
        try Self.decoder.decode(IntegrityReport.self, from: await send(request("/v1/activity/integrity")))
    }

    public func mirror(after: Int) -> AsyncThrowingStream<MirrorFrame, Error> {
        var r = request("/v1/turns/live")
        r.url = r.url?.appending(queryItems: [URLQueryItem(name: "after", value: String(after)),
                                              URLQueryItem(name: "hold", value: "600")])
        r.timeoutInterval = 120  // the server sends a keepalive every 20 s
        let ids = ids
        return lines(r, MirrorParser(after: after)) { _, frame in
            if frame.kind == "approval", frame.origin != "mac" { ids.approval = frame.approvalID }
            return true
        }
    }

    private static var decoder: JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    // MARK: - plumbing

    /// A path goes to the route it was written for: none of its parts is empty, `.` or `..`. Many
    /// routes carry an id, a name or a host the server listed, and such a part would make the path
    /// mean another route (code review, 2026-12-26). `/` in such a value is not caught here.
    static func keepsItsRoute(_ path: String) -> Bool {
        path.hasPrefix("/") && !path.dropFirst().split(separator: "/", omittingEmptySubsequences: false).contains { $0.isEmpty || $0 == "." || $0 == ".." }
    }

    func request(_ path: String, body: (some Encodable)? = String?.none) -> URLRequest {
        var r = URLRequest(url: baseURL.appending(path: path))
        if !Self.keepsItsRoute(path) { r.url = nil }  // never sent: `send` and `lines` refuse a request with no address
        r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        NeoActing.shared.mark(&r)  // The ONE: a request made while Neo acts in Aura is marked as his
        r.timeoutInterval = 300  // idle time between bytes: covers a cold model load
        if let body {
            r.httpMethod = "POST"
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
            r.httpBody = try? JSONEncoder().encode(body)
        }
        return r
    }

    private func send(_ request: URLRequest) async throws -> Data {
        guard request.url != nil else { throw AuraClientError.notSent }
        let (data, response) = try await session.data(for: request)
        try Self.check(response, data)
        return data
    }

    private static func check(_ response: URLResponse, _ body: Data) throws {
        guard let http = response as? HTTPURLResponse else { throw AuraClientError.badResponse }
        guard (200..<300).contains(http.statusCode) else {
            struct ErrorBody: Decodable {
                let error: String; let shipRefused: Bool?; let takesReason: Bool?; let holdAllowed: Bool?; let pushCheck: HOLPushCheck?; let filesChanged: Bool?
                let current: String?; let currentSha256: String?
            }
            let parsed = try? Self.decoder.decode(ErrorBody.self, from: body)
            if let parsed, http.statusCode == 409, parsed.currentSha256 != nil || parsed.current != nil {
                throw AuraClientError.changeConflict(message: parsed.error, current: parsed.current,
                                                     currentSha256: parsed.currentSha256)
            }
            if let parsed, parsed.filesChanged == true, let now = try? Self.decoder.decode(HOLMessageResult.self, from: body) {
                throw AuraClientError.filesChanged(message: parsed.error, now: now)
            }
            if let parsed, parsed.shipRefused == true { 
                throw AuraClientError.shipRefused(message: parsed.error, takesReason: parsed.takesReason ?? true,
                                                  holdAllowed: parsed.holdAllowed)
            }
            if let parsed, let check = parsed.pushCheck { throw AuraClientError.pushCheck(message: parsed.error, check: check) }
            let message = parsed?.error ?? String(decoding: body, as: UTF8.self)
            throw AuraClientError.http(status: http.statusCode, message: message)
        }
    }

    private func stream(_ path: String, body: some Encodable & Sendable) -> AsyncThrowingStream<AuraEvent, Error> {
        let ids = ids
        return lines(request(path, body: body), SSEParser()) { parser, event in
            if event == .thinking { ids.turn = parser.turnID }
            if case .approval = event { ids.approval = parser.approvalID }
            if event == .done { ids.turn = nil }
            return event != .done
        }
    }

    /// An SSE response, cut into lines here (`StreamLines`: at line feeds alone) and parsed line by
    /// line. `onEach` sees the parser and each value it yields, and returns false to end the stream
    /// there. A stream of which something couldn't be read is read on to its end, and then ends with
    /// `unreadableStream` and not as if it had been whole. Cancelling the stream (Stop, a dropped consumer)
    /// cancels the request; the server then frees what it held.
    private func lines<P: LineParser>(_ request: URLRequest, _ start: P,
                                      onEach: @escaping @Sendable (P, P.Output) -> Bool) -> AsyncThrowingStream<P.Output, Error> {
        let session = session, longestLine = longestLine
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    guard request.url != nil else { throw AuraClientError.notSent }
                    let (bytes, response) = try await session.bytes(for: request)
                    if (response as? HTTPURLResponse)?.statusCode != 200 {
                        var data = Data()
                        for try await byte in bytes { data.append(byte) }
                        try Self.check(response, data)
                    }
                    var parser = start
                    var cut = StreamLines(longest: longestLine)
                    for try await byte in bytes {
                        guard let line = cut.take(byte) else { continue }
                        let value: P.Output?
                        switch line {
                        case let .text(text): value = parser.feed(text)
                        case .unreadable: value = parser.unreadable()
                        }
                        guard let value else { continue }
                        let more = onEach(parser, value)
                        continuation.yield(value)
                        if !more { break }  // what follows the end of a turn is not read
                    }
                    if parser.broken || cut.unfinished {  // a line it couldn't read, or it stopped inside one
                        continuation.finish(throwing: AuraClientError.unreadableStream)
                    } else {
                        continuation.finish()
                    }
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
}


public extension AuraTransport {
    /// Transports without a Trinity route send it as an ordinary Developer choice.
    func trinityChat(_ text: String, engine: String) -> AsyncThrowingStream<AuraEvent, Error> {
        chat(text, developer: engine, model: nil)
    }

    /// Transports without the plan route ask nothing: only the server may write the planning request.
    func planChat(engine: String) -> AsyncThrowingStream<AuraEvent, Error> {
        AsyncThrowingStream { $0.finish() }
    }
}

public extension AuraTransport {
    func planStatus() async throws -> ActivePlanReply { ActivePlanReply(plan: try await activePlan()) }
    func answerGap(name: String, choice: String) async throws {}
}
