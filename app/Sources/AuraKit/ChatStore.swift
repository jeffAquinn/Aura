import Foundation
import Observation

/// The conversation as the UI shows it, driven by the server's events.
@MainActor
@Observable
public final class ChatStore {
    public enum Phase: Equatable, Sendable {
        case idle, thinking, prefill(elapsed: Int), waking, streaming, stopping, awaitingApproval

        public var isPrefilling: Bool {
            if case .prefill = self { return true }
            return false
        }
    }

    public enum Connection: Equatable, Sendable {
        case starting, connected, offline(String)
    }

    public struct Item: Identifiable, Equatable, Sendable {
        public enum Role: Sendable { case user, aura, status, approval, error, task, build, incoming, hol, advice }
        public let id = UUID()
        public let role: Role
        public var text: String
        public var actions: [PendingAction] = []
        public var decisions: [Bool]?  // approval cards: nil until the user answers
        public var fromDeveloper = false  // a Developer's file changes: never answered as Aura's own approval
        public var edited = false  // approved with the user's edits (the Specification Approval card)
        public var incoming: IncomingMessage?  // a live Slack or Discord message
        public var developer: String?  // the user's message went to this Developer ("claude", "codex")
        public var origin: String?  // the user wrote it somewhere else ("slack"): shown with a badge
        /// Who wrote an assistant message when it isn't ChatView's own persona: "neo" for Neo's
        /// replies from the HOL session, shown on his own card (2026-12-03); "notice" for Aura's
        /// note that Neo launched (never merged with a reply).
        public var speaker: String?
        /// Neo's card when he wrote this reply (his model and permissions then).
        public var lead: NeoLeadCard?
        /// An error the HOL Terminal can fix (a missing Neo phase): the row offers to open it.
        public var opensHOLTerminal = false
        public var answeredElsewhere: String?  // an approval card answered from there ("slack")
        public var advice: ModelAdvice?  // an advice card's advice
        public var adviceAnswer: String?  // how the user answered it ("keep"); nil until answered
        /// When it was said: now for a new message, the server's stamp for a restored one, nil when it has none.
        public var time: Date? = Date()

        public init(role: Role, text: String, actions: [PendingAction] = [], decisions: [Bool]? = nil, edited: Bool = false,
                    incoming: IncomingMessage? = nil, developer: String? = nil, origin: String? = nil) {
            self.role = role
            self.text = text
            self.actions = actions
            self.decisions = decisions
            self.edited = edited
            self.incoming = incoming
            self.developer = developer
            self.origin = origin
        }

        /// A card asking about the files a Developer changed (one action per file).
        /// A Developer card's files, by digest: the answer names them.
        public var changeDigests: [String] {
            actions.map { if case let .string(digest)? = $0.args?["digest"] { digest } else { "" } }
        }
        public var isFileChanges: Bool { role == .approval && !actions.isEmpty && actions.allSatisfy { $0.tool == "apply_change" } }

        public static func message(_ m: IncomingMessage) -> Item {
            Item(role: .incoming, text: m.plainText, incoming: m)
        }
    }

    public internal(set) var items: [Item] = []
    public private(set) var phase: Phase = .idle {
        didSet {  // a request that waited for the chat to be free goes once whatever ended here is done (P9)
            if phase == .idle, oldValue != .idle { Task { @MainActor [weak self] in self?.sendDueGoalRequest() } }
            let waits = phase == .awaitingApproval
            if waits != (oldValue == .awaitingApproval) { onWaitingForUser(waits) }
        }
    }
    public var connection: Connection = .starting
    /// Server-observed runtime and governance evidence, refreshed every 30 seconds while connected.
    public private(set) var health: Health?
    /// The chat box's choice: hand messages to this Developer ("claude", "codex"), or nil (Aura decides).
    public var developer: String?
    /// The Aura model chosen beside the chat box; it starts on the saved Startup model (`adopt`).
    /// nil is "Automatic": each message goes to its role's model (Chat, Web search, Deep research).
    public var chatModel: ModelChoice?
    @ObservationIgnored private var startupApplied = false  // the Startup model was put in the chat box
    /// The concrete model the server selected for the most recent automatic Aura turn.
    public private(set) var automaticModel: ModelChoice?
    /// The last completed local inference, measured by the server around the actual model stream.
    public private(set) var localPerformance: LocalModelPerformance?
    /// The active model's safe prompt capacity. It is refreshed after model changes and turns.
    public private(set) var chatInputCapacity: ChatInputCapacity?
    /// A prompt rejected before Aura could answer; the composer restores it instead of losing text.
    public private(set) var lastRejectedInput: String?
    /// Bumped when the panel opens so the input field can take focus.
    public var focusRequests = 0
    /// Files dropped on ChatView from outside the Vault, waiting for the user's choice (T4).
    public private(set) var pendingDrop: PendingDrop?
    /// Lines the composer adds for dropped files ("Attached: …"); a new id each time.
    public private(set) var attachedText: AttachedText?
    /// Why a dropped file wasn't attached, shown on the drop card's line until the next drop.
    public private(set) var dropNotice: String?
    /// A turn running elsewhere (the owner's Slack command), drawn from the mirror feed: its id.
    public private(set) var remoteTurn: String?
    /// A Slack command's turn ended: Aura's answer there (the app posts a Mac notification).
    @ObservationIgnored public var onRemoteAnswer: (IncomingMessage) -> Void = { _ in }
    @ObservationIgnored private var remoteStart = 0  // where the Slack turn's items begin
    @ObservationIgnored private var remotePlace = "Slack"

    @ObservationIgnored private var momentRequest = UUID()
    public var momentOptions = MomentOptions() {
        didSet { momentRequest = UUID() }
    }

    public var transport: (any AuraTransport)? {
        didSet {
            momentOptions = MomentOptions()
            if let transport {
                let request = momentRequest
                Task {
                    if let result = try? await transport.moments(.init("options")), momentRequest == request {
                        momentOptions = result.options
                    }
                }
            }
            healthPolling?.cancel()
            if transport != nil {
                connection = .connected
                startHealthPolling()
                Task { await refreshChatInputCapacity() }
            } else {
                health = nil
                chatInputCapacity = nil
            }
        }
    }

    // Voice and identity (Sprint 4). The server owns them; these mirror it.
    public private(set) var voice = VoiceProfile()
    public private(set) var persona = PersonaInfo.initial
    public private(set) var voices: [VoiceInfo] = []
    /// Server-owned model role choices. API keys themselves are never sent back to the app.
    public private(set) var modelCatalog: ModelCatalog?
    /// The local models for the Models window's Local page.
    public internal(set) var localModels: LocalModels?  // internal: snapshot tests fill it
    /// The current provider/model download or install operation, if any.
    public private(set) var downloadProgress: DownloadProgress?
    /// Invalidate a pending transcript before replacing the visible chat, even when both are empty.
    public private(set) var dictationContext = UUID()
    /// The saved chats for the new-chat menu (vault Chats/), newest first.
    public private(set) var savedChats: SavedChats?
    /// The running plan, for the progress line (refreshed after every turn and every card answered).
    public internal(set) var activePlan: ActivePlan?
    /// Stage J: the project this chat is about, for the panel beside it; nil when it has none.
    public internal(set) var journey: Journey?
    /// The chat `journey` was read for.
    @ObservationIgnored private var journeyChat: String?
    /// The newest plan, when it stopped itself and asks what to do (the Creative Process T4).
    public internal(set) var escalatedPlan: ActivePlan?
    private var dismissedEscalation: String?
    /// Developer account readiness, including the result of an explicit isolated connection check.
    public private(set) var developerInfo: DeveloperInfo?
    /// Speaks replies and approval requests when spoken replies are on.
    public var speech: SpeechController? {
        didSet { speech?.profile = voice }
    }
    @ObservationIgnored private var speakingItem: UUID?
    /// A Developer build started from the chat (the app then follows it, to say when it's ready).
    @ObservationIgnored public var onBuildStarted: (String) -> Void = { _ in }
    /// A card began (true) or stopped (false) waiting for the user, so the app can say so outside its window.
    @ObservationIgnored public var onWaitingForUser: (Bool) -> Void = { _ in }
    /// Installed by the desktop host when the HOL Terminal is available.  ChatView can invoke it
    /// only from its explicit Reviewer action; ordinary chat sends never consult this callback.
    @ObservationIgnored public var onForwardHOLFeedback: (@MainActor (String, String) async -> Bool)?
    /// Sends Trinity's handoff to Neo through the same checked envelope (the user pressed Forward).
    @ObservationIgnored public var onForwardNeoHandoff: (@MainActor (String) async -> Bool)?
    /// The user's answer to a site Neo or Trinity asked to read (the Web Reader): true approves the host.
    @ObservationIgnored public var onDecideSite: (@MainActor (String, Bool) async -> Bool)?
    /// Sites Neo or Trinity are waiting to read, mirrored from the HOL store. Each shows a card here.
    public private(set) var siteRequests: [SiteRequest] = []
    public private(set) var decidingSite: String?

    public func mirrorSiteRequests(_ requests: [SiteRequest]) { siteRequests = requests }

    /// The user's answer to a search Aura's session asked to make: true sends that one query, once.
    @ObservationIgnored public var onDecideSearch: (@MainActor (String, Bool) async -> Bool)?
    /// Searches waiting for the user, mirrored from the HOL store. Each shows a card here.
    public private(set) var searchRequests: [SearchRequest] = []
    public private(set) var decidingSearch: String?

    public func mirrorSearchRequests(_ requests: [SearchRequest]) { searchRequests = requests }

    /// Allow or Deny one waiting search. Deny is the default answer, and no answer in time is a Deny.
    public func decideSearch(_ requestID: String, allow: Bool) {
        guard decidingSearch == nil, let decide = onDecideSearch else { return }
        decidingSearch = requestID
        Task { @MainActor [weak self] in
            _ = await decide(requestID, allow)
            self?.decidingSearch = nil
        }
    }

    /// S5: the user's answer to one of Neo's image pull cards; the host sends it to the HOL store.
    @ObservationIgnored public var onDecidePull: (@MainActor (String, Bool, String?) async -> Bool)?
    /// Neo's image pulls waiting for the user, mirrored from the HOL store. Each shows a card here.
    public private(set) var pullRequests: [SandboxPullRequest] = []
    public private(set) var decidingPull: String?

    public func mirrorPullRequests(_ requests: [SandboxPullRequest]) { pullRequests = requests }

    /// Allow or Deny one pull card on screen. Deny is the default, and no answer in time is a Deny. An
    /// Allow carries that card's own digest (none on the lookup card), so it allows only what was shown.
    public func decidePull(_ requestID: String, allow: Bool) {
        guard decidingPull == nil, let decide = onDecidePull,
              let request = pullRequests.first(where: { $0.id == requestID }) else { return }
        decidingPull = requestID
        Task { @MainActor [weak self] in
            _ = await decide(requestID, allow, allow ? request.digest : nil)
            self?.decidingPull = nil
        }
    }

