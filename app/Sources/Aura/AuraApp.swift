import AppKit
import AuraKit
import AuraUI
import Carbon.HIToolbox
import SwiftUI
import UserNotifications

@main
struct AuraApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    var body: some Scene {
        Settings { EmptyView() }
            .commands {
                CommandGroup(replacing: .appTermination) {
                    Button("Quit Aura") { delegate.quitFromMenu() }
                        .keyboardShortcut("q", modifiers: .command)
                }
            }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private let store = ChatStore()
    private let briefQuitGuard = BriefQuitGuard()
    private let speechInput = WhisperInputController()
    private let audioRouting = AuraAudioRouting()
    private var server: ServerManager?
    private var statusItem: StatusItemController!
    private var panel: AuraPanel!
    private var hotKey: HotKey?
    private var alertTimer: Timer?
    private var menu: NSMenu!
    private var shownAlerts: [String] = []
    private var shownBuilds: [String] = []  // builds ready for review, in the menu
    private var buildCheck: Timer?
    /// HOL Phase 5: performs the computer actions the server has checked against the user's grant.
    private var computerLoop: ComputerActionLoop?
    private lazy var workshop = WorkshopStore { [weak self] in self?.store.transport }
    private var workshopWindow: NSWindow?
    private lazy var hol: HOLStore = {
        let hol = HOLStore { [weak self] in self?.store.transport }
        hol.onOutput = { [weak self] lines in
            self?.store.mirrorHOLTranscript(lines)
        }
        hol.onSessionStateChange = { [weak self, weak hol] active in
            // A session launched with a confirmed blueprint asks Trinity for the plan (P2).
            self?.store.setHOLSessionActive(active, plan: active && hol?.blueprintConfirmed == true)
        }
        hol.adviserModel = { [weak self] in self?.store.chatModel }
        store.onSandboxTool = { [weak hol] in  // S6: the blueprint card's sentence, from a fresh read
            await hol?.refreshSandbox()
            return hol?.sandbox?.tool == true
        }
        hol.plannerEngine = { [weak self] in
            guard let store = self?.store else { return nil }
            return store.developer ?? ChatStore.trinityEngine(among: store.developerInfo?.engines)
        }
        hol.onNeoStateChange = { [weak self] state in
            self?.store.mirrorHOLNeo(state)
        }
        hol.onSiteRequestsChange = { [weak self] requests in
            self?.store.mirrorSiteRequests(requests)
        }
        store.onDecideSite = { [weak hol] requestID, allow in
            guard let hol else { return false }
            return await hol.decideSite(requestID, allow: allow)
        }
        hol.onSearchRequestsChange = { [weak self] requests in  // a search Aura's session asks to make
            self?.store.mirrorSearchRequests(requests)
        }
        store.onDecideSearch = { [weak hol] requestID, allow in
            guard let hol else { return false }
            return await hol.decideSearch(requestID, allow: allow)
        }
        hol.onPullRequestsChange = { [weak self] requests in  // S5: Neo's image pull cards
            self?.store.mirrorPullRequests(requests)
        }
        store.onDecidePull = { [weak hol] requestID, allow, digest in
            guard let hol else { return false }
            return await hol.decidePull(requestID, allow: allow, digest: digest)
        }
        hol.onCapabilityEvent = { [weak self] event in
            self?.store.recordHOLCapabilityEvent(event)
        }
        store.onForwardHOLFeedback = { [weak hol] transcript, annotation in
            guard let hol else { return false }
            return await hol.sendReviewFeedback(transcriptSnippet: transcript, annotation: annotation)
        }
        store.onForwardNeoHandoff = { [weak hol] handoff in
            guard let hol else { return false }
            return await hol.sendReviewFeedback(transcriptSnippet: "", annotation: handoff, handoff: true)
        }
        store.onBoundPlan = { [weak hol] plan, approve in
            guard let hol else { return "Create isn't running." }
            return await hol.decidePlan(approve: approve, shown: plan) ? nil : (hol.planError ?? "Review the current plan.")
        }
        store.onClarifyPlan = { [weak hol] intent, answer in
            guard let hol else { return "Create isn't running." }
            return await hol.clarifyIntent(intent, answer: answer)
        }
        store.onDecideHOLPlan = { [weak hol] approve in
            guard let hol else { return "Create isn't running." }
            return await hol.decidePlan(approve: approve) ? nil : (hol.planError ?? "The plan wasn't decided.")
        }
        store.onGoalAnswer = { [weak hol] shown, answer in
            guard let hol else { return "Create isn't running." }
            return await hol.answerGoal(shown, answer) ? nil : (hol.planError ?? "The goal wasn't answered.")
        }
        store.onAcceptance = { [weak hol] shown, approve, note in
            guard let hol else { return "Create isn't running." }
            return await hol.decideAcceptance(shown, approve: approve, note: note) ? nil : (hol.planError ?? "The test wasn't decided.")
        }
        store.onDecideHOLTask = { [weak hol] approvalID, approve in
            guard let hol else { return false }
            return await hol.decideNeoTask(approvalID: approvalID, approve: approve)
        }
        store.onLaunchNeo = { [weak hol] blueprint in  // ChatView launches Neo with the defaults (2026-12-03)
            guard let hol else { throw HOLSessionError("The HOL session is unavailable.") }
            return try await hol.launchForChatView(blueprint: blueprint)
        }
        store.onProposeBlueprint = { [weak hol] message in  // HOL Choice 1's proposal, as ChatView's card
            guard let hol else { throw HOLSessionError("The HOL session is unavailable.") }
            return try await hol.blueprintForChatView(message)
        }
        store.onOpenBlueprintInHOL = { [weak self, weak hol] blueprint in
            hol?.editInChoiceOne(blueprint)
            self?.openHOLTerminal()
        }
        store.onDeveloperMessage = { [weak hol] engine, message in
            guard let hol else { throw HOLSessionError("The HOL session is unavailable.") }
            return try await hol.sendChatMessage(message, engine: engine)
        }
        store.onDeveloperDecision = { [weak hol] allowed, seen in
            guard let hol else { throw HOLSessionError("The HOL session is unavailable.") }
            return try await hol.decideChatChanges(allowed, seen: seen)
        }
        store.onStopDeveloper = { [weak hol] in
            await hol?.stopTerminal()
        }
        return hol
    }()
    private var holWindow: NSWindow?
    private var workstationWindow: NSWindow?
    private let observer = ObserverStore()  // Aura's own activity, live (docs/observer.md)
    private let ledger = ChangesStore()  // the Trust Ledger's Changes view and integrity badge (T8)
    private var observerWindow: NSWindow?
    private var onionWindow: NSWindow?
    private var observerClosing: NSObjectProtocol?
    private lazy var connections = ConnectionsStore(transport: { [weak self] in self?.store.transport },
                                                    openURL: { NSWorkspace.shared.open($0) })  // the user's browser
    private lazy var customServers = CustomServersStore(transport: { [weak self] in self?.store.transport })
    private var connectionsWindow: NSWindow?
    private lazy var permissions = PermissionStore(transport: { [weak self] in self?.store.transport })
    private var permissionsWindow: NSWindow?
    private var modelsWindow: NSWindow?
    private let modelsNavigation = ModelsNavigation()
    private let feed = MessageFeed()  // live Slack and Discord messages
    private let notifier = Notifier()

    func applicationDidFinishLaunching(_ notification: Notification) {
        store.growthJournal = OnionJournal()
        AppearanceInstallDefaults.register()
        // A menu-bar app, with no Dock icon. AURA_SHOW_IN_DOCK=1 runs it as a regular app for a debugging
        // session: tools that drive the screen list only regular apps, so they can't see it otherwise.
        let regular = ProcessInfo.processInfo.environment["AURA_SHOW_IN_DOCK"] == "1"
        NSApp.setActivationPolicy(regular ? .regular : .accessory)
        audioRouting.onInputDeviceChanged = { [weak self] deviceID in
            self?.speechInput.setInputDevice(deviceID)
        }
        audioRouting.startMonitoring()
        speechInput.setInputDevice(audioRouting.activeInputDevice?.objectID)
        let avatar = Bundle.main.image(forResource: "Avatar").map { Image(nsImage: $0) }
        let starfield = Bundle.main.image(forResource: "Starfield").map { Image(nsImage: $0) }
        let wordmark = Bundle.main.image(forResource: "Header").map { Image(nsImage: $0) }
        // Aura's neural voices (Kokoro, via the local server) or macOS voices, chosen per voice.
        let neural = NeuralSpeechEngine { [weak self] in
            guard let transport = self?.store.transport else { return nil }
            return { text, profile in try await transport.speech(text, voice: profile.voice ?? "", speed: profile.speed) }
        }
        store.speech = SpeechController(engine: RoutingSpeechEngine(system: SystemSpeechEngine(), neural: neural))
        let chat = ChatView(store: store, avatar: avatar, backdrop: starfield,
                            wordmark: wordmark, onRestart: { [weak self] in
            self?.restartServer()
        }, onOpenHOLTerminal: { [weak self] in
            self?.openHOLTerminal()
        }, onOpenWorkstation: { [weak self] in
            self?.openWorkstation()
        }, onOpenVault: { [weak self] in
            self?.openVault()
        }, onOpenAuditLog: { [weak self] in
            self?.openAuditLog()
        }, onOpenObserver: { [weak self] in
            self?.openObserver()
        }, onOpenOnion: { [weak self] in
            self?.openOnion()
        }, speechInput: speechInput, audioRouting: audioRouting)
        .environment(briefQuitGuard)
        .environment(\.openWorkshop, OpenWorkshopAction { [weak self] taskID in self?.openWorkshop(taskID) })
        .environment(\.openConnections, OpenConnectionsAction { [weak self] id in self?.openConnections(id) })
        .environment(\.openPermissions, OpenPermissionsAction { [weak self] in self?.openPermissions() })
        .environment(\.openModels, OpenModelsAction { [weak self] page, model in self?.openModels(page, model: model) })
        panel = AuraPanel(rootView: chat)
        panel.onHide = { [weak self] in self?.panelHidden() }
        hotKey = HotKey(keyCode: UInt32(kVK_Space), modifiers: UInt32(optionKey)) { [weak self] in
            self?.togglePanel()
        }
        AppLog.write(hotKey == nil ? "hotkey ⌥Space: taken by another app" : "hotkey ⌥Space: registered")
        AppLog.write("main menu: \(NSApp.mainMenu?.items.map(\.title) ?? [])")
        menu = makeMenu()
        statusItem = StatusItemController(menu: menu) { [weak self] in self?.togglePanel() }
        workshop.onAlertsChanged = { [weak self] in self?.checkAlerts() }
        workshop.onDeployed = { [weak self] in
            // A deployed declarative HOL session has new approved metadata. Refresh only the
            // existing overview; no polling, container action, or approval state is changed.
            Task { await self?.hol.refresh() }
        }
        // Install ChatView's persistent Developer callbacks before the panel can accept input.
        // The HOL store is lazy because its window is optional, but the ChatView route needs the
        // same session seam from its very first selected Codex/Claude message.
        _ = hol
        store.onBuildStarted = { [weak self] _ in self?.checkAlerts() }
        feed.onMessages = { [weak self] in self?.messagesArrived($0) }
        store.onRemoteAnswer = { [weak self] in self?.answeredInSlack($0) }
        store.onWaitingForUser = { [weak self] in self?.waitingForUser($0) }
        notifier.onOpen = { [weak self] in self?.showPanel() }
        startServer()
        // Opening Aura should visibly open it: show the panel once the menu bar icon is placed.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in
            guard let self else { return }
            AppLog.write("menu bar icon: \(self.statusItem.diagnostics)")
            self.showPanel()
        }
    }

    /// Opening Aura again while it runs (Finder, Spotlight, `open`) brings the panel back.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        AppLog.write("reopened")
        showPanel()
        return false
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        // Use this quit event's reason. Other apps can cancel a prior logout.
        let systemQuit = Self.systemIsQuittingUs()
        return briefQuitGuard.request(systemQuit: systemQuit, discard: {
            let alert = NSAlert()
            alert.messageText = "Discard your project brief and quit Aura?"
            alert.informativeText = "Your edits are only in this window. Quitting will lose them."
            alert.addButton(withTitle: "Keep editing")
            alert.addButton(withTitle: "Discard and quit").hasDestructiveAction = true
            return alert.runModal() == .alertSecondButtonReturn
        }, proceed: {
            self.finishTermination(sender, systemQuit: systemQuit)
        })
    }

    private func finishTermination(_ sender: NSApplication, systemQuit: Bool) -> NSApplication.TerminateReply {
        // uv's prune at quit (disk-cleanup.md T5): asked only when the user ticked it in the disk menu.
        // Never for a logout, restart or shutdown: a window or a two-minute prune would hold them up.
        let askAboutUV = store.asksAboutUVAtQuit && !systemQuit
        guard server != nil || askAboutUV else { return .terminateNow }
        Task {
            let uv = askAboutUV ? UVCache.locate() : nil
            var prune = false
            if let uv {
                prune = askToPruneUV(UVCache.QuitQuestion(cacheBytes: await UVCache.size(uv: uv)))
            }
            // Wait briefly for the server's shutdown handler to stop Aura-owned Docker resources.
            // It does not stop unrelated Docker containers or Docker Desktop itself. The server
            // stops before any prune, so Aura's own `uv run` no longer holds uv's cache.
            if let server { _ = await server.stop() }
            if prune, let uv {
                let working = Self.pruningWindow()
                let result = await UVCache.prune(uv: uv)
                working.close()
                AppLog.write("uv prune at quit: \(result.summary) (exit \(result.status))")
                await notifier.postNow(title: "Aura quit", body: result.summary)
            }
            sender.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    /// Whether macOS is quitting the app for a logout, restart or shutdown: such a quit event carries
    /// a reason; Cmd-Q, the menu and the Dock's Quit don't.
    private static func systemIsQuittingUs() -> Bool {
        guard let event = NSAppleEventManager.shared().currentAppleEvent,
              event.eventClass == kCoreEventClass, event.eventID == kAEQuitApplication,
              let reason = event.attributeDescriptor(forKeyword: kAEQuitReason) else { return false }
        return reason.enumCodeValue != 0
    }

    /// A small window saying the prune is running, so a quit that takes a while isn't mistaken for a hang.
    private static func pruningWindow() -> NSWindow {
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 320, height: 84), styleMask: [.titled],
                              backing: .buffered, defer: false)
        window.title = "Aura"
        let text = NSTextField(labelWithString: "Pruning uv's cache, then quitting (up to two minutes)…")
        let spinner = NSProgressIndicator()
        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.startAnimation(nil)
        let row = NSStackView(views: [spinner, text])
        row.edgeInsets = NSEdgeInsets(top: 20, left: 20, bottom: 20, right: 20)
        window.contentView = row
        window.center()
        window.level = .floating
        window.isReleasedWhenClosed = false
        window.makeKeyAndOrderFront(nil)
        return window
    }

    /// The quit window: uv's cache size, Prune and Quit, or Quit Without Pruning (the default).
    private func askToPruneUV(_ question: UVCache.QuitQuestion) -> Bool {
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = question.title
        alert.informativeText = question.message
        alert.alertStyle = .warning
        let quit = alert.addButton(withTitle: question.quitButton)  // first button: Return answers it
        let prune = alert.addButton(withTitle: question.pruneButton)
        prune.keyEquivalent = ""
        quit.keyEquivalent = "\r"
        let answer = alert.runModal() == .alertSecondButtonReturn
        AppLog.write("uv prune at quit: \(answer ? "pruning" : "skipped")")
        return answer
    }

    func applicationWillTerminate(_ notification: Notification) {
        // Force-quit/crash fallback: stdin closing still signals the server's best-effort cleanup.
        server?.shutDownWithoutWaiting()
    }

    // MARK: - server

    private var projectDir: URL? {
        if let dir = ProcessInfo.processInfo.environment["AURA_PROJECT_DIR"] {
            return URL(fileURLWithPath: dir)
        }
        return (Bundle.main.object(forInfoDictionaryKey: "AuraProjectDir") as? String)
            .map { URL(fileURLWithPath: $0) }
    }

    private func startServer() {
        guard let projectDir else {
            AppLog.write("no AuraProjectDir in Info.plist")
            store.connection = .offline("Aura can't find its files. Please rebuild Aura.")
            return
        }
        do {
            let server = try ServerManager(projectDir: projectDir)
            self.server = server
            server.onStateChange = { [weak self] state in self?.serverChanged(state) }
            launch(server)
        } catch {
            AppLog.write("server manager: \(error)")
            store.connection = .offline(FriendlyMessage.describe(error))
        }
    }

    private func launch(_ server: ServerManager) {
        Task {
            do {
                try await server.start()
            } catch {
                AppLog.write("server start failed: \(error)")
                store.connectionLost(FriendlyMessage.describe(error))
            }
        }
    }

    private func serverChanged(_ state: ServerManager.State) {
        AppLog.write("server: \(state)")
        switch state {
        case .starting:
            store.connection = .starting
            // names.json, read as the server reads it: at every start, the menu's Restart and a crash restart
            if let projectDir { DisplayNames.load(projectDir: projectDir) }
        case let .running(port):
            guard let server else { return }
            let client = AuraClient(port: port, token: server.token)
            store.transport = client
            feed.start(client)  // a new server: follow its live messages from the start
            store.followMirror()  // and its turns, so a Slack command shows here as it runs
            observer.transport = client  // a new server: the Observer follows it from its history
            ledger.transport = client
            ledger.security.hideBeforeNeoActs()  // Security T6: no case is on screen when Neo acts in Aura's own window
            if let old = computerLoop { Task { await old.stop() } }
            let loop = ComputerActionLoop(transport: { client }, performer: ComputerActuator())
            computerLoop = loop
            Task { await loop.start() }  // Phase 5: idle unless the user approved Neo's computer use
            if observerWindow != nil { Task { await observer.start() } }
            alertTimer?.invalidate()  // the Continuous Audit runs in the server; show its alerts here
            alertTimer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
                MainActor.assumeIsolated { self?.checkAlerts() }
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 15) { [weak self] in self?.checkAlerts() }  // after the startup check
            Task {
                // Tell the server which voices this Mac has, then mirror voice + persona settings.
                await store.registerVoices(SystemSpeechEngine.catalog())
                await store.loadSettings()
                await store.restoreConversation()  // the conversation (and any waiting approval) the server kept
                AppLog.write("voices registered: \(store.voices.count); speak=\(store.voice.speak); persona=\(store.persona.name)")
            }
        case .failed:  // technical reason is in app.log; the server restarts itself
            feed.stop()
            if let old = computerLoop { Task { await old.stop() } }
            computerLoop = nil
            observer.transport = nil  // stops following until the next server
            ledger.transport = nil
            store.connectionLost(FriendlyMessage.reconnecting)
        case .stopped:
            feed.stop()
            observer.transport = nil  // stops following until the next server
            ledger.transport = nil
            store.connectionLost(FriendlyMessage.offline)
        }
    }

    // MARK: - live messages

    /// New Slack or Discord messages: a card in the chat for each. (Mac notifications are only for
    /// Aura's answers to the owner's Slack commands: answeredInSlack.)
    private func messagesArrived(_ messages: [IncomingMessage]) {
        AppLog.write("live messages: \(messages.count)")  // never their text
        store.receive(messages)
    }

    /// Aura answered the owner's Slack command (from the mirror feed): a Mac notification, unless
    /// the panel is in front (it's showing the answer already).
    private func answeredInSlack(_ answer: IncomingMessage) {
        guard !(panel.isVisible && panel.isKeyWindow) else { return }
        notifier.post(answer)
    }

    /// A card began or stopped waiting: the menu bar icon shows it, and a notification if the panel isn't in front.
    private func waitingForUser(_ waits: Bool) {
        statusItem.setWaiting(waits)
        if !waits {
            notifier.clearWaiting()
        } else if !(panel.isVisible && panel.isKeyWindow), !store.isRemoteTurn {  // Slack turns have their own
            notifier.postWaiting()
        }
    }

    // MARK: - panel

    private func togglePanel() {
        panel.isVisible ? panel.hide() : showPanel()
    }

    private func showPanel() {
        panel.show(below: statusItem.buttonFrame)
        store.focusRequests += 1
    }

    private func panelHidden() {
        speechInput.cancelDictation()
    }

    // MARK: - Continuous Audit alerts

    private func checkAlerts() {
        guard let transport = store.transport else { return }
        Task {
            guard let info = try? await transport.alerts() else { return }
            showAlerts(SkillAlert.pending(info.alerts))
            showBuilds(info.builds ?? [])
        }
    }

    /// The Developer's builds: while one runs, check every few seconds; when one is ready, say so
    /// (spoken, if spoken replies are on) and offer it in the menu.
    private func showBuilds(_ builds: [BuildAlert]) {
        buildCheck?.invalidate()
        if builds.contains(where: { BuildInfo.runningStages.contains($0.stage) }) {
            buildCheck = Timer.scheduledTimer(withTimeInterval: 5, repeats: false) { [weak self] _ in
                MainActor.assumeIsolated { self?.checkAlerts() }
            }
        }
        let ready = builds.filter { $0.stage == "ready" }
        guard ready.map(\.id) != shownBuilds else { return }
        for build in ready where !shownBuilds.contains(build.id) {
            AppLog.write("build ready for review: \(build.skill) (\(build.id))")
            store.speech?.announce("The \(build.skill) skill is ready for your review in the Workshop.")
        }
        shownBuilds = ready.map(\.id)
        for item in menu.items where item.tag == Self.buildTag { menu.removeItem(item) }
        guard !ready.isEmpty else { return }
        let at = menu.items.firstIndex { $0.tag != Self.alertTag } ?? 0  // below any security alerts
        let separator = NSMenuItem.separator()
        separator.tag = Self.buildTag
        menu.insertItem(separator, at: at)
        for build in ready.reversed() {
            let item = NSMenuItem(title: build.menuTitle, action: #selector(openBuildFromMenu(_:)), keyEquivalent: "")
            item.target = self
            item.tag = Self.buildTag
            item.representedObject = build.id
            item.toolTip = build.message
            menu.insertItem(item, at: at)
        }
    }

    @objc private func openBuildFromMenu(_ sender: NSMenuItem) {
        openWorkshop(sender.representedObject as? String)
    }

    private func showAlerts(_ pending: [SkillAlert]) {
        let names = pending.map(\.skill)
        guard names != shownAlerts else { return }
        if !names.isEmpty { AppLog.write("continuous audit alert: \(names.joined(separator: ", "))") }
        shownAlerts = names
        statusItem.setAlert(pending.first?.message)
        for item in menu.items where item.tag == Self.alertTag { menu.removeItem(item) }
        guard !pending.isEmpty else { return }
        let separator = NSMenuItem.separator()
        separator.tag = Self.alertTag
        menu.insertItem(separator, at: 0)
        for alert in pending.reversed() {
            let item = NSMenuItem(title: alert.menuTitle, action: #selector(openWorkshopFromMenu), keyEquivalent: "")
            item.target = self
            item.tag = Self.alertTag
            item.toolTip = alert.message
            menu.insertItem(item, at: 0)
        }
    }

    private static let alertTag = 900
    private static let buildTag = 901

    // MARK: - menu

    private func makeMenu() -> NSMenu {
        let menu = NSMenu()
        func add(_ title: String, _ action: Selector) {
            let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
            item.target = self
            menu.addItem(item)
        }
        add(hotKey == nil ? "Open Aura" : "Open Aura (⌥Space)", #selector(openPanel))
        add("New Conversation", #selector(newConversation))
        add("Open Workshop…", #selector(openWorkshopFromMenu))
        add("Open HOL Terminal…", #selector(openHOLTerminal))
        add("Open Workstation…", #selector(openWorkstation))
        add("Open Onion of Understanding…", #selector(openOnion))
        add("Open Observer…", #selector(openObserver))
        add("Connections…", #selector(openConnectionsFromMenu))
        add("Permissions…", #selector(openPermissionsFromMenu))
        add("Models…", #selector(openModelsFromMenu))
        menu.addItem(.separator())
        add("Open Vault in Finder", #selector(openVault))
        add("Open Audit Log", #selector(openAuditLog))
        add("Restart Aura Server", #selector(restartServer))
        menu.addItem(.separator())
        let quit = NSMenuItem(title: "Quit Aura", action: #selector(quitFromMenu), keyEquivalent: "q")
        quit.target = self
        menu.addItem(quit)
        return menu
    }

    @objc private func openPanel() { showPanel() }

    @objc func quitFromMenu() {
        if panel.attachedSheet != nil && !panel.isVisible { showPanel() }
        briefQuitGuard.menuQuit { NSApp.terminate(nil) }
    }

    @objc private func openWorkshopFromMenu() { openWorkshop(nil) }

    /// A terminal-shaped session runner. Its only mutable project is Aura_Vault/Aura.
    @objc private func openHOLTerminal() {
        if holWindow == nil {
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1080, height: 700),
                styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                backing: .buffered, defer: false)
            window.title = "Aura HOL Terminal"
            window.isReleasedWhenClosed = false
            window.contentView = NSHostingView(rootView: HOLTerminalView(store: hol, chatStore: store, openWorkshop: { [weak self] in
                self?.openWorkshop(nil)
            }, requestSkill: { [weak self] name, why in  // a blueprint gap (Choice 1): the Workshop, on that skill
                Task { @MainActor in
                    guard let self else { return }
                    await self.workshop.refresh()  // route against the current Inbox and installed skills
                    self.workshop.request(skill: name, why: why)
                    self.openWorkshop(nil)
                }
            }, speechInput: speechInput))
            window.setFrameAutosaveName("AuraHOLTerminal")
            if window.frame.origin == .zero { window.center() }
            holWindow = window
        }
        NSApp.activate()
        holWindow?.makeKeyAndOrderFront(nil)
        Task { await hol.refresh() }
        AppLog.write("HOL terminal opened")
    }

    /// The Workshop: a normal, resizable window (code review needs room), optionally on a task.
    func openWorkshop(_ taskID: String?) {
        if workshopWindow == nil {
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1040, height: 720),
                styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                backing: .buffered, defer: false)
            window.title = "Aura Workshop"
            window.isReleasedWhenClosed = false
            window.contentView = NSHostingView(rootView: WorkshopView(store: workshop, openWorkstation: { [weak self] in
                self?.openWorkstation()
            }))
            window.setFrameAutosaveName("AuraWorkshop")
            if window.frame.origin == .zero { window.center() }
            workshopWindow = window
        }
        if let taskID { workshop.select(taskID) }  // an audit's id, or a build's ("b-…")
        NSApp.activate()
        workshopWindow?.makeKeyAndOrderFront(nil)
        Task { await workshop.refresh() }
        AppLog.write("workshop opened\(taskID.map { " on task \($0)" } ?? "")")
    }

    @objc private func openConnectionsFromMenu() { openConnections(nil) }

    /// Settings → Connections: a normal window, where each account is set up step by step.
    func openConnections(_ id: String?) {
        if connectionsWindow == nil {
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 900, height: 700),
                styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                backing: .buffered, defer: false)
            window.title = "Aura Connections"
            window.isReleasedWhenClosed = false
            window.contentView = NSHostingView(rootView: ConnectionsView(store: connections, custom: customServers))
            window.setFrameAutosaveName("AuraConnections")
            if window.frame.origin == .zero { window.center() }
            connectionsWindow = window
        }
        if let id { connections.selectedID = id }
        // The chat panel stays where it is: it is an ordinary window now, and hiding it looked like Aura had gone (the user, 2026-12-24).
        NSApp.activate()
        connectionsWindow?.makeKeyAndOrderFront(nil)
        Task { await connections.refresh() }
        AppLog.write("connections opened\(id.map { " on \($0)" } ?? "")")
    }

    @objc private func openPermissionsFromMenu() { openPermissions() }

    /// Settings → Permissions: what Aura may use, tool by tool (permissions-design.md). Only the user changes it here.
    func openPermissions() {
        if permissionsWindow == nil {
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 720, height: 760),
                styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                backing: .buffered, defer: false)
            window.title = "Aura Permissions"
            window.isReleasedWhenClosed = false
            window.contentView = NSHostingView(
                rootView: PermissionsView(store: permissions)
                    .environment(\.openWorkshop, OpenWorkshopAction { [weak self] taskID in self?.openWorkshop(taskID) })
                    // The page's own window: each action its buttons use is given here, or the button does nothing.
                    .environment(\.openConnections, OpenConnectionsAction { [weak self] id in self?.openConnections(id) }))
            window.setFrameAutosaveName("AuraPermissions")
            if window.frame.origin == .zero { window.center() }
            permissionsWindow = window
        }
        NSApp.activate()
        permissionsWindow?.makeKeyAndOrderFront(nil)
        Task { await permissions.load() }
        AppLog.write("permissions opened")
    }

    @objc private func newConversation() {
        Task { await store.newConversation() }
    }

    @objc private func openVault() {
        Task {
            let vault = (try? await store.transport?.health())?.vault
                ?? FileManager.default.homeDirectoryForCurrentUser.appending(path: "Documents/Aura_Vault").path
            NSWorkspace.shared.open(URL(fileURLWithPath: vault))
        }
    }

    /// The Workstation is Aura's governed registry UI, not a Finder shortcut or file manager.
    @objc private func openWorkstation() {
        if workstationWindow == nil {
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1080, height: 720),
                styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                backing: .buffered, defer: false)
            window.title = "Aura Workstation"
            window.isReleasedWhenClosed = false
            window.contentView = NSHostingView(rootView: WorkstationView(store: workshop))
            window.setFrameAutosaveName("AuraWorkstation")
            if window.frame.origin == .zero { window.center() }
            workstationWindow = window
        }
        NSApp.activate()
        workstationWindow?.makeKeyAndOrderFront(nil)
        Task { await workshop.refresh() }
        AppLog.write("workstation opened")
    }

    /// The Onion of Understanding: the user's own growth journal.
    @objc private func openOnion() {
        if onionWindow == nil {
            guard let page = Bundle.main.url(forResource: "onion", withExtension: "html") else {
                return AppLog.write("onion: the page is missing from this build")
            }
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 1180, height: 820),
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered, defer: false)
            window.title = "Onion of Understanding"
            window.isReleasedWhenClosed = false
            window.contentView = NSHostingView(rootView: OnionView(page: page).frame(minWidth: 520, minHeight: 480))
            window.setFrameAutosaveName("AuraOnion")
            if window.frame.origin == .zero { window.center() }
            onionWindow = window
        }
        NSApp.activate()
        onionWindow?.makeKeyAndOrderFront(nil)
        AppLog.write("onion opened")
    }

    private func observerClosed() {
        ledger.security.hide()  // Security T6: a case is never left behind a closed window
        observer.stop()
        observerWindow = nil
        if let observerClosing { NotificationCenter.default.removeObserver(observerClosing) }
        observerClosing = nil
    }

    @objc private func openModelsFromMenu() { openModels(nil) }

    /// Every model setting in one window (docs/models-window.md), at `page` or where it was.
    func openModels(_ page: ModelsPage?, model: ModelChoice? = nil) {
        if modelsWindow == nil {
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 900, height: 640),
                styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                backing: .buffered, defer: false)
            window.title = "Aura Models"
            window.isReleasedWhenClosed = false
            window.contentView = NSHostingView(rootView: ModelsView(store: store, navigation: modelsNavigation))
            window.setFrameAutosaveName("AuraModels")
            if window.frame.origin == .zero { window.center() }
            modelsWindow = window
        }
        if let page { modelsNavigation.page = page }
        if let model { modelsNavigation.settingsModel = model }
        NSApp.activate()
        modelsWindow?.makeKeyAndOrderFront(nil)
        // The window is retained between closes, so LocalModelsPage's polling task may not be
        // recreated when the user opens Models again. Refresh the shared server snapshot on every
        // open so an in-flight download remains visible after leaving the window.
        Task {
            await store.loadDownloadProgress()
            await store.loadLocalModels()
            await store.loadModelCatalog()
        }
        AppLog.write("models opened")
    }

    /// The Observer: Aura's own activity, live, beside the chat. Read-only.
    @objc private func openObserver() {
        if observerWindow == nil {
            let window = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 760, height: 560),
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered, defer: false)
            window.title = "Aura Observer"
            window.isReleasedWhenClosed = false
            window.contentView = NSHostingView(rootView: ObserverView(store: observer, changes: ledger))
            window.setFrameAutosaveName("AuraObserver")
            if window.frame.origin == .zero { window.center() }
            observerWindow = window
            // Closing stops following the feed; reopening loads the history again.
            observerClosing = NotificationCenter.default.addObserver(
                forName: NSWindow.willCloseNotification, object: window, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.observerClosed() }
            }
            Task { await observer.start() }
        }
        NSApp.activate()
        observerWindow?.makeKeyAndOrderFront(nil)
        AppLog.write("observer opened")
    }

    @objc private func openAuditLog() {
        let log = FileManager.default.homeDirectoryForCurrentUser.appending(path: "Library/Logs/Aura/actions.jsonl")
        NSWorkspace.shared.open(log)
    }

    @objc private func restartServer() {
        guard let server else { return startServer() }
        Task {
            await server.stop()
            launch(server)
        }
    }
}