    /// Allow or Deny one waiting site. Deny is the default answer, and no answer in time is a Deny.
    public func decideSite(_ requestID: String, allow: Bool) {
        guard decidingSite == nil, let decide = onDecideSite else { return }
        decidingSite = requestID
        Task { @MainActor [weak self] in
            _ = await decide(requestID, allow)
            self?.decidingSite = nil
        }
    }
    /// Handoffs already forwarded, by the reply that carried them, so a card can't be sent twice.
    public private(set) var forwardedHandoffs: Set<UUID> = []
    /// Explicit approval callback for a Neo task already marked pending by the HOL Lead. Ordinary
    /// ChatView messages never invoke this path.
    @ObservationIgnored public var onDecideHOLTask: (@MainActor (String, Bool) async -> Bool)?
    /// The user's answer to the plan card (create-full-cycle-design.md, P3/P4). The host sends it to the
    /// HOL session; it returns why the server refused, or nil. Nothing else approves a plan.
    @ObservationIgnored public var onDecideHOLPlan: (@MainActor (Bool) async -> String?)?
    @ObservationIgnored public var onBoundPlan: (@MainActor (NeoPlanState, Bool) async -> String?)?
    @ObservationIgnored public var onClarifyPlan: (@MainActor (CreateIntent, String) async -> String?)?
    /// P6: the acceptance-test card's answer, sent the same way.
    @ObservationIgnored public var onAcceptance: (@MainActor (AcceptanceTest, Bool, String) async -> String?)?
    /// P9: the answer between two cycles of a goal, sent the same way.
    @ObservationIgnored public var onGoalAnswer: (@MainActor (NeoGoal, String) async -> String?)?
    /// The server's requests this session already sent to Trinity, so a poll never sends one twice.
    private var sentGoalRequests: Set<String> = []
    /// The ones that ended in an error before the server could say so itself.
    private var failedGoalRequests: Set<String> = []
    /// The running turn is such a request, so Stop also ends the ones that would follow by themselves.
    private var runningGoalRequest: String?
    @ObservationIgnored private var goalRequestReplied = false
    /// Answered, until the next poll brings what the server owes then.
    private var answeredGoalRequests: Set<String> = []
    @ObservationIgnored private var goalRequestsStopped = false
    @ObservationIgnored private var startingNewChat = false
    public private(set) var decidingHOLPlan = false {
        didSet {  // the answer's own reply may have brought the next request (P9)
            if oldValue, !decidingHOLPlan { Task { @MainActor [weak self] in self?.sendDueGoalRequest() } }
        }
    }
    public private(set) var holPlanError: String?
    /// Trinity's plan as the server holds it, while a session runs: the plan card's content.
    public var holPlan: NeoPlanState? { holSessionActive ? holNeo?.plan : nil }

    /// Approve or Deny the plan the card shows. Approve starts Create's first turn, so the card stays
    /// busy until that work stops.
    public func clarifyPlan(_ intent: CreateIntent, answer: String) {
        guard !decidingHOLPlan, holPlan?.intent == intent, let sender = onClarifyPlan else { return }
        decidingHOLPlan = true
        holPlanError = nil
        Task { @MainActor [weak self] in
            let problem = await sender(intent, answer)
            self?.holPlanError = problem
            self?.decidingHOLPlan = false
        }
    }

    public func decideHOLPlan(approve: Bool, shown: NeoPlanState? = nil) {
        guard !decidingHOLPlan, let plan = holPlan, approve ? plan.canApprove : plan.canDeny,
              let sender = onDecideHOLPlan else { return }
        let bound = onBoundPlan
        if plan.bound(approve) && (shown != plan || bound == nil) { return }
        if approve { goalRequestsStopped = false }  // the user goes on: what this cycle's Ship owes is asked for again
        decidingHOLPlan = true
        holPlanError = nil
        Task { @MainActor [weak self] in
            let problem: String?
            if plan.bound(approve), let bound { problem = await bound(plan, approve) }
            else { problem = await sender(approve) }
            self?.holPlanError = problem
            self?.decidingHOLPlan = false
        }
    }

    public func answerGoal(_ shown: NeoGoal, _ answer: String) {
        guard !decidingHOLPlan, holPlan?.goal == shown, shown.isBetweenCycles, let sender = onGoalAnswer else { return }
        goalRequestsStopped = false
        decidingHOLPlan = true
        holPlanError = nil
        Task { @MainActor [weak self] in
            let problem = await sender(shown, answer)
            self?.holPlanError = problem
            self?.decidingHOLPlan = false
        }
    }

    /// P9 and P10: when a cycle ships the server owes Trinity a request (the Learn draft, then the next plan). The app
    /// only says when the chat is free: the server writes the request, and what she plans waits for its own card.
    private func sendDueGoalRequest(askedAgain: Bool = false) {
        guard holSessionActive, let goal = holPlan?.goal, let said = goal.dueNotice, !sentGoalRequests.contains(goal.due),
              !goal.paused || askedAgain, !goalRequestsStopped, !startingNewChat, !decidingHOLPlan, canSend, let transport else { return }
        sentGoalRequests.insert(goal.due)
        failedGoalRequests.remove(goal.due)
        runningGoalRequest = goal.due
        goalRequestReplied = false
        var notice = Item(role: .aura, text: said)
        notice.speaker = "notice"
        items.append(notice)
        trinityTurns.insert(notice.id)
        run(transport.planChat(engine: developer ?? Self.trinityEngine(among: developerInfo?.engines)))
    }

    /// A request that is still due and ended without an answer: the user can send it again, or skip a Learn draft.
    public func goalRequestFailed(_ goal: NeoGoal) -> Bool {
        !goal.due.isEmpty && !goalRequestRuns && !answeredGoalRequests.contains(goal.due)
            && (goal.paused || goalRequestsStopped || failedGoalRequests.contains(goal.due))
    }

    public var goalRequestRuns: Bool { runningGoalRequest != nil }

    public func retryGoalRequest(_ shown: NeoGoal) {
        guard holPlan?.goal == shown, goalRequestFailed(shown), canSend else { return }
        goalRequestsStopped = false
        sentGoalRequests.remove(shown.due)
        sendDueGoalRequest(askedAgain: true)
    }

    public func decideAcceptance(_ shown: AcceptanceTest, approve: Bool, note: String) {
        guard !decidingHOLPlan, shown.canAnswer, holPlan?.acceptance == shown, let sender = onAcceptance else { return }
        decidingHOLPlan = true
        holPlanError = nil
        Task { @MainActor [weak self] in
            let problem = await sender(shown, approve, note)
            self?.holPlanError = problem
            self?.decidingHOLPlan = false
        }
    }

    /// A selected Codex/Claude turn is sent through the approved HOL session instead of the
    /// one-shot /v1/chat ask_developer handoff. The desktop host installs these callbacks.
    @ObservationIgnored public var onDeveloperMessage: (@MainActor (String, String) async throws -> HOLMessageResult)?
    @ObservationIgnored public var onDeveloperDecision: (@MainActor ([Bool], [String]) async throws -> HOLMessageResult)?
    /// With no Neo session, a Codex/Claude Code choice launches Neo with the defaults and then talks
    /// to Trinity (the user, 2026-12-03). Returns the lines to show; throws `NeoLaunchIncomplete`.
    /// Launch Neo from ChatView with the defaults and the blueprint the user confirmed on the card
    /// (nil only where no proposal step is wired).
    @ObservationIgnored public var onLaunchNeo: (@MainActor (NeoBlueprint?) async throws -> [String])?
    /// HOL Choice 1 · Goal and Blueprint (D11): Aura's proposal for the user's message.
    @ObservationIgnored public var onProposeBlueprint: (@MainActor (String) async throws -> NeoBlueprint)?
    /// Change in the HOL Terminal: the card's blueprint opens in Choice 1, unconfirmed.
    @ObservationIgnored public var onOpenBlueprintInHOL: (@MainActor (NeoBlueprint) -> Void)?

    /// ChatView's blueprint card: the proposal, the message and the engine it would launch with.
    public struct PendingBlueprint: Equatable {
        public let blueprint: NeoBlueprint
        public let message: String
        public let developer: String
        /// Whether the sandbox tool was on when the card was made: the card then says where its commands run (S6).
        public var sandboxTool = false
    }
    /// Whether the sandbox tool is on now, read from the server by the app's HOL store (S6).
    @ObservationIgnored public var onSandboxTool: @MainActor () async -> Bool = { false }
    /// Nothing launches while this is set, until the user confirms it.
    public private(set) var pendingBlueprint: PendingBlueprint?
    /// The message whose blueprint the user took to the HOL Terminal ("Change in the HOL Terminal").
    /// Trinity gets it when that session starts, as she does after Confirm and launch: it was
    /// dropped before (live run, 2026-12-06). Any newer message replaces it.
    public private(set) var messageForTrinity: PendingBlueprint?
    private var proposingBlueprint = false
    private var launchingNeo = false  // Stop then lets the launch finish but asks Trinity nothing
    /// Trinity's engine when "Send to" is Trinity herself during a Neo session: Codex if it is ready,
    /// else Claude Code; Codex when neither is, so the server says why (code review, 2026-12-03).
    public static func trinityEngine(among engines: [EngineInfo]?) -> String {
        let ready = Set((engines ?? []).filter { $0.problem == nil }.map(\.name))
        return ["codex", "claude"].first { ready.contains($0) } ?? "codex"
    }
    @ObservationIgnored public var onStopDeveloper: (@MainActor () async -> Void)?
    public private(set) var holSessionActive = false
    public private(set) var forwardingHOLFeedback = false
    /// Read-only HOL capability decisions mirrored into the ChatView audit stream.
    public private(set) var holCapabilityEvents: [HOLCapabilityEvent] = []
    public private(set) var reviewerFeedbackError: String?
    /// Read-only Neo projection mirrored from the HOL Terminal; it is never used to authorize work
    /// and is not rendered in the main ChatView. Dedicated agent chat windows may consume it later.
    public private(set) var holNeo: NeoOrchestrationState?
    @ObservationIgnored private var personaBeforeNeo: PersonaInfo?

    public var holNeoAgentMessages: [NeoAgentMessage] {
        guard let holNeo else { return [] }
        return holNeo.agents.compactMap { agent in
            guard let agentID = agent.agentID else { return nil }
            let task = holNeo.tasks.last { $0.assignedAgent == agent.name }
            // ChatView is an event projection, not a roster. An idle role with no task is
            // available in the HOL Terminal but has no user-facing activity to render here.
            guard task != nil || agent.status == .completed else { return nil }
            if let task, task.status == .idle, !task.hasPendingHumanApproval { return nil }
            let status = task?.status == .idle ? agent.status : (task?.status ?? agent.status)
            return NeoAgentMessage(agentID: agentID, text: task?.detail ?? agent.detail,
                                   status: status, taskID: task?.id ?? agent.taskID,
                                   requiresHumanApproval: task?.hasPendingHumanApproval == true,
                                   approvalID: task?.approvalID)
        }
    }

    /// The running (or last) turn; tests and the smoke tool await it.
    @ObservationIgnored public private(set) var turnTask: Task<Void, Never>?
    @ObservationIgnored private var healthPolling: Task<Void, Never>?
    /// Local-model servers often stream a word or token at a time. Rendering Markdown for every
    /// token makes a long response repeatedly reparse its entire bubble on the main actor.
    @ObservationIgnored private var pendingText = ""
    @ObservationIgnored private var textFlushTask: Task<Void, Never>?
    /// The server's stop endpoint waits for turn cleanup. Keep the composer locked until it
    /// returns, otherwise an immediate retry can race the server's turn lock and receive 409.
    @ObservationIgnored private var stopCleanupTask: Task<Void, Never>?
    @ObservationIgnored private var stopCleanupPending = false
    /// What a stream showed is not taken at its word after a turn that was stopped, or one whose stream
    /// couldn't be read whole: once the turn is over and the stop has finished, the server is asked what
    /// waits, and its answer is what the panel shows (`settleWhatWaits`). After a stopped turn the server
    /// holds no card, except a Developer's finished change (Aura's rulings, 2026-12-26).
    @ObservationIgnored private var askWhatWaits = false
    /// The stream of the turn that is open has said `stopped`: text after it is the server's, and is shown.
    @ObservationIgnored private var saidStopped = false
    /// A turn's stream is open: one typed here, or a Slack turn drawn from the feed.
    @ObservationIgnored private var turnOpen = false
    /// Moves whenever the conversation on screen moves on (a turn begins, or it is reloaded or replaced),
    /// so an answer about what waits that comes back afterwards is let go.
    @ObservationIgnored private var conversationMoves = 0
    /// The card that holds a Developer's file changes. Only its own answer goes to the Developer.
    @ObservationIgnored private var developerCard: UUID?
    @ObservationIgnored private var developerTurnActive = false

    public init() {}

    deinit {
        healthPolling?.cancel()
        stopCleanupTask?.cancel()
    }

    private func startHealthPolling() {
        healthPolling = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refreshHealth()
                try? await Task.sleep(for: .seconds(30))
            }
        }
    }

    public func refreshHealth() async {
        guard let transport else { return }
        health = try? await transport.health()
    }

    /// A store frozen in a given state: for previews and UI snapshot tests.
    public init(items: [Item], phase: Phase = .idle, connection: Connection = .connected) {
        self.items = items
        self.phase = phase
        self.connection = connection
    }

    public var canSend: Bool { phase == .idle && transport != nil }

    /// One message as plain text for the clipboard (Aura's Markdown rendered as text).
    public static func copyText(_ item: Item) -> String {
        switch item.role {
        case .aura: Markdown.plainText(item.text)
        case .approval: item.actions.map(\.description).joined(separator: "\n")
        default: item.text
        }
    }

    /// The whole conversation as plain text: who said what, in order (tool lines and cards
    /// included, so the record is complete).
    // MARK: read aloud (chat-read-aloud.md)

    /// The messages and cards that can be read, in order: status lines and empty items are left out.
    public var readable: [(item: Item, text: String)] {
        items.compactMap { item in ReadAloud.spoken(item).map { (item, $0) } }
    }

    /// Whether anything can be read, without rendering any text (the menu asks on every redraw).
    public var hasReadable: Bool { items.contains(where: ReadAloud.mayRead) }

    /// Read part of this chat aloud. `.from(n)` counts readable messages.
    public func readAloud(_ range: ReadAloud.Range) {
        let all = readable
        let chosen = all[range.indices(all.count)].map(\.text)
        guard !chosen.isEmpty else { return }
        speech?.read(chosen, id: "chat")
    }

    /// Read one message or card aloud; its icon stops it again.
    public func readItem(_ item: Item) {
        if speech?.reading == item.id.uuidString { speech?.stop(); return }
        guard let text = ReadAloud.spoken(item) else { return }
        speech?.read([text], id: item.id.uuidString)
    }

    /// Read from this message to the end.
    public func readFrom(_ item: Item) {
        guard let start = readable.firstIndex(where: { $0.item.id == item.id }) else { return }
        readAloud(.from(start))
    }

    /// Read part of a saved or archived chat without opening it or changing the current chat.
    public func readSavedChat(_ id: String, _ range: ReadAloud.Range) async {
        guard let transport else { return }
        do {
            let texts = try await transport.chatMessages(id).compactMap(ReadAloud.spoken)
            let chosen = Array(texts[range.indices(texts.count)])
            if !chosen.isEmpty { speech?.read(chosen, id: "saved:" + id) }
        } catch {
            items.append(Item(role: .error, text: "That chat couldn't be read aloud: \(error.localizedDescription)"))
        }
    }

    public func stopReading() { speech?.stop() }

    public func conversationText(you: String = "You") -> String {
        items.compactMap { item -> String? in
            switch item.role {
            case .user: item.developer.map { "\(you) (to \(EngineInfo.named($0)?.label ?? $0)): \(item.text)" } ?? "\(you): \(item.text)"
            case .aura: "\(persona.name): \(Markdown.plainText(item.text))"
            case .status: "  [\(item.text.replacingOccurrences(of: #"^\[Tool: [^\]]*\]\s*"#, with: "", options: .regularExpression))]"
            case .approval: "  [Approval: \(item.actions.map { $0.description.components(separatedBy: "\n").first ?? "" }.joined(separator: "; "))]"
            case .error: "  [\(item.text)]"
            case .task, .build: "  [\(item.role == .build ? "Building" : "Auditing") the \(item.text) skill]"
            case .incoming: "  [\(item.text)]"
            case .hol: "  [HOL session]\n\(item.text)"
            case .advice: "  [Model advice: \(item.advice?.recommendation ?? "")]"
            }
        }
        .joined(separator: "\n\n")
    }

    /// Keeps Neo's HOL output, bounded (Copy and diagnostics; Forward sends Trinity's reply instead,
    /// since Neo has his own output). Neo and Trinity work back and forth
    /// (the user, 2026-12-03): while his session runs, his replies from the HOL Terminal also show
    /// here on his own card. His steps and Aura's notices stay in the terminal.
    public func mirrorHOLTranscript(_ lines: [String]) {
        for line in lines where holSessionActive && line.hasPrefix("Neo: ") {
            var reply = Item(role: .aura, text: String(line.dropFirst(5)))
            reply.speaker = "neo"
            reply.lead = holNeo?.lead
            items.append(reply)
        }
        let update = lines.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !update.isEmpty else { return }
        holTranscript = boundedHOLTranscript(holTranscript.map { $0 + "\n" + update } ?? update)
    }

    /// The latest bounded, read-only output mirrored from the HOL Terminal (not forwarded to Neo).
    public private(set) var holTranscript: String?

    public var canForwardHOLFeedback: Bool {
        holSessionActive && onForwardHOLFeedback != nil && !forwardingHOLFeedback && !isBusy  // never half a reply
    }

    /// The user's messages that went to Trinity (code review, 2026-12-03): her replies are the ones
    /// that answer these, wherever the list is cleared or reloaded.
    var trinityTurns: Set<UUID> = []  // not private: a test draws the Forward card with a reply
    /// The Trinity turn whose reply was last forwarded to Neo, so a later note doesn't resend it.
    private var forwardedTrinityTurn: UUID?

    /// The latest Trinity turn and her whole reply to it (every text part, joined).
    private var latestTrinityTurn: (turn: UUID, reply: String, parts: [UUID])? {
        // A turn starts at the user's message, or at the notice of a request Aura's server made (the plan).
        guard holSessionActive, let start = items.lastIndex(where: {
            trinityTurns.contains($0.id) && ($0.role == .user || $0.speaker == "notice")
        }) else { return nil }
        let after = items[(start + 1)...]
        let end = after.firstIndex { $0.role == .user } ?? items.endIndex
        let parts = items[(start + 1)..<end].filter { $0.role == .aura && $0.speaker == nil && !$0.text.isEmpty }
        guard !parts.isEmpty, end == items.endIndex else { return nil }  // a later message isn't hers
        return (items[start].id, parts.map(\.text).joined(separator: "\n\n"), parts.map(\.id))
    }

    /// Trinity's latest reply in this Neo session: what "Forward to Neo" sends with the user's note.
    public var trinityLatestReply: String? { latestTrinityTurn?.reply }

    /// Records a capability transition without granting or invoking any capability.
    public func recordHOLCapabilityEvent(_ event: HOLCapabilityEvent) {
        holCapabilityEvents.append(event)
        items.append(Item(role: .hol, text: "[HOL Capability Audit] \(event.auditText)"))
    }

    /// Query the in-memory audit stream by time and/or resulting state.
    public func holCapabilityAudit(since: Date? = nil, state: HOLCapabilityState? = nil) -> [HOLCapabilityEvent] {
        holCapabilityEvents.filter { event in
            (since == nil || event.at >= since!) && (state == nil || event.state == state)
        }
    }

    /// `plan`: the session started with a confirmed blueprint, so Trinity is asked for the plan
    /// (create-full-cycle-design.md, P2). A message kept for her from ChatView goes instead: it is the
    /// user's own request for this session.
    public func setHOLSessionActive(_ active: Bool, plan: Bool = false) {
        if active { pendingBlueprint = nil }  // Neo runs: the card's launch no longer applies
        if active && !holSessionActive {
            holTranscript = nil  // a new session: never forward the last session's output
            trinityTurns = []
            forwardedTrinityTurn = nil
            sentGoalRequests = []
            failedGoalRequests = []
            answeredGoalRequests = []
            goalRequestsStopped = false
            personaBeforeNeo = persona
            persona = PersonaInfo(
                name: "Trinity",
                tone: "Cool-headed, precise, and collaborative",
                brevity: "Concise progress and review notes",
                formality: "Professional",
                backstory: "Planner, organizer, reviewer and reviser for Create, the user-facing name for the workflow. She routes tasks to the crew and hands Create work through the Forward card. Always call this workflow Create in user-facing replies.",
                style: ["Clear plans", "Evidence-first review", "Clear handoffs"],
                constraints: ["Cannot dispatch a Developer runtime", "Cannot bypass Create's HOL boundary", "Requires human approval"],
                history: persona.history,
                error: nil)
        } else if !active && holSessionActive, let previous = personaBeforeNeo {
            persona = previous
            personaBeforeNeo = nil
        }
        let started = active && !holSessionActive
        holSessionActive = active
        if !active {
            reviewerFeedbackError = nil
            holNeo = nil
        }
        // Only a session with an engine has a Trinity (the picker allows "Choose an engine"): without
        // one the message stays kept for a real launch (code review, 2026-12-07).
        if started, holNeo != nil, let waiting = messageForTrinity {
            messageForTrinity = nil
            // Only from idle (code review, 2026-12-07): a running turn or a waiting approval card
            // keeps its phase, and the user is told the message didn't go rather than left waiting.
            guard canSend, let transport else {
                var notice = Item(role: .aura, text: "Your earlier message didn't reach Trinity because Aura was busy. Send it again.")
                notice.speaker = "notice"
                items.append(notice)
                return
            }
            if let asked = items.last(where: { $0.role == .user && $0.text == waiting.message }) {
                trinityTurns.insert(asked.id)
            }
            run(transport.trinityChat(waiting.message, engine: waiting.developer))  // as after Confirm and launch
        } else if started, holNeo != nil, plan, !launchingNeo {
            // (A launch from ChatView's own card sends the user's message to Trinity itself.)
            guard canSend, let transport else {
                // Trinity's prompt carries the confirmed blueprint, so a typed request plans the same goal.
                var notice = Item(role: .aura, text: "Trinity wasn't asked for the plan, because Aura was busy or not connected. Ask her here: \"Plan this cycle.\"")
                notice.speaker = "notice"
                items.append(notice)
                return
            }
            var notice = Item(role: .aura, text: "Aura asked Trinity to plan this Create cycle from your confirmed blueprint.")
            notice.speaker = "notice"
            items.append(notice)
            trinityTurns.insert(notice.id)  // the turn's anchor, so her reply can be forwarded like any other
            // On an engine that reads Neo's workspace, as her typed turns are (the user, 2026-12-03).
            run(transport.planChat(engine: developer ?? Self.trinityEngine(among: developerInfo?.engines)))
        }
    }

    /// Mirrors Neo state for attribution only. This is intentionally separate from `send(_:)`.
    public func mirrorHOLNeo(_ state: NeoOrchestrationState?) {
        if state?.plan?.digest != holNeo?.plan?.digest || state?.plan?.acceptance != holNeo?.plan?.acceptance {
            holPlanError = nil  // another plan or test: its own card, no old refusal
        }
        holNeo = state
        sendDueGoalRequest()
    }

    /// Explicitly answers a pending Neo task through the HOL file-change approval path.
    public func decideHOLTask(approvalID: String, approve: Bool) {
        guard let sender = onDecideHOLTask else { return }
        Task { @MainActor in
            _ = await sender(approvalID, approve)
        }
    }

    /// This is intentionally a separate action from `send(_:)`.
    /// "Forward to Neo": Trinity's latest reply and the user's note, as reviewer feedback. It sent the
    /// HOL Terminal's own output until the live run (2026-12-03), which at the start is only the
    /// container's startup lines; Neo already sees his own output.
    public func forwardHOLFeedback(annotation: String, sent onSent: @escaping @MainActor (Bool) -> Void = { _ in }) {
        guard canForwardHOLFeedback, let sender = onForwardHOLFeedback else { return }
        let latest = latestTrinityTurn
        // A reply Neo already has (forwarded here, or as a handoff) isn't sent again: just the note.
        let alreadySent = latest.map { $0.turn == forwardedTrinityTurn || !forwardedHandoffs.isDisjoint(with: $0.parts) } ?? true
        let transcript = alreadySent ? "" : latest?.reply ?? ""
        guard !transcript.isEmpty || !annotation.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            reviewerFeedbackError = "Wait for Trinity's reply, or add a note for Create."
            return
        }
        forwardingHOLFeedback = true
        reviewerFeedbackError = nil
        Task { @MainActor [weak self] in
            let sent = await sender(transcript, annotation)
            guard let self else { return }
            if sent {
                if !transcript.isEmpty { forwardedTrinityTurn = latest?.turn }
            } else {
                reviewerFeedbackError = "It was not forwarded to Create. Check that its session is running."
            }
            forwardingHOLFeedback = false
            onSent(sent)
        }
    }

    public var canForwardNeoHandoff: Bool {
        holSessionActive && onForwardNeoHandoff != nil && !forwardingHOLFeedback
    }

    /// The user pressed Forward on Trinity's handoff in a reply. Nothing is sent otherwise.
    public func forwardNeoHandoff(from item: Item) {
        guard canForwardNeoHandoff, !forwardedHandoffs.contains(item.id),
              let handoff = NeoHandoff.extract(from: item.text), let sender = onForwardNeoHandoff else { return }
        forwardingHOLFeedback = true
        reviewerFeedbackError = nil
        Task { @MainActor [weak self] in
            let sent = await sender(handoff)
            guard let self else { return }
            if sent { forwardedHandoffs.insert(item.id) } else {
                reviewerFeedbackError = "Trinity's handoff was not forwarded. Check the active Create session."
            }
            forwardingHOLFeedback = false
        }
    }

    /// A busy terminal must not turn the conversation into an unbounded in-memory log.
    private func boundedHOLTranscript(_ text: String) -> String {
        let maximum = 24_000
        guard text.count > maximum else { return text }
        return "… earlier HOL output omitted …\n" + String(text.suffix(maximum))
    }
    /// The busy state belongs to a Slack command, not to something typed here.
    public var isAnsweringElsewhere: Bool { remoteTurn != nil && isBusy }
    /// The turn came from Slack, even while its card waits: its notification is `onRemoteAnswer`'s.
    public var isRemoteTurn: Bool { remoteTurn != nil }
    public var isBusy: Bool {
        phase == .thinking || phase.isPrefilling || phase == .waking || phase == .streaming || phase == .stopping
    }
    public var isStopping: Bool { phase == .stopping }

    /// The prefix of a Developer's live progress lines ("[Tool: Developer] · Claude Code: Writing …").
    public static let progress = "[Tool: Developer] · "

    public struct PendingDrop: Equatable, Sendable {
        public let paths: [String]
        public var names: [String] { paths.map { URL(fileURLWithPath: $0).lastPathComponent } }
    }

    public struct AttachedText: Equatable, Sendable {
        public let id = UUID()
        public let text: String
    }

    // MARK: - dropped files (T4)

    /// Files dropped anywhere on ChatView. A file in the Vault is attached at once by its Vault path;
    /// the rest wait for the drop card: Copy into Vault, Let Aura read it where it is, or Cancel.
    public func filesDropped(_ urls: [URL], vaultRoot: String? = nil) {
        let root = (vaultRoot ?? health?.vault).map { URL(fileURLWithPath: $0).standardizedFileURL.path }
        var inside: [String] = []
        var outside: [String] = []
        for url in urls where url.isFileURL {
            let path = url.standardizedFileURL.path
            if let root, !root.isEmpty, path.hasPrefix(root.hasSuffix("/") ? root : root + "/") {
                inside.append(String(path.dropFirst(root.count)).trimmingCharacters(in: CharacterSet(charactersIn: "/")))
            } else {
                outside.append(path)
            }
        }
        dropNotice = nil
        if !inside.isEmpty { attach(inside.map { "Attached: \($0)" }) }
        pendingDrop = outside.isEmpty ? nil : PendingDrop(paths: outside)
    }

    /// The drop card's answer. nil is Cancel (the default): nothing is sent and nothing is copied.
    public func resolveDrop(_ mode: DropMode?) async {
        guard let drop = pendingDrop else { return }
        pendingDrop = nil
        guard let mode, let transport else { return }
        do {
            let results = try await transport.attachFiles(drop.paths, mode: mode)
            var lines: [String] = []
            var refused: [String] = []
            for result in results {
                let name = URL(fileURLWithPath: result.path).lastPathComponent
                switch result.status {
                case "vault", "copied":
                    if let path = result.vaultPath { lines.append("Attached: \(path)") }
                case "granted":
                    lines.append("Attached (read where it is): \(result.grantedPath ?? result.path)")
                default:
                    refused.append("\(name): \(result.reason ?? "It wasn't attached.")")
                }
            }
            if !lines.isEmpty { attach(lines) }
            dropNotice = refused.isEmpty ? nil : refused.joined(separator: "\n")
        } catch {
            dropNotice = "The dropped files couldn't be attached: \(error.localizedDescription)"
        }
    }

    public func dismissDropNotice() { dropNotice = nil }

    private func attach(_ lines: [String]) {
        attachedText = AttachedText(text: lines.joined(separator: "\n"))
    }

    @discardableResult
    public func send(_ raw: String, expression: TurnExpression? = nil) -> Bool {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, canSend, let transport else { return false }
        if let limit = chatInputCapacity?.maxCharacters, text.count > limit {
            lastRejectedInput = text
            items.append(Item(role: .error, text: "This message is too large for the selected model's current context. Shorten or split it, or choose a larger-context model."))
            return false
        }
        // This marker is only for rejected input. Setting it for a successful send causes the
        // InputBar's recovery observer to restore the text after the composer has cleared it.
        lastRejectedInput = nil
        localPerformance = nil
        messageForTrinity = nil  // a newer message: the one waiting for Create's launch is no longer the request
        if developer == nil && chatModel == nil { automaticModel = nil }
        items.append(Item(role: .user, text: text, developer: developer))
        speech?.stop()  // a new message interrupts whatever Aura was saying
        speech?.beginReply()
        speakingItem = nil
        // While Neo runs, the chat box is Trinity: a Developer choice is her engine, and the server's
        // chat route runs her read-only on Neo's workspace. Only without Neo does the choice go to
        // the HOL session (65a76f1). Sending it to Neo's session instead refused the turn, or made
        // it a Neo turn (bug, 2026-12-03).
        let trinity = holSessionActive && holNeo != nil
        // While Neo runs, Trinity always answers on an engine that can read his workspace: Codex
        // when "Send to" is Trinity herself, never Aura's chat model (the user, 2026-12-03).
        let developer = trinity ? (developer ?? Self.trinityEngine(among: developerInfo?.engines)) : developer
        reviewerFeedbackError = nil  // a new message: an old Forward problem no longer applies
        if trinity, let developer {
            trinityTurns.insert(items[items.count - 1].id)  // the user's message just added
            run(transport.trinityChat(text, engine: developer))
        } else if let developer, !holSessionActive, let onLaunchNeo {
            if let onProposeBlueprint {
                proposeBlueprint(text, developer: developer, propose: onProposeBlueprint)
            } else {
                launchNeoThenTrinity(text, developer: developer, launch: { try await onLaunchNeo(nil) })
            }
        } else if let developer, let onDeveloperMessage, !trinity {
            runDeveloper(text, developer: developer, send: onDeveloperMessage)
        } else {
            let growth = developer == nil ? try? growthJournal?.moment(text, id: items[items.count - 1].id) : nil
            if developer == nil, momentOptions.recognition, let expression {
                run(transport.chat(text, model: chatModel, expression: expression), growth: growth)
            } else {
                run(transport.chat(text, developer: developer, model: developer == nil ? chatModel : nil), growth: growth)
            }
        }
        return true
    }

    /// Answer the pending approval card: one decision per action.
    /// `card`: the item whose button was pressed. Two cards can wait at once, and an answer must reach only its own.
    public func decide(_ approvals: [Bool], on card: UUID? = nil) {
        decide(decisions: approvals.map { $0 ? .allow : .deny }, on: card)
    }

    /// The same, where an answer can approve with edits (only fields the tool allows; the server
    /// checks).
    public func decide(decisions: [ApprovalDecision], on card: UUID? = nil) {
        guard phase == .awaitingApproval,
              let i = items.lastIndex(where: { $0.role == .approval && $0.decisions == nil && (card == nil || $0.id == card) }),
              decisions.count == items[i].actions.count
        else { return }
        // A Developer's card that was replaced, or that nothing can take the answer of: refused, never sent to Aura.
        if items[i].fromDeveloper, items[i].id != developerCard || onDeveloperDecision == nil { return }
        let edited = decisions.contains { if case .allowEdited = $0 { true } else { false } }
        items[i].decisions = decisions.map(\.approved)
        items[i].edited = edited
        speech?.stop()
        speech?.beginReply()
        if items[i].id == developerCard, let onDeveloperDecision {
            developerCard = nil
            let seen = items[i].changeDigests
            runDeveloperDecision(decisions.map(\.approved)) { try await onDeveloperDecision($0, seen) }
        } else if let transport {
            run(transport.approve(decisions: decisions, approvalID: items[i].actions.first?.approvalID), answering: items[i].id)
        }
    }

    /// Whether an answer to a card failed before its turn began, so the card on screen can't be
    /// trusted as answered: it was never sent (the card had no id), or the server answered the
    /// request with an error and no stream. A refusal means nothing was decided: another turn is
    /// running or the card isn't the one that waits (409), the answer wasn't one the route takes
    /// (422), the request was marked as Neo's while he acted (403). A failure of the server (5xx)
    /// means either that the card still waits or that its answer was taken and settled as not
    /// carried out. `showAgain` asks the server which, so both are counted (code review, 2026-12-25:
    /// a 500 left the card looking answered while the server still waited on it).
    static func nothingDecided(_ error: Error) -> Bool {
        switch error as? AuraClientError {
        case .noCardID, .http: true
        default: false
        }
    }

    /// A card whose answer decided nothing is not left looking answered (code review, 2026-12-25).
    /// The server is asked what waits now, by the contract's core route for it, the one a second
    /// client is told to use (Aura's review, 2026-12-25). Its card, with its id, takes this one's
    /// place and can be answered; if nothing waits any more, the card goes. If the server can't be
    /// asked, the card is only made answerable again.
    func showAgain(_ card: UUID) async {
        var asked = false, waiting: PendingApproval?
        if let transport {
            do {  // not `try?`: no card waiting and no answer from the server are different things here
                waiting = try await transport.waitingApproval().flatMap { $0.actions.isEmpty ? nil : $0 }
                asked = true
            } catch {}
        }
        guard let i = items.firstIndex(where: { $0.id == card && $0.role == .approval }) else { return }
        if asked, waiting == nil {
            items.remove(at: i)
            return
        }
        // The card that waits is on screen already (two can wait at once): this one was the stale one, and goes.
        if let waiting, items.contains(where: { $0.id != card && $0.role == .approval && $0.decisions == nil && !$0.fromDeveloper
                                                && $0.actions.first?.approvalID == waiting.approvalId }) {
            items.remove(at: i)
            phase = .awaitingApproval
            return
        }
        if let waiting { items[i].actions = waiting.actions.bound(to: waiting.approvalId) }
        items[i].decisions = nil
        items[i].edited = false
        phase = .awaitingApproval
    }

    /// Stop the reply being generated and stop speaking it. The server stops the turn (and a
    /// Developer's container) and, once it is cleaned up, ends the stream with `stopped`. If the
    /// server can't be asked, the stream is closed instead, which the server treats the same way.
    public func stop() {
        speech?.stop()
        // A second click used to start a second stop request before the first round trip ended.
        // Keep the original stream alive for its authoritative `stopped` event, but visibly and
        // logically lock the control after one request.
        guard isBusy else { return }
        guard !isStopping else { return }
        if runningGoalRequest != nil { goalRequestsStopped = true }
        if let remote = remoteTurn, let transport {  // a Slack command: the feed's `done` ends it here
            phase = .stopping
            stopCleanupPending = true
            askWhatWaits = true
            stopCleanupTask = Task { [weak self] in
                _ = try? await transport.stopTurn(id: remote)
                self?.finishStopCleanup()
            }
            return
        }
        if launchingNeo {  // a session start can't be taken back halfway: Trinity just isn't asked
            phase = .stopping
            return
        }
        if proposingBlueprint {  // nothing runs on the server yet: drop the proposal, quietly
            phase = .stopping
            turnTask?.cancel()
            return
        }
        if developerTurnActive, let onStopDeveloper {
            phase = .stopping
            stopCleanupPending = true
            stopCleanupTask = Task { [weak self] in
                await onStopDeveloper()
                self?.turnTask?.cancel()
                self?.finishStopCleanup()
            }
            return
        }
        guard let transport, let task = turnTask else {
            turnTask?.cancel()
            return
        }
        phase = .stopping
        stopCleanupPending = true
        askWhatWaits = true  // a card's event is passed over while stopping: the server says what waits
        stopCleanupTask = Task { [weak self] in
            let stopped = (try? await transport.stopTurn()) ?? false
            if !stopped { task.cancel() }
            self?.finishStopCleanup()
        }
    }

    private func finishStopCleanup() {
        stopCleanupPending = false
        stopCleanupTask = nil
        if phase == .stopping { phase = .idle }
        settleWhatWaits()
    }

    /// Ask the server what waits when a turn has given reason to (`askWhatWaits`) and is over. If the
    /// server can't be asked, what is on screen stays as it is, and it is asked again when the next
    /// turn ends. An answer that comes back after the conversation has moved on is let go, and the
    /// question is asked again: now, or when the turn that is open ends. Without that a card the
    /// server still holds could stay off screen while every message was refused for want of its
    /// answer (code review, 2026-12-26).
    private func settleWhatWaits() {
        guard askWhatWaits, !turnOpen, !stopCleanupPending, let transport else { return }
        askWhatWaits = false
        let moves = conversationMoves
        Task { [weak self] in
            let waiting: PendingApproval?
            do {
                waiting = try await transport.waitingApproval().flatMap { $0.actions.isEmpty ? nil : $0 }
            } catch {
                self?.askWhatWaits = true  // not now: when the next turn ends
                return
            }
            guard let self else { return }
            guard moves == self.conversationMoves, !self.turnOpen else {
                self.askWhatWaits = true  // the answer is of a conversation that has moved on since
                self.settleWhatWaits()
                return
            }
            self.showOnly(waiting)
        }
    }

    /// The server's word on what waits takes the place of what a stream showed. A card of the
    /// conversation that the server no longer holds goes, and the one it holds is shown, once. A
    /// Developer's own card belongs to the HOL session and is never touched here; neither is a card
    /// that carries no id, which can't be told from the one that waits.
    private func showOnly(_ waiting: PendingApproval?) {
        func open(_ item: Item) -> Bool { item.role == .approval && item.decisions == nil && !item.fromDeveloper }
        items.removeAll { open($0) && $0.actions.first?.approvalID != nil && $0.actions.first?.approvalID != waiting?.approvalId }
        if let waiting, !items.contains(where: { open($0) && $0.actions.first?.approvalID == waiting.approvalId }) {
            items.append(Item(role: .approval, text: "", actions: waiting.actions.bound(to: waiting.approvalId)))
        }
        if phase == .idle || phase == .awaitingApproval { phase = resting }
    }

    /// Close the stream at once (the server is gone, or the conversation is being replaced).
    private func cancelTurn() {
        flushPendingText()
        turnTask?.cancel()
        speech?.stop()
    }

    /// After the app (re)connects: show the conversation the server kept, any approval still
    /// waiting for an answer, and what a restart cut short. Only into an empty chat.
    public func restoreConversation() async {
        guard items.isEmpty, phase == .idle, let info = try? await transport?.conversation() else { return }
        guard items.isEmpty else { return }  // the user started typing meanwhile
        show(info)
    }

    /// The feed lost track (a gap it can't fill, or the server restarted): show the conversation
    /// as the server has it. Not while a turn typed here is streaming: its own stream is the truth.
    public func reloadConversation() async {
        guard !(isBusy && remoteTurn == nil), let info = try? await transport?.conversation() else { return }
        guard !(isBusy && remoteTurn == nil) else { return }
        flushPendingText()
        remoteTurn = nil
        turnOpen = false  // a Slack turn's `done` is not waited for any more
        phase = .idle
        show(info)
    }

    func show(_ info: ConversationInfo) {
        dictationContext = UUID()
        conversationMoves += 1
        // Keep the bubbles already shown (same place, role and text) as they are: new identities
        // would make the transcript redraw every bubble at once, which flashes it blank.
        let shown = items
        items = info.messages.enumerated().map { i, message in
            var item = Item(role: message.role == "user" ? .user : .aura, text: message.text, origin: message.origin)
            item.time = message.time.flatMap(ChatTime.parse)  // none recorded: no time is shown
            return i < shown.count && shown[i].role == item.role && shown[i].text == item.text ? shown[i] : item
        }
        if let note = info.recoveryNote {
            var item = Item(role: .status, text: note)
            item.time = nil  // rebuilt from the server's state: when it was said isn't known
            items.append(item)
        }
        if let pending = info.pending, !pending.actions.isEmpty {
            var card = Item(role: .approval, text: "", actions: pending.actions.bound(to: pending.approvalId))
            card.time = nil  // never the time of the reload (code review)
            items.append(card)
            phase = .awaitingApproval
        }
    }

    // MARK: - the mirror feed: turns that didn't start here

    @ObservationIgnored private var mirrorTask: Task<Void, Never>?
    @ObservationIgnored public private(set) var mirrorSeq = -1
    /// The first wait before reconnecting (doubling to 5 s); tests shorten it.
    @ObservationIgnored var mirrorRetry = 0.5

    /// Follow the server's mirror feed for as long as this transport lasts. A dropped connection
    /// is retried quietly from the last frame seen, so nothing on screen changes.
    public func followMirror() {
        mirrorTask?.cancel()
        mirrorSeq = -1
        mirrorTask = followFeed(from: { [weak self] in self?.mirrorSeq ?? -1 }, retry: mirrorRetry,
                                transport: { [weak self] in self?.transport },
                                apply: { [weak self] in self?.applyMirror($0) })
    }

    public func stopMirror() {
        mirrorTask?.cancel()
        mirrorTask = nil
    }

    /// A Slack turn's frames that arrived while this panel's own turn was still ending (the server
    /// releases the turn before its `done` reaches us): drawn once that turn has ended.
    @ObservationIgnored private var deferredFrames: [MirrorFrame] = []
    /// A card was waiting here when the Slack turn began; unless Slack answers it, it still waits.
    @ObservationIgnored private var cardWasWaiting = false

    func applyMirror(_ frame: MirrorFrame) {
        if frame.kind == MirrorFrame.unreadable {  // a frame that couldn't be read: the feed is not taken at its word
            mirrorSeq = max(mirrorSeq, frame.seq)
            askWhatWaits = true
            settleWhatWaits()  // now, or when the turn that is open ends
            return
        }
        mirrorSeq = frame.seq
        if frame.kind == "activity" { return }  // Aura's activity log: the Observer window's, not the chat's
        if frame.kind == "reset" {
            dictationContext = UUID()
            deferredFrames.removeAll()
            Task { await reloadConversation() }
            return
        }
        guard frame.origin != "mac" else { return }  // turns started here: drawn from their own stream
        if isBusy && remoteTurn == nil {  // this panel's own turn hasn't seen its `done` yet
            deferredFrames.append(frame)
            return
        }
        if frame.kind == "turn" {
            flushPendingText()
            cardWasWaiting = phase == .awaitingApproval
            turnOpen = true
            saidStopped = false
            conversationMoves += 1
            remoteTurn = frame.turnID
            remoteStart = items.count
            remotePlace = frame.place ?? "Slack"
            if let said = frame.said { items.append(Item(role: .user, text: said, origin: "slack")) }
            phase = .thinking
            return
        }
        guard let remote = remoteTurn, frame.turnID == remote else { return }  // a turn from before we joined
        if frame.kind == "answered" {  // the owner answered the waiting card from Slack
            if let i = items.lastIndex(where: { $0.role == .approval && $0.decisions == nil && !$0.fromDeveloper }) {
                items[i].decisions = []
                items[i].answeredElsewhere = "slack"
            }
            cardWasWaiting = resting == .awaitingApproval  // a Developer's card Slack can't answer
            return
        }
        if frame.kind == "done" {
            flushPendingText()
            let said = items[min(remoteStart, items.count)...].filter { $0.role == .aura }.map(\.text).joined(separator: "\n\n")
            let answer = said.isEmpty && phase == .awaitingApproval ? "Aura needs your OK." : said
            if !answer.isEmpty {
                onRemoteAnswer(IncomingMessage(id: frame.seq, source: "Slack", place: remotePlace, author: "Aura", text: answer,
                                               kind: "reply", at: Date().timeIntervalSince1970))
            }
            remoteTurn = nil
            if cardWasWaiting, items.contains(where: { $0.role == .approval && $0.decisions == nil }) {
                phase = .awaitingApproval  // Slack didn't answer it (e.g. "answer it on the Mac"): it still waits here
            }
            cardWasWaiting = false
            endTurn()
            if phase == .stopping { phase = .idle }
            return
        }
        if let event = frame.event { apply(event) }
    }

    // MARK: - live messages (Slack, Discord)

    /// Messages that arrived while Aura was replying: shown once the reply ends, so a reply is
    /// never split in two.
    @ObservationIgnored private var held: [IncomingMessage] = []

    /// New Slack or Discord messages, as cards in the conversation. (The server also gives them to
    /// Aura at the start of the user's next message.)
    public func receive(_ messages: [IncomingMessage]) {
        if isBusy {
            held += messages
            return
        }
        items += messages.map(Item.message)
    }

    // MARK: - voice and persona

    public func loadSettings() async {
        guard let settings = try? await transport?.settings() else { return }
        setVoice(settings.voice)
        persona = settings.persona
        if let catalog = try? await transport?.models() { adopt(catalog) }
        developerInfo = try? await transport?.developer()
        await loadChats()
    }

    /// The user picked a model in the chat box: load it now, so the next message doesn't wait for
    /// it. A llama.cpp model starts Aura's llama-server; picking another model stops it.
    public func pickChatModel(_ model: ModelChoice?) {
        let changed = model != chatModel
        chatModel = model
        startupApplied = true  // the user's pick: a later Settings load must not replace it
        guard changed, let model, let transport else { return }
        Task {
            try? await transport.prepareModel(model)
            await refreshHealth()  // the status shows the picked model (loading, or ready) right away
            await refreshChatInputCapacity()
        }
    }

    /// Refresh the model-aware composer budget without changing the selected model.
    public func refreshChatInputCapacity() async {
        guard let transport else {
            chatInputCapacity = nil
            return
        }
        chatInputCapacity = try? await transport.chatInputCapacity()
    }

    /// Take the server's model settings. The chat box starts on the saved Startup model (once, when
    /// the settings first load) and follows a later Startup change while it is still on the old one.
    /// A model the user picked, or "Automatic", stays. A Startup model the server can't run leaves
    /// the chat box on Automatic: Settings shows why, and a turn on it would only fail.
    private func adopt(_ catalog: ModelCatalog) {
        let previous = modelCatalog?.roles["startup"]
        modelCatalog = catalog
        if let selected = chatModel, !catalog.models(for: selected.provider).contains(selected.model) {
            // A provider refresh is authoritative: a deleted local model must not remain selected
            // in the chat menu or be reopened from Model settings.
            chatModel = nil
            startupApplied = false
        }
        if let automatic = automaticModel, !catalog.models(for: automatic.provider).contains(automatic.model) {
            automaticModel = nil
        }
        guard let startup = catalog.roles["startup"], catalog.startupModelProblem == nil else { return }
        if !startupApplied {
            startupApplied = true
            if chatModel == nil { chatModel = startup }
        } else if chatModel != nil && chatModel == previous {
            chatModel = startup
        }
    }

    public func updateModels(_ roles: [String: ModelChoice]) async -> String? {
        guard let catalog = try? await transport?.updateModels(ModelRoutingUpdate(roles: roles)) else {
            return "Aura could not save the model settings."
        }
        adopt(catalog)
        return nil
    }

    public func updateCodingEngine(_ engine: String) async -> String? {
        guard let transport else { return FriendlyMessage.offline }
        do {
            adopt(try await transport.updateCodingEngine(engine))
            return nil
        } catch let AuraClientError.http(_, message) {
            return message
        } catch {
            return FriendlyMessage.describe(error)
        }
    }

    /// Refresh only after the user asks; opening Settings does not contact a cloud provider.
    public func syncCloudModels() async -> String? {
        guard let transport else { return FriendlyMessage.offline }
        do {
            adopt(try await transport.syncCloudModels())
            return nil
        } catch let AuraClientError.http(_, message) {
            return message
        } catch {
            return FriendlyMessage.describe(error)
        }
    }

    public func updateSleepMode(_ mode: SleepMode) async -> String? {
        guard let transport else { return FriendlyMessage.offline }
        do {
            adopt(try await transport.updateSleepMode(mode))
            return nil
        } catch let AuraClientError.http(_, message) {
            return message
        } catch {
            return FriendlyMessage.describe(error)
        }
    }

    /// Downloading is deliberately a direct Settings action. The server permits only a model name
    /// through the local Ollama API and refreshes the picker after Ollama reports success.
    public func pullLocalModel(_ model: String) async -> String? {
        await pullLocalModel(ModelChoice(provider: "ollama", model: model))
    }

    /// Download a local Ollama tag or a llama.cpp GGUF source through the selected provider.
    public func pullLocalModel(_ choice: ModelChoice) async -> String? {
        let model = choice.model.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !model.isEmpty, let transport else { return FriendlyMessage.offline }
        do {
            adopt(try await transport.pullLocalModel(ModelChoice(provider: choice.provider, model: model)))
            return nil
        } catch let AuraClientError.http(_, message) {
            return message
        } catch {
            return FriendlyMessage.describe(error)
        }
    }

    /// Delete a selected local Ollama or llama.cpp model after the Model settings confirmation.
    public func deleteLocalModel(_ choice: ModelChoice) async -> String? {
        guard let transport else { return FriendlyMessage.offline }
        do {
            adopt(try await transport.deleteLocalModel(choice))
            await loadLocalModels()
            return nil
        } catch let AuraClientError.http(_, message) {
            return message
        } catch {
            return FriendlyMessage.describe(error)
        }
    }

    /// Install a missing Ollama, llama.cpp, or MLX-LM runtime from Models → Local.
    public func installProvider(_ provider: String) async -> String? {
        guard let transport else { return FriendlyMessage.offline }
        do {
            localModels = try await transport.installProvider(provider)
            return nil
        } catch let AuraClientError.http(_, message) {
            return message
        } catch {
            return FriendlyMessage.describe(error)
        }
    }

    /// Refresh the shared determinate progress snapshot used by all Local-model controls.
    public func loadDownloadProgress() async {
        if let progress = try? await transport?.downloadProgress() { downloadProgress = progress }
    }

    /// Report the voices this Mac can speak with, so Aura only ever names real ones.
    public func registerVoices(_ catalog: [VoiceInfo]) async {
        voices = catalog
        try? await transport?.registerVoices(catalog)
        // The server's list adds Aura's own neural voices, best first.
        if let all = try? await transport?.voices(), !all.isEmpty { voices = all }
    }

    public func updateVoice(_ patch: VoicePatch) async {
        guard let profile = try? await transport?.updateVoice(patch) else { return }
        setVoice(profile)
    }

    public func resetPersona() async {
        if let reset = try? await transport?.resetPersona() { persona = reset }
    }

    // MARK: - keys (Settings → Keys; values go to the macOS Keychain and never come back)

    public internal(set) var secrets: [SecretInfo] = []  // internal: snapshot tests fill it

    public func loadSecrets() async {
        if let listing = try? await transport?.secrets() { secrets = listing }
    }

    /// Fetch the Developers' state again (Model settings shows their models).
    public func refreshDeveloperInfo() async {
        if let info = try? await transport?.developer() { developerInfo = info }
    }

    /// Choose the model and effort one Developer runs `</>` sessions on (Model settings). nil: saved.
    public func setDeveloperModel(_ engine: String, model: String, effort: String) async -> String? {
        guard let transport else { return FriendlyMessage.offline }
        do {
            _ = try await transport.setDeveloperModel(engine, model: model, effort: effort, scope: "chat")
            developerInfo = try await transport.developer()
            return nil
        } catch let AuraClientError.http(_, message) {
            return message
        } catch {
            return FriendlyMessage.describe(error)
        }
    }

    /// Check the actual signed-in account without giving a Developer any conversation, vault, or source files.
    public func checkDeveloper(_ engine: String) async -> String? {
        guard let transport else { return FriendlyMessage.offline }
        do {
            _ = try await transport.checkDeveloper(engine)
            developerInfo = try await transport.developer()
            return nil
        } catch let AuraClientError.http(_, message) {
            return message
        } catch {
            return FriendlyMessage.describe(error)
        }
    }

    /// Store a key. Returns why it was refused (nil: saved).
    public func saveSecret(_ name: String, value: String) async -> String? {
        let value = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let transport else { return FriendlyMessage.offline }
        do {
            let saved = try await transport.setSecret(name, value: value)
            if let i = secrets.firstIndex(where: { $0.name == name }) { secrets[i] = saved } else { secrets.append(saved) }
            return nil
        } catch let AuraClientError.http(_, message) {
            return message
        } catch {
            return FriendlyMessage.describe(error)
        }
    }

    public func removeSecret(_ name: String) async {
        try? await transport?.deleteSecret(name)
        await loadSecrets()
    }

    private func setVoice(_ profile: VoiceProfile) {
        voice = profile
        speech?.profile = profile
    }

    /// The server went away (it restarts with fresh state): end the turn, expire any open card.
    public func connectionLost(_ reason: String) {
        cancelTurn()
        stopMirror()
        askWhatWaits = false  // there is no server to ask
        conversationMoves += 1
        remoteTurn = nil
        turnOpen = false
        for i in items.indices where items[i].role == .approval && items[i].decisions == nil {
            items[i].decisions = []  // expired
        }
        developerCard = nil
        phase = .idle
        transport = nil
        connection = .offline(reason)
    }

    public func newConversation() async {
        dictationContext = UUID()
        if runningGoalRequest != nil { goalRequestsStopped = true }  // it ends that request, as Stop does: the server pauses the chain
        startingNewChat = true  // the turn it cancels must not let a goal's request start under the reset
        defer {
            startingNewChat = false
            sendDueGoalRequest()
        }
        cancelTurn()
        await turnTask?.value
        let ended = turnTask
        do {
            try await transport?.newConversation()
        } catch {  // Aura is still in this chat, so it stays on screen, its waiting card included
            if remoteTurn == nil, turnTask == ended { phase = resting }  // not over a turn that runs now
            return await showRefusal(error)
        }
        dictationContext = UUID()
        conversationMoves += 1
        items.removeAll()
        messageForTrinity = nil  // it belonged to the conversation just left
        phase = .idle
        await loadChats()
    }

    /// The model catalog only (the Models window), without reloading voice, persona and chats.
    public func loadModelCatalog() async {
        if let catalog = try? await transport?.models() { adopt(catalog) }
    }

    /// The header's memory button is at work (one unload at a time).
    public private(set) var isUnloading = false

    /// The local models' disk caches, for the header's disk button (measured when it is hovered or opened).
    public private(set) var diskCaches = DiskCaches(caches: [], total: 0)
    public private(set) var isClearingCaches = false

    public func refreshDiskCaches() async {
        if let found = try? await transport?.diskCaches() { diskCaches = found }
    }

    /// Whether the user ticked "Prune uv's cache when Aura quits" in the disk menu (disk-cleanup.md
    /// T5). Off at every launch; it lasts only for this run of the app.
    public var pruneUVOnQuit = false

    /// Whether quitting asks about uv's cache first: only when the user ticked the prune.
    public var asksAboutUVAtQuit: Bool { pruneUVOnQuit }

    /// The clear waiting for the user's answer (disk-cleanup.md): picking an entry only asks.
    public private(set) var pendingClear: DiskCleanupConfirmation?

    /// Ask before clearing the chosen entries that have something to clear; nothing runs yet.
    public func askToClear(_ ids: [String]) {
        let chosen = diskCaches.caches.filter { ids.contains($0.id) && $0.canClear }
        pendingClear = chosen.isEmpty ? nil : DiskCleanupConfirmation(caches: chosen, listing: diskCaches.listing)
    }

    /// Cancel, the dialog's default: nothing is cleared.
    public func cancelClear() {
        pendingClear = nil
    }

    /// The user confirmed: clear what the dialog listed (the server lists again and keeps anything
    /// that became busy or changed since).
    public func confirmClear() async {
        guard let asked = takeConfirmedClear() else { return }
        await clearDiskCaches(asked.ids, listing: asked.listing)
    }

    /// The confirmed question, taken at once (in the button's action, before the dialog goes), so it
    /// never shows again while the clear starts.
    public func takeConfirmedClear() -> DiskCleanupConfirmation? {
        defer { pendingClear = nil }
        return pendingClear
    }

    /// Clear the chosen caches and say in the chat how much was freed. Models are never removed.
    public func clearDiskCaches(_ ids: [String], listing: String? = nil) async {
        guard let transport, !isClearingCaches, !ids.isEmpty else { return }
        isClearingCaches = true
        defer { isClearingCaches = false }
        let names = diskCaches.caches.filter { ids.contains($0.id) }.map(\.label)
        do {
            let after = try await transport.clearDiskCaches(ids, listing: listing)
            diskCaches = after
            let what = names.isEmpty ? "the disk cache" : names.joined(separator: " and ")
            let kept = after.kept ?? 0
            let keptText = kept == 0 ? "" : " \(kept) item\(kept == 1 ? " was" : "s were") kept: "
                + "they were in use or changed since the list was made."
            items.append(Item(role: .status, text: "Cleared \(what): freed \(DiskCaches.size(after.freed ?? 0)).\(keptText) Your models stay."))
        } catch let AuraClientError.http(_, message) {
            items.append(Item(role: .error, text: message))
        } catch {
            items.append(Item(role: .error, text: FriendlyMessage.describe(error)))
        }
    }

    /// Free the Mac's memory: unload every local model, and say which in the chat. Nothing else
    /// changes; the next message loads its model again.
    public func unloadModels() async {
        guard let transport, !isUnloading, canSend else { return }
        isUnloading = true
        defer { isUnloading = false }
        do {
            let names = try await transport.unloadModels()
            items.append(Item(role: .status, text: names.isEmpty ? "No model was loaded: nothing to unload."
                              : "Freed memory: unloaded \(names.joined(separator: " and ")). The next message loads its model again."))
        } catch let AuraClientError.http(_, message) {
            items.append(Item(role: .error, text: message))
        } catch {
            items.append(Item(role: .error, text: FriendlyMessage.describe(error)))
        }
    }

    /// One model's settings for the Model settings page, or why they couldn't be read.
    public func modelSettings(_ choice: ModelChoice) async -> Result<ModelSettingsInfo, ModelSettingsError> {
        guard let transport else { return .failure(ModelSettingsError(message: FriendlyMessage.offline)) }
        do {
            return .success(try await transport.modelSettings(choice))
        } catch let AuraClientError.http(_, message) {
            return .failure(ModelSettingsError(message: message))
        } catch {
            return .failure(ModelSettingsError(message: FriendlyMessage.describe(error)))
        }
    }

    /// Save one model's settings: the saved view, or the server's reason (a value out of range).
    public func saveModelSettings(_ choice: ModelChoice, _ values: [String: JSONValue]) async -> Result<ModelSettingsInfo, ModelSettingsError> {
        guard let transport else { return .failure(ModelSettingsError(message: FriendlyMessage.offline)) }
        do {
            return .success(try await transport.updateModelSettings(choice, values))
        } catch let AuraClientError.http(_, message) {
            return .failure(ModelSettingsError(message: message))
        } catch {
            return .failure(ModelSettingsError(message: FriendlyMessage.describe(error)))
        }
    }

    /// Refresh the Models window's Local page (what is installed and loaded changes on its own).
    public func loadLocalModels() async {
        if let state = try? await transport?.localModels() { localModels = state }
    }

    /// The words the progress line's Continue sends: a plan resumes on the next message (T7), for
    /// example after a Developer step ended the turn.
    public static let continuePlanText = "Continue the plan."

    /// Continue the running plan in a new turn.
    public func continuePlan() { send(Self.continuePlanText) }

    /// Stop the running plan: what isn't finished is skipped. A reply being written is stopped too.
    public func stopPlan() async {
        guard let transport else { return }
        if isBusy {  // stop the reply first, so the plan isn't saved by the turn at the same moment
            stop()
            for _ in 0..<60 where isBusy { try? await Task.sleep(for: .milliseconds(500)) }
        }
        if (try? await transport.stopPlan()) == nil {  // e.g. 409 while a turn still saved it: once more
            try? await Task.sleep(for: .seconds(1))
            _ = try? await transport.stopPlan()
        }
        await loadActivePlan()
    }

    /// Refresh the project panel (stage J). A failed read leaves what is shown: the panel never blinks
    /// away because the server was busy for a moment.
    public func loadJourney() async {
        guard let transport else { return }
        // Another chat is open than the one the panel was read for: its project is not this chat's, and
        // may hold entries that stay on this Mac. Cleared before the read, so a failed read shows nothing
        // of the chat before (Aura's ruling D on packet 39).
        let chat = savedChats?.current
        if chat != journeyChat {
            journey = nil
            journeyChat = chat
        }
        do {
            let read = try await transport.journey()
            guard savedChats?.current == chat else { return }  // the chat changed while the server answered
            journey = read
        } catch {
            return
        }
    }

    /// Refresh the running plan's progress line, and the plan that stopped itself, if one did.
    public func loadActivePlan() async {
        guard let transport else { return }
        let status = try? await transport.planStatus()
        activePlan = status?.plan
        let stopped = status?.escalated
        escalatedPlan = stopped?.id == dismissedEscalation ? nil : stopped
    }

    /// The user's choice for something the running plan needs that no tool covers (T7).
    public func answerGap(_ gap: ActivePlan.Gap, choice: String) async {
        guard let transport else { return }
        try? await transport.answerGap(name: gap.name, choice: choice)
        await loadActivePlan()
        if choice != "skip", canSend { continuePlan() }  // the step it added waits for Aura to take it up
    }

    /// Ask for a new plan toward the goal of the plan that stopped itself (T4). It is proposed on
    /// the ordinary plan card, so nothing starts without the user's answer there.
    public func replanEscalated() {
        guard let plan = escalatedPlan else { return }
        dismissEscalated()
        send("Plan: \(plan.goal)")
    }

    /// Put the stopped plan's line away. Changing the request is done in the chat box, as usual.
    public func dismissEscalated() {
        dismissedEscalation = escalatedPlan?.id
        escalatedPlan = nil
    }

    /// Refresh the new-chat menu's list (the server saves the open chat first).
    public func loadChats() async {
        if let chats = try? await transport?.chats() { savedChats = chats }
    }

    /// Open a saved chat: it becomes the conversation, and the next message carries on from it.
    public func openChat(_ id: String) async {
        guard !isBusy, id != savedChats?.current, let transport else { return }
        let info: ConversationInfo
        do { info = try await transport.openChat(id) } catch { return await showRefusal(error) }
        flushPendingText()
        items.removeAll()  // another chat: none of the bubbles carry over
        messageForTrinity = nil
        phase = .idle
        show(info)  // a card still waiting in it waits again
        await loadChats()
    }

    /// A change of chat the server refused: say why. The screen stays as it is, unless a failed open left
    /// Aura in another conversation: then that one is shown. Never over a turn that started meanwhile.
    private func showRefusal(_ error: Error) async {
        let before = savedChats?.current
        await loadChats()
        if before != nil, savedChats?.current != before, !isBusy,
           let info = try? await transport?.conversation(), !isBusy {
            flushPendingText()
            items.removeAll()
            messageForTrinity = nil
            phase = .idle
            show(info)
        }
        if case let AuraClientError.http(_, message) = error {
            items.append(Item(role: .error, text: message))
        } else {
            items.append(Item(role: .error, text: FriendlyMessage.describe(error)))
        }
    }

    /// Move a saved transcript between Recents and Archived without changing its contents.
    public func archiveChat(_ id: String, archived: Bool) async {
        guard !isBusy, let transport else { return }
        do {
            savedChats = try await transport.archiveChat(id, archived: archived)
        } catch let AuraClientError.http(_, message) {
            items.append(Item(role: .error, text: message))
        } catch {
            items.append(Item(role: .error, text: FriendlyMessage.describe(error)))
        }
    }

    /// Delete a saved transcript. If it is the open chat, the server returns the fresh conversation.
    public func deleteChat(_ id: String) async {
        guard !isBusy, let transport else { return }
        let current = id == savedChats?.current
        do {
            let info = try await transport.deleteChat(id)
            if current {
                flushPendingText()
                items.removeAll()
                messageForTrinity = nil
                phase = .idle
                show(info)
            }
            await loadChats()
        } catch let AuraClientError.http(_, message) {
            items.append(Item(role: .error, text: message))
        } catch {
            items.append(Item(role: .error, text: FriendlyMessage.describe(error)))
        }
    }

    /// "Keep current" on an advice card: nothing changes, and the card says so.
    public func keepCurrent(advice id: String) {
        guard let index = items.firstIndex(where: { $0.advice?.id == id }) else { return }
        items[index].adviceAnswer = "keep"
    }

    /// Advice comes with a plan card, so it can be answered while that card waits, never mid-reply.
    public var canAnswerAdvice: Bool { transport != nil && (phase == .idle || phase == .awaitingApproval) }

    /// An advice card's answer is being applied (a reload can take a few seconds).
    public private(set) var usingAdvice: String?
    /// "Use for this task" (scope "task") or "Use for Chat from now on" ("role") on an advice card.
    public func useAdvice(_ id: String, scope: String) async {
        guard let transport, usingAdvice == nil, canAnswerAdvice,
              let advice = items.first(where: { $0.advice?.id == id })?.advice else { return }
        usingAdvice = id
        defer { usingAdvice = nil }
        do {
            try await transport.useAdvice(id: id, scope: scope)
            // The chat box keeps its pick: the server treats it as no new pick while the task runs.
            // Found again after the wait: a new chat may have replaced the items meanwhile.
            guard let index = items.firstIndex(where: { $0.advice?.id == id }) else { return }
            items[index].adviceAnswer = scope
            if scope == "role", chatModel != nil { chatModel = advice.model }  // Chat's model from now on
            items.append(Item(role: .status, text: scope == "task"
                              ? "Using \(advice.recommendation) for this task. Aura goes back to \(advice.current.model) when it's done."
                              : "Chat now uses \(advice.recommendation)."))
        } catch let AuraClientError.http(_, message) {
            items.append(Item(role: .error, text: message))
        } catch {
            items.append(Item(role: .error, text: FriendlyMessage.describe(error)))
        }
    }

    // MARK: - events

    private func runDeveloper(_ text: String, developer: String,
                              send: @escaping @MainActor (String, String) async throws -> HOLMessageResult) {
        phase = .thinking
        developerTurnActive = true
        turnTask = Task { [weak self] in
            do {
                let result = try await send(developer, text)
                self?.applyDeveloperResult(result, developer: developer)
            } catch is CancellationError {
            } catch {
                self?.items.append(Item(role: .error, text: FriendlyMessage.describe(error)))
            }
            self?.developerTurnActive = false
            if let self, phase != .awaitingApproval && phase != .stopping { phase = resting }
            self?.drawDeferredFrames()
        }
    }

    /// Stage A in ChatView: Aura proposes; the card waits for Confirm, Change or Cancel.
    private func proposeBlueprint(_ text: String, developer: String,
                                  propose: @escaping @MainActor (String) async throws -> NeoBlueprint) {
        phase = .thinking
        pendingBlueprint = nil
        proposingBlueprint = true
        turnTask = Task { [weak self] in
            let outcome: Result<NeoBlueprint, Error>
            do { outcome = .success(try await propose(text)) } catch { outcome = .failure(error) }
            guard let self else { return }
            // S6: read for this card while the proposal still counts as in flight, so a Stop or a session
            // started meanwhile is seen by the checks below (code review, 2026-12-11).
            var sandboxTool = false
            if case .success = outcome { sandboxTool = await self.onSandboxTool() }
            self.proposingBlueprint = false
            let stopped = self.phase == .stopping || Task.isCancelled
            switch outcome {
            case let .success(blueprint) where !stopped && !self.holSessionActive:
                self.pendingBlueprint = PendingBlueprint(blueprint: blueprint, message: text, developer: developer,
                                                         sandboxTool: sandboxTool)
                // Said in the transcript too (the user, 2026-12-09): the card sits under the chat box, and
                // whoever follows the conversation instead of the window missed that it was waiting.
                var notice = Item(role: .aura, text: Self.blueprintWaitingNotice(kind: blueprint.kind))
                notice.speaker = "notice"
                self.items.append(notice)
            case let .failure(error) where !stopped && !(error is CancellationError):
                var item = Item(role: .error, text: FriendlyMessage.describe(error))
                item.opensHOLTerminal = true
                self.items.append(item)
            default:
                break
            }
            if self.phase == .thinking || self.phase == .stopping { self.phase = .idle }
        }
    }

    /// What the transcript says while the blueprint card waits. Nothing has started at that point.
    public static func blueprintWaitingNotice(kind: String) -> String {
        "Aura proposed a \(kind) blueprint. Nothing has started: your message is answered only after you press "
            + "Confirm and launch on the card under the chat box (or Cancel it)."
    }

    /// "Does this capture your intent?" Yes: launch with this blueprint, then Trinity answers.
    public func confirmPendingBlueprint() {
        guard let pending = pendingBlueprint, !isBusy else { return }  // never on top of a running turn
        pendingBlueprint = nil
        guard let onLaunchNeo, !holSessionActive else { return }
        launchNeoThenTrinity(pending.message, developer: pending.developer,
                             launch: { try await onLaunchNeo(pending.blueprint) })
    }

    public func changePendingBlueprintInHOL() {
        guard let pending = pendingBlueprint else { return }
        pendingBlueprint = nil
        messageForTrinity = pending
        var notice = Item(role: .aura, text: "Your message is kept: Trinity answers it when you launch Create in the HOL Terminal.")
        notice.speaker = "notice"
        items.append(notice)
        onOpenBlueprintInHOL?(pending.blueprint)
    }

    public func dismissPendingBlueprint() { pendingBlueprint = nil }

    private func launchNeoThenTrinity(_ text: String, developer: String,
                                      launch: @escaping @MainActor () async throws -> [String]) {
        phase = .thinking
        launchingNeo = true
        turnTask = Task { [weak self] in
            let outcome: Result<[String], Error>
            do { outcome = .success(try await launch()) } catch { outcome = .failure(error) }
            guard let self else { return }
            self.launchingNeo = false
            let stopped = self.phase == .stopping
            switch outcome {
            case let .success(lines):
                for line in lines where !line.isEmpty {
                    var notice = Item(role: .aura, text: line)
                    notice.speaker = "notice"
                    self.items.append(notice)
                }
                guard !stopped, let transport = self.transport else { self.phase = .idle; return }
                if let asked = self.items.last(where: { $0.role == .user && $0.text == text }) {
                    self.trinityTurns.insert(asked.id)
                }
                self.run(transport.trinityChat(text, engine: developer))  // Trinity, on this engine
                await self.turnTask?.value
            case let .failure(error):
                if !stopped && !(error is CancellationError) {
                    var item = Item(role: .error, text: FriendlyMessage.describe(error))
                    item.opensHOLTerminal = error is NeoLaunchIncomplete
                    self.items.append(item)
                }
                self.phase = .idle
            }
        }
    }

    private func runDeveloperDecision(_ decisions: [Bool],
                                      decide: @escaping @MainActor ([Bool]) async throws -> HOLMessageResult) {
        phase = .thinking
        developerTurnActive = true
        turnTask = Task { [weak self] in
            do {
                let result = try await decide(decisions)
                self?.applyDeveloperResult(result, developer: self?.developer ?? "codex")
            } catch is CancellationError {
            } catch {
                self?.items.append(Item(role: .error, text: FriendlyMessage.describe(error)))
            }
            self?.developerTurnActive = false
            if let self, phase != .awaitingApproval && phase != .stopping { phase = resting }
            self?.drawDeferredFrames()
        }
    }

    /// Between turns: a card still waiting (two can wait at once) keeps its buttons working.
    private var resting: Phase {
        items.contains { $0.role == .approval && $0.decisions == nil } ? .awaitingApproval : .idle
    }

    private func applyDeveloperResult(_ result: HOLMessageResult, developer: String) {
        // The server labels the lead's reply "Neo: " whichever engine runs him (2026-12-03).
        for line in result.output where !line.isEmpty {
            if line.hasPrefix("Neo: ") {
                var reply = Item(role: .aura, text: String(line.dropFirst(5)), developer: developer)
                reply.speaker = "neo"
                reply.lead = result.neo?.lead ?? holNeo?.lead
                items.append(reply)
            } else {
                items.append(Item(role: .status, text: line))
            }
        }
        if !result.changes.isEmpty {
            let actions = result.changes.map { change in
                PendingAction(tool: "apply_change", description: change.description,
                              args: ["path": .string(change.path), "change": .string(change.kind), "digest": .string(change.digest ?? "")])
            }
            for i in items.indices where items[i].fromDeveloper && items[i].decisions == nil { items[i].decisions = [] }  // replaced
            var card = Item(role: .approval, text: "", actions: actions)
            card.fromDeveloper = true
            items.append(card)
            developerCard = card.id
            phase = .awaitingApproval
        } else if phase != .stopping {
            phase = resting
        }
    }

    @ObservationIgnored public var growthJournal: OnionJournal?

    /// `answering`: the card this stream is the answer to, so that an answer that decided nothing
    /// doesn't leave the card looking answered.
    private func run(_ events: AsyncThrowingStream<AuraEvent, Error>, growth: OnionJournal.Moment? = nil, answering: UUID? = nil) {
        phase = .thinking
        turnOpen = true
        saidStopped = false
        conversationMoves += 1
        turnTask = Task { [weak self] in
            do {
                var answered = false, completed = false, failed = false
                for try await event in events {
                    self?.apply(event)
                    switch event {
                    case .text(let part): answered = answered || !part.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                    case .done: completed = true
                    case .error, .stopped, .approval: failed = true
                    default: break
                    }
                }
                if let self, let growthJournal, answered, completed, !failed, !isStopping, !Task.isCancelled {
                    do {
                        if let growth { try growthJournal.enqueue(growth) }
                        else { NotificationCenter.default.post(name: OnionJournal.growthArrived, object: growthJournal.file) }
                    }
                    catch { items.append(Item(role: .error, text: "Couldn’t save this learning moment to the Onion.")) }
                }
            } catch is CancellationError {
            } catch let error as URLError where error.code == .cancelled {
            } catch {
                self?.apply(.error(FriendlyMessage.turnFailed(error)))
                if error as? AuraClientError == .unreadableStream { self?.askWhatWaits = true }  // a card it showed may be none of the server's
                // A message the server refused (409) because a card waits, or a turn runs: the server knows of
                // something this panel may not show. Without this, a card it never showed would refuse every
                // message with nothing to answer (Aura's review, 2026-12-26). An answer's own refusal is
                // handled just below, by asking for that card.
                if answering == nil, case AuraClientError.http(status: 409, _) = error { self?.askWhatWaits = true }
                if let answering, ChatStore.nothingDecided(error) { await self?.showAgain(answering) }
            }
            self?.endTurn()
        }
    }

    func apply(_ event: AuraEvent) {
        // Preserve event ordering: a status, approval, error, or completion must appear after
        // all text that preceded it on the stream.
        if case .text = event {} else { flushPendingText() }
        if case .error = event {
            // Keep the rejected prompt available to the composer. It is cleared by the first
            // non-error event when the server accepted the turn.
        } else {
            lastRejectedInput = nil
        }
        switch event {
        case let .model(choice):
            if developer == nil && chatModel == nil { automaticModel = choice }
            Task { await refreshChatInputCapacity() }
        case let .performance(measured):
            localPerformance = measured
        case .thinking:
            if phase != .waking && !isStopping { phase = .thinking }
        case let .prefill(elapsed):
            if !isStopping { phase = .prefill(elapsed: elapsed) }
        case .waking:
            if !isStopping { phase = .waking }
        case let .status(text):
            guard !isStopping else { return }
            // A Developer's live progress: one line that keeps updating, not a line per step.
            if text.hasPrefix(Self.progress), let last = items.indices.last, items[last].role == .status,
               items[last].text.hasPrefix(Self.progress) {
                items[last].text = text
            } else {
                items.append(Item(role: .status, text: text))
            }
            if text.contains("Skill_Tool") {  // Gemma: installed skills get a spoken status line
                speech?.announce(text.replacingOccurrences(of: #"^\[Tool: [^\]]*\]\s*"#, with: "", options: .regularExpression))
            }
            phase = .streaming
        case let .text(text):
            // While stopping, what the model was still saying is not shown. What the server says after
            // `stopped` is: it is the turn's own last word (finished work that was dropped, and why).
            guard !isStopping || saidStopped else { return }
            goalRequestReplied = runningGoalRequest != nil
            queueText(text)
        case let .approval(actions):
            guard !isStopping else { return }
            finishSpokenSegment()
            items.append(Item(role: .approval, text: "", actions: actions))
            if remoteTurn == nil { speech?.approvalRequested(actions) }  // the verbal audit trail (not for Slack's)
            phase = .awaitingApproval
        case let .error(message):
            if let runningGoalRequest { failedGoalRequests.insert(runningGoalRequest) }
            items.append(Item(role: .error, text: message))
        case let .voice(profile):
            setVoice(profile)
            speech?.warmUp()  // e.g. "talk to me" just switched spoken replies on
        case let .persona(name):
            persona.name = name
        case let .advice(advice):
            var item = Item(role: .advice, text: advice.problem)
            item.advice = advice
            items.append(item)
        case let .adviceEnded(model):
            items.append(Item(role: .status, text: "The task is done: Aura is back on \(model.model)."))
        case let .task(id, skill):
            items.append(Item(role: .task, text: skill, actions: [PendingAction(tool: "task", description: id)]))
        case let .build(id, skill):
            items.append(Item(role: .build, text: skill, actions: [PendingAction(tool: "build", description: id)]))
            onBuildStarted(id)
        case let .stopped(partial):
            saidStopped = true
            askWhatWaits = true  // stopped from anywhere: the server dropped its card, or kept a Developer's change
            items.append(Item(role: .status, text: partial
                ? "Stopped. Whatever Aura had already done stays done."
                : "Stopped."))
        case .done:
            // A stopped turn ends this way too: only a reply counts as her answer.
            if let runningGoalRequest, goalRequestReplied, !isStopping { answeredGoalRequests.insert(runningGoalRequest) }
        }
    }

    /// Speak the last sentence of the current reply segment, then start a fresh one.
    private func finishSpokenSegment() {
        if remoteTurn != nil { speakingItem = nil; return }
        if let id = speakingItem, let item = items.first(where: { $0.id == id }) {
            speech?.reply(item.text, final: true)
        }
        speakingItem = nil
        speech?.beginReply()
    }

    /// Coalesce a token-level model stream into at most twenty visible Markdown updates per
    /// second. That reads as continuous at local-model speeds without returning to a costly
    /// full Markdown reparse for every token. The final buffer is synchronously flushed for
    /// every semantic stream boundary.
    private func queueText(_ text: String) {
        let startsSegment = speakingItem == nil
        pendingText += text
        // Keep the first word responsive: it moves the UI out of “Waking” immediately. Later
        // chunks for that same bubble are the expensive Markdown updates that can be batched.
        if startsSegment {
            flushPendingText()
            return
        }
        guard textFlushTask == nil else { return }
        textFlushTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(50))
            guard !Task.isCancelled else { return }
            self?.flushPendingText(cancelScheduledTask: false)
        }
    }

    private func flushPendingText(cancelScheduledTask: Bool = true) {
        if cancelScheduledTask { textFlushTask?.cancel() }
        textFlushTask = nil
        let text = pendingText
        pendingText = ""
        guard !text.isEmpty else { return }
        if let last = items.indices.last, items[last].role == .aura, items[last].speaker == nil {  // never into Neo's card
            items[last].text += text
        } else {
            finishSpokenSegment()  // Aura speaks again after a tool: a new segment
            items.append(Item(role: .aura, text: text))
            speakingItem = items[items.count - 1].id
        }
        // A sentence can only end at one of these: re-planning on every chunk would re-parse
        // the whole reply each time (quadratic on a long reply).
        if remoteTurn == nil, text.contains(where: { ".!?:;\n".contains($0) }) {  // Slack's replies aren't read aloud here
            speech?.reply(items[items.count - 1].text, final: false)
        }
        if !isStopping { phase = .streaming }  // text the server says after `stopped` is shown without leaving the stop
    }

    private func endTurn() {
        turnOpen = false
        runningGoalRequest = nil
        Task {
            await refreshHealth()  // the model's state just changed (loaded, or done): show it now
            await refreshChatInputCapacity()
            await loadChats()  // the chat was just saved: its title and time are current
            await loadActivePlan()  // a plan may have started, moved on or ended
            await loadJourney()  // the project's record may have gained a decision, or something that works
        }
        flushPendingText()
        if phase != .awaitingApproval && !stopCleanupPending {
            finishSpokenSegment()
            phase = resting
        }
        if !held.isEmpty, !isBusy {
            items += held.map(Item.message)
            held.removeAll()
        }
        drawDeferredFrames()
        settleWhatWaits()
    }

    /// A Slack turn that began while ours, or a Developer's, was ending.
    private func drawDeferredFrames() {
        guard !deferredFrames.isEmpty, !isBusy, remoteTurn == nil else { return }
        let frames = deferredFrames
        deferredFrames.removeAll()
        frames.forEach(applyMirror)
    }
}

/// Why a model's settings weren't saved (the server's own message).
public struct ModelSettingsError: Error, Equatable, Sendable {
    public let message: String
}
