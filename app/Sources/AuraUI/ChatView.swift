import AuraKit
import Foundation
import SwiftUI

private enum ChatLayout {
    /// Keep the final transcript row clear of the bottom controls by the same outer inset used
    /// by the composer. The controls occupy their own layout lane; this is the breathing room
    /// between the transcript and that hard boundary.
    static let transcriptBottomPadding: CGFloat = 12
}

/// The panel's content. It draws no background of its own: the panel provides native glass
/// (NSGlassEffectView), so the system material shows through.
public struct ChatView: View {
    let store: ChatStore
    let avatar: Image?
    let backdrop: Image?
    let wordmark: Image?  // Aura's name written in stars, at the top of the header
    let onRestart: () -> Void
    let onOpenHOLTerminal: () -> Void
    let onOpenWorkstation: () -> Void
    let onOpenVault: () -> Void
    let onOpenAuditLog: () -> Void
    let onOpenObserver: () -> Void
    let onOpenOnion: () -> Void
    let speechInput: WhisperInputController?
    let audioRouting: AuraAudioRouting?
    @Environment(\.colorScheme) private var systemColorScheme
    @AppStorage(Theme.key) private var themeRaw = Theme.installDefault.rawValue
    @AppStorage(SoftUI.variantKey) private var softUIVariantRaw = SoftUIVariant.installDefault.rawValue
    @AppStorage(ChatAppearance.sizeKey) private var fontSize = ChatAppearance.defaultSize
    @AppStorage(ChatAppearance.styleKey) private var fontStyle = ChatAppearance.defaultFontStyle.rawValue
    @AppStorage(ChatAppearance.userBubbleKey) private var userBubble = ChatAppearance.defaultUserBubble
    @AppStorage(ChatAppearance.auraBubbleKey) private var auraBubble = ChatAppearance.defaultAura
    @AppStorage(ChatAppearance.userTextKey) private var userText = ChatAppearance.defaultUserText
    @AppStorage(ChatAppearance.auraTextKey) private var auraText = ChatAppearance.defaultAuraText
    @AppStorage(ChatAppearance.bubbleTransparencyKey) private var bubbleTransparency = ChatAppearance.defaultBubbleTransparency
    @AppStorage(ChatAppearance.textTransparencyKey) private var textTransparency = ChatAppearance.defaultTextTransparency
    @AppStorage(ChatAppearance.userBubbleBorderKey) private var userBubbleBorder = ChatAppearance.defaultUserBubbleBorder
    @AppStorage(ChatAppearance.auraBubbleBorderKey) private var auraBubbleBorder = ChatAppearance.defaultAuraBubbleBorder
    @AppStorage(ChatAppearance.userBubbleBorderTransparencyKey) private var userBubbleBorderTransparency = ChatAppearance.defaultUserBubbleBorderTransparency
    @AppStorage(ChatAppearance.auraBubbleBorderTransparencyKey) private var auraBubbleBorderTransparency = ChatAppearance.defaultAuraBubbleBorderTransparency
    @State private var panelSize = CGSize(width: CGFloat.infinity, height: .infinity)
    @State private var forwardNote = ""  // here, so it outlives its card, which steps aside for a plan
    @State private var dropTargeted = false  // a file is being dragged over ChatView (T4)
    @State private var showSetupHelp = false
    @State private var showJourney = true  // stage J: the project panel beside the chat, until it is hidden
    @State private var showProjectBrief = false
    @Environment(BriefQuitGuard.self) private var briefQuitGuard: BriefQuitGuard?
    private var selectedTheme: Theme { Theme(rawValue: themeRaw) ?? .glass }
    private var selectedSoftUIVariant: SoftUIVariant { SoftUIVariant(rawValue: softUIVariantRaw) ?? .light }

    /// Aura owns the ordinary ChatView identity. During a live Neo session Trinity is the
    /// ChatView lead, so derive her bundled portrait from the same observed session state that
    /// changes the persona. This prevents a static Aura image from becoming stuck after launch or
    /// stop, while keeping custom Aura artwork untouched outside Neo.
    private var displayedAvatar: Image? {
        guard store.holSessionActive, let image = AgentPortrait.image(for: .trinity) else { return avatar }
        return Image(nsImage: image)
    }

    private var chatBubbles: BubbleColors {
        var colors = ChatAppearance.bubbles(user: userBubble, aura: auraBubble, userText: userText, auraText: auraText,
                                            bubbleTransparency: bubbleTransparency, textTransparency: textTransparency,
                                            userBorder: userBubbleBorder, auraBorder: auraBubbleBorder,
                                            userBubbleBorderTransparency: userBubbleBorderTransparency,
                                            auraBubbleBorderTransparency: auraBubbleBorderTransparency)
        // Dark Soft UI is an inverted surface, so existing black text preferences must not
        // undermine its readable light-on-dark contract. Light and Medium keep user choices.
        if selectedTheme == .starfield && selectedSoftUIVariant == .dark {
            let text = SoftUI.palette(for: selectedSoftUIVariant).text
            colors.userTextOverride = text
            colors.auraTextOverride = text
        }
        return colors.applying(theme: selectedTheme, hasCustomUserBorder: !userBubbleBorder.isEmpty,
                               hasCustomAuraBorder: !auraBubbleBorder.isEmpty)
    }

    public init(store: ChatStore, avatar: Image?, backdrop: Image? = nil,
                wordmark: Image? = nil, onRestart: @escaping () -> Void,
                onOpenHOLTerminal: @escaping () -> Void = {}, onOpenWorkstation: @escaping () -> Void = {},
                onOpenVault: @escaping () -> Void = {}, onOpenAuditLog: @escaping () -> Void = {},
                onOpenObserver: @escaping () -> Void = {}, onOpenOnion: @escaping () -> Void = {},
                speechInput: WhisperInputController? = nil,
                audioRouting: AuraAudioRouting? = nil) {
        self.store = store
        self.avatar = avatar
        self.backdrop = backdrop
        self.wordmark = wordmark
        self.onRestart = onRestart
        self.onOpenHOLTerminal = onOpenHOLTerminal
        self.onOpenWorkstation = onOpenWorkstation
        self.onOpenVault = onOpenVault
        self.onOpenAuditLog = onOpenAuditLog
        self.onOpenObserver = onOpenObserver
        self.onOpenOnion = onOpenOnion
        self.speechInput = speechInput
        self.audioRouting = audioRouting
    }

    /// What makes the project panel read the server again (stage J).
    private var journeyKey: String {
        "\(store.savedChats?.current ?? "")|\(store.connection == .connected)|\(store.items.isEmpty)|"
            + "\(store.holPlan?.state ?? "")|\(store.holSessionActive)"
    }

    public var body: some View {
        VStack(spacing: 0) {
            HeaderView(store: store, avatar: displayedAvatar, wordmark: wordmark, onRestart: onRestart, onOpenHOLTerminal: onOpenHOLTerminal,
                       onOpenWorkstation: onOpenWorkstation, onOpenVault: onOpenVault, onOpenAuditLog: onOpenAuditLog,
                       onOpenObserver: onOpenObserver, onOpenOnion: onOpenOnion, audioRouting: audioRouting,
                       onSetupHelp: { showSetupHelp = true })
                .popover(isPresented: $showSetupHelp, arrowEdge: .bottom) {
                    SetupHelp(status: SetupStatus.current(store), canStart: store.phase == .idle) {
                        showSetupHelp = false
                        briefQuitGuard?.beginBrief()
                        showProjectBrief = true
                    }
                }
                .sheet(isPresented: $showProjectBrief, onDismiss: { briefQuitGuard?.didDismiss() }) {
                    if let template = BriefField.bundled {
                        ProjectBriefEditor(template: template, quitGuard: briefQuitGuard)
                    }
                }
            if case let .offline(message) = store.connection {
                OfflineBanner(message: message, onRestart: onRestart)
            }
            Group {
                VStack(spacing: 0) {
                    HStack(alignment: .top, spacing: 0) {
                        Group {
                            if store.items.isEmpty, store.phase == .idle {
                                WelcomeView(avatar: displayedAvatar, name: store.persona.name,
                                            starting: store.connection == .starting,
                                            neoProtocol: store.holSessionActive,
                                            onSetupHelp: { showSetupHelp = true })
                                    .transition(.opacity)
                            } else {
                                TranscriptView(store: store, avatar: displayedAvatar)
                                    .transition(.opacity)
                            }
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        // Stage J: the project this chat is about, beside the conversation. It only shows.
                        if let journey = store.journey {
                            if showJourney {
                                JourneyPanel(journey: journey) { showJourney = false }.transition(.opacity)
                            } else {
                                JourneyTab(journey: journey) { showJourney = true }
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    // Read when the chat appears or changes, when the server comes back, and when a Create
                    // plan moves on (a cycle ships in the HOL Terminal, with no turn here to end).
                    .task(id: journeyKey) { await store.loadJourney() }
                    // Keep the reviewer card and composer in the panel's layout lane. A
                    // safe-area inset can leave a translucent card over a scroll view; a real
                    // sibling below the flexible transcript makes its top edge the hard limit.
                    // A plan with packages to read takes its room first: otherwise the two share the window
                    // in halves, and its packages and warnings had two lines or none (2026-12-18).
                    bottomControls.layoutPriority(store.holPlan?.addsPackages == true && !store.decidingHOLPlan ? 1 : 0)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .animation(.smooth(duration: 0.3), value: store.items.isEmpty)
            if let plan = store.activePlan {
                PlanProgressLine(plan: plan, store: store).transition(.opacity)
                ForEach(plan.openGaps) { gap in
                    PlanGapLine(gap: gap, store: store).transition(.opacity)
                }
            } else if let stopped = store.escalatedPlan {
                PlanEscalatedLine(plan: stopped, store: store).transition(.opacity)
            }
            ForEach(store.siteRequests) { request in
                SiteRequestCard(store: store, request: request).transition(.opacity)
            }
            ForEach(store.searchRequests) { request in
                SearchRequestCard(store: store, request: request).transition(.opacity)
            }
            ForEach(store.pullRequests) { request in
                PullRequestCard(store: store, request: request).transition(.opacity)
            }
            if let pending = store.pendingBlueprint {
                BlueprintCard(store: store, pending: pending).transition(.opacity)
            }
            if let drop = store.pendingDrop {
                DropCard(store: store, drop: drop).transition(.opacity)
            } else if let notice = store.dropNotice {
                DropNoticeLine(store: store, notice: notice).transition(.opacity)
            }
        }
        // T4: files dropped anywhere on ChatView. Vault files attach at once; others ask first.
        .dropDestination(for: URL.self) { urls, _ in
            store.filesDropped(urls)
            return !urls.isEmpty
        } isTargeted: { dropTargeted = $0 }
        .overlay {
            if dropTargeted {
                RoundedRectangle(cornerRadius: 14)
                    .stroke(Color.accentColor, style: StrokeStyle(lineWidth: 2, dash: [6]))
                    .background(Color.accentColor.opacity(0.08), in: .rect(cornerRadius: 14))
                    .overlay(Label("Drop files for Aura", systemImage: "tray.and.arrow.down")
                        .font(.headline).foregroundStyle(Color.accentColor))
                    .padding(6)
                    .allowsHitTesting(false)
            }
        }
        // Constrain the complete panel content, including the bottom inset, to the window's
        // existing bounds. The panel is resizable, but a state change must never make its
        // intrinsic content height replace the user's carefully chosen window geometry.
        .frame(minWidth: 360, maxWidth: .infinity, minHeight: 440, maxHeight: .infinity,
               alignment: .top)
        .onGeometryChange(for: CGSize.self) { $0.size } action: { panelSize = $0 }
        // Theme selection owns the ChatView surface in every state, including the empty/welcome
        // state. Clean Glass stays native, Aura Starfield uses the bundled image, and My Background
        // is the only theme that reads the user's imported background path.
        .background { AuraThemeBackdrop(starfield: backdrop) }
        .environment(\.chatText, ChatAppearance.textStyle(size: fontSize, style: fontStyle))
        .environment(\.bubbles, chatBubbles)
        .environment(\.openHOLTerminal, OpenHOLTerminalAction(onOpenHOLTerminal))
        // Starfield needs light system text and controls over the dark image. Other themes keep
        // the user's current system appearance and their existing text/bubble settings.
        .environment(\.colorScheme, selectedTheme == .starfield ? selectedSoftUIVariant.colorScheme : systemColorScheme)
    }

    @ViewBuilder
    private var bottomControls: some View {
        VStack(spacing: 0) {
            // While a plan is approved the card is put away, unless the server has something to say about it.
            if let plan = store.holPlan, plan.state != "approved" || !plan.problem.isEmpty {
                NeoPlanCard(store: store, plan: plan, panel: panelSize)
                    .padding(.top, ChatLayout.transcriptBottomPadding)
                    .transition(.opacity)
            }
            if let test = store.holPlan?.acceptance {
                AcceptanceCard(store: store, test: test)
                    .padding(.top, ChatLayout.transcriptBottomPadding)
                    .transition(.opacity)
            }
            // In a short window it steps aside until the plan is answered, or the buttons would be pushed out.
            if store.canForwardHOLFeedback || store.forwardingHOLFeedback,
               store.holPlan.map({ NeoPlanCard.isShort($0, panelSize) }) != true {
                ReviewerFeedbackCard(store: store, annotation: $forwardNote)
                    .padding(.top, ChatLayout.transcriptBottomPadding)
                    .transition(.opacity)
            }
            InputBar(store: store, speechInput: speechInput)
        }
    }
}

/// "Aura Starfield": a faint, blurred starfield from the portrait, under the system glass.
// MARK: - header

struct AvatarView: View {
    let image: Image?
    let size: CGFloat
    var pulsing = false
    @State private var bright = false

    var body: some View {
        Group {
            if let image {
                image.resizable().scaledToFill()
            } else {
                Image(systemName: "sparkle").resizable().scaledToFit().padding(size * 0.22)
            }
        }
        .frame(width: size * 1.12, height: size * 1.12)
        .clipShape(Circle())
        .shadow(color: .cyan.opacity(pulsing ? (bright ? 0.9 : 0.15) : 0), radius: pulsing ? size / 3 : 0)
        .scaleEffect(pulsing && bright ? 1.06 : 1)
        .onChange(of: pulsing, initial: true) { _, isPulsing in
            if isPulsing {
                withAnimation(.easeInOut(duration: 0.9).repeatForever(autoreverses: true)) { bright = true }
            } else {
                withAnimation(.default) { bright = false }
            }
        }
        .accessibilityLabel("Aura")
    }
}

struct HeaderView: View {
    let onSetupHelp: () -> Void
    let store: ChatStore
    let avatar: Image?
    var wordmark: Image? = nil
    let onRestart: () -> Void
    let onOpenHOLTerminal: () -> Void
    let onOpenWorkstation: () -> Void
    let onOpenVault: () -> Void
    let onOpenAuditLog: () -> Void
    let onOpenObserver: () -> Void
    let onOpenOnion: () -> Void
    let audioRouting: AuraAudioRouting?
    @State private var showSettings = false
    @State private var showMoments = false
    @State private var confirmRestart = false
    @StateObject private var usage = AuraRuntimeUsage()
    @State private var width: CGFloat = 388  // the header's inner width, measured
    @Environment(\.rendersOffscreen) private var offscreen
    @Environment(\.openWorkshop) private var openWorkshop
    @Environment(\.openConnections) private var openConnections
    @Environment(\.openPermissions) private var openPermissions
    @Environment(\.openModels) private var openModels

    private var speaking: Bool { store.speech?.isSpeaking == true }

    init(store: ChatStore, avatar: Image?, wordmark: Image? = nil, onRestart: @escaping () -> Void = {},
         onOpenHOLTerminal: @escaping () -> Void = {}, onOpenWorkstation: @escaping () -> Void = {},
         onOpenVault: @escaping () -> Void = {}, onOpenAuditLog: @escaping () -> Void = {},
         onOpenObserver: @escaping () -> Void = {}, onOpenOnion: @escaping () -> Void = {},
         audioRouting: AuraAudioRouting? = nil, onSetupHelp: @escaping () -> Void = {}) {
        self.onSetupHelp = onSetupHelp
        self.store = store
        self.avatar = avatar
        self.wordmark = wordmark
        self.onRestart = onRestart
        self.onOpenHOLTerminal = onOpenHOLTerminal
        self.onOpenWorkstation = onOpenWorkstation
        self.onOpenVault = onOpenVault
        self.onOpenAuditLog = onOpenAuditLog
        self.onOpenObserver = onOpenObserver
        self.onOpenOnion = onOpenOnion
        self.audioRouting = audioRouting
    }

    var body: some View {
        // Aura's name in stars sits at the exact center of the header, horizontally and
        // vertically. The status column (resource use, the status lights, and the current stage
        // with its progress) has the left half of what remains, its rows against the left edge;
        // the panel's controls have the right half.
        let side = max(110, (width - HeaderWordmark.width) / 2 - 10)
        ZStack {
            HStack(alignment: .center, spacing: 0) {
                statusColumn(side).frame(width: side, alignment: .leading)
                Spacer(minLength: 0)
                controls.frame(width: side, alignment: .trailing)
            }
            HeaderWordmark(image: wordmark, name: store.persona.name, avatar: avatar,
                           pulsing: store.phase == .waking || store.connection == .starting || speaking)
        }
        .frame(maxWidth: .infinity)
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { width = $0 }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .background { HeaderSurface() }
        // The panel moves by its header (its empty parts; the buttons stay buttons). Elsewhere,
        // drags select text.
        .background { if !offscreen { WindowDragArea() } }
        .help("Drag to move")
    }

    static let rowGap: CGFloat = 7

    private func statusColumn(_ side: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            AuraUsageView(usage: usage, performance: store.localPerformance).task { usage.start() }
            StatusChips(store: store).padding(.top, Self.rowGap)
            TurnProgress(stage: TurnStage(store: store, speaking: speaking), width: min(TurnProgress.width, side))
        }
    }

    @ViewBuilder private var controls: some View {
        // Six 24-point targets and five 10-point gaps. Keep the wordmark clear at panel width.
        if (width - HeaderWordmark.width) / 2 - 10 >= 194 {
            HStack(spacing: 10) { resourceControls; navigationControls }
        } else {
            VStack(alignment: .trailing, spacing: 10) {
                HStack(spacing: 10) { navigationControls }
                HStack(spacing: 10) { resourceControls }
            }
        }
    }

    @ViewBuilder private var resourceControls: some View {
        Button {
            Task { await store.unloadModels() }
        } label: {
            HeaderIcon(symbol: "memorychip")
                .symbolEffect(.pulse, isActive: store.isUnloading)
        }
        .buttonStyle(.plain)
        .help("Unload the models in memory to free it. Nothing else changes; the next message loads its model again.")
        .disabled(store.transport == nil || !store.canSend || store.isUnloading)
        .accessibilityLabel("Unload models from memory")
        DiskCacheMenu(store: store)
        Button {
            if speaking { store.speech?.stop() }
            Task { await store.updateVoice(VoicePatch(speak: !store.voice.speak)) }
        } label: {
            HeaderIcon(symbol: store.voice.speak ? "speaker.wave.2.fill" : "speaker.slash")
                .symbolEffect(.variableColor.iterative, isActive: speaking)
        }
        .buttonStyle(.plain)
        .help(store.voice.speak ? "Spoken replies are on" : "Spoken replies are off")
        .disabled(store.transport == nil)
    }

    @ViewBuilder private var navigationControls: some View {
        ChatsMenu(store: store)
        GitHubMenu(vaultPath: store.health?.vault)
        // Items here have no "…" at the end, including ones added later (the user, 2026-12-21).
        Menu {
            Button("Setup help", action: onSetupHelp)
            Button("Settings") { showSettings = true }
            Button("Models") { openModels(nil) }
            Divider()
            Button("Connections") { openConnections(nil) }
            Button("Permissions") { openPermissions() }
            Button("Workshop") { openWorkshop(nil) }
            Button("HOL Terminal", action: onOpenHOLTerminal)
            Button("Workstation", action: onOpenWorkstation)
            Button("Onion of Understanding", action: onOpenOnion)
            Button("Moments") { showMoments = true }
            Divider()
            Menu("Read Aloud") {
                ReadAloudChoices { store.readAloud($0) }
                if store.speech?.reading != nil { Button("Stop Reading") { store.stopReading() } }
            }
            .disabled(!store.hasReadable)
            Divider()
            Button("Vault in Finder", action: onOpenVault)
            Button("Observer", action: onOpenObserver)
            Button("Audit Log", action: onOpenAuditLog)
            Divider()
            Button("Restart Aura Server") { confirmRestart = true }
        } label: {
            HeaderIcon(symbol: "ellipsis.circle")
        }
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("Open settings and Aura panels")
        .sheet(isPresented: $showMoments) { MomentsView(store: store) }
        .popover(isPresented: $showSettings, arrowEdge: .bottom) {
            SettingsView(store: store, audioRouting: audioRouting)
        }
        .confirmationDialog("Restart Aura Server?", isPresented: $confirmRestart, titleVisibility: .visible) {
            Button("Restart Server", role: .destructive, action: onRestart)
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("This temporarily disconnects Aura and interrupts active sessions.")
        }
    }
}

/// One of the header's controls: every icon the same size, weight and color.
struct HeaderIcon: View {
    let symbol: String

    var body: some View {
        Image(systemName: symbol)
            .font(.system(size: 15, weight: .regular))
            .foregroundStyle(.primary.opacity(0.72))
            .frame(width: 24, height: 24)
            .contentShape(.rect)
    }
}

/// The models' disk caches (2026-12-04): hovering shows how much space they take; the menu clears the
/// ones the user picks. Models are never removed, and nothing is compressed (the runtimes read these
/// files as they are; oMLX's limit keeps its cache small). Since 2026-12-15 (disk-cleanup.md) it also
/// lists old test runs and scratch, old Claude Code temp and Instruments' cache, and every clear asks
/// first, with Cancel the default.
struct DiskCacheMenu: View {
    let store: ChatStore

    var body: some View {
        let caches = store.diskCaches
        Menu {
            Text("Disk caches: \(DiskCaches.size(caches.total)) can be cleared")
            ForEach(caches.caches) { cache in
                Button(cache.menuLabel) {
                    store.askToClear([cache.id])
                }
                .disabled(!cache.canClear)
                .help(cache.detail)
            }
            if caches.caches.count > 1 {
                Divider()
                Button("Clear All (\(DiskCaches.size(caches.total)))") {
                    store.askToClear(caches.caches.map(\.id))
                }
                .disabled(!caches.caches.contains(where: \.canClear))
            }
            Divider()
            // uv's prune waits while Aura's own `uv run` holds the cache, so it runs only at quit,
            // after the user confirms there (disk-cleanup.md T5).
            Toggle("Prune uv's cache when Aura quits", isOn: Binding(
                get: { store.pruneUVOnQuit }, set: { store.pruneUVOnQuit = $0 }))
                .help("When you quit, Aura shows uv's cache size and asks before pruning. Off at every launch.")
            Divider()
            Text("Your models are never removed.")
            if caches.caches.contains(where: { $0.id == "docker" }) {
                Text("Docker's build cache is shared by every project; its images stay.")
            }
            if let limit = caches.caches.first(where: { $0.id == "omlx" })?.limit {
                Text("oMLX keeps its cache under \(limit).")
            }
            Text("Compression isn't offered: the models read these files as they are.")
        } label: {
            HeaderIcon(symbol: "internaldrive")
                .symbolEffect(.pulse, isActive: store.isClearingCaches)
        }
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("Disk caches: \(DiskCaches.size(caches.total)) can be cleared")
        .onHover { inside in if inside { Task { await store.refreshDiskCaches() } } }
        .task { await store.refreshDiskCaches() }
        .disabled(store.transport == nil || store.isClearingCaches)
        .accessibilityLabel("Disk caches, \(DiskCaches.size(caches.total)) can be cleared")
        .alert(store.pendingClear?.title ?? "", isPresented: Binding(
            get: { store.pendingClear != nil },
            // Each button settles the question itself (Escape runs Cancel's action): clearing it here
            // could run before Clear's Task and silently cancel the user's Clear.
            set: { _ in })) {
            Button("Cancel", role: .cancel) { store.cancelClear() }
                .keyboardShortcut(.defaultAction)
            Button("Clear", role: .destructive) {
                guard let asked = store.takeConfirmedClear() else { return }
                Task { await store.clearDiskCaches(asked.ids, listing: asked.listing) }
            }
        } message: {
            Text(store.pendingClear?.message ?? "")
        }
    }
}

/// The new-chat menu, as in Claude: New Chat, then the recent chats saved in the vault's Chats
/// folder (title and when it was last used; the open one is ticked). Choosing one opens it, and
/// the next message carries on from it.
struct ChatsMenu: View {
    let store: ChatStore
    static let recents = 15
    @State private var isPresented = false

    var body: some View {
        Button {
            isPresented.toggle()
        } label: {
            HeaderIcon(symbol: "square.and.pencil")
        }
        .buttonStyle(.plain)
        .fixedSize()
        .help("New chat, or manage recent chats")
        .popover(isPresented: $isPresented, arrowEdge: .top) {
            chatsPopover
                .frame(width: 360)
                .padding(8)
        }
        .task { await store.loadChats() }
    }

    @ViewBuilder
    private var chatsPopover: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button {
                Task { await store.newConversation() }
            } label: {
                Label("New Chat", systemImage: "square.and.pencil")
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .buttonStyle(.borderless)
            .disabled(store.isBusy || store.transport == nil)

            if let saved = store.savedChats {
                let recents = saved.chats.filter { !$0.archived }.prefix(Self.recents)
                let archived = saved.chats.filter(\.archived)
                if !recents.isEmpty {
                    chatSection("Recents", chats: Array(recents), current: saved.current, archived: false)
                }
                if !archived.isEmpty {
                    chatSection("Archived", chats: archived, current: saved.current, archived: true)
                }
            }

            Divider()
            Button("Show All Chats in Finder") {
                guard let vault = store.health?.vault else { return }
                let folder = URL(fileURLWithPath: vault).appending(path: "Chats", directoryHint: .isDirectory)
                NSWorkspace.shared.open(FileManager.default.fileExists(atPath: folder.path) ? folder : URL(fileURLWithPath: vault))
            }
            .buttonStyle(.borderless)
            .disabled(store.health?.vault == nil)
        }
        .foregroundStyle(.primary)
    }

    @ViewBuilder
    private func chatSection(_ title: String, chats: [SavedChat], current: String, archived: Bool) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.caption)
                .foregroundStyle(.primary.opacity(0.8))
                .padding(.top, 4)
            ForEach(chats) { chat in
                chatActions(chat, current: current, archived: archived)
            }
        }
    }

    @ViewBuilder
    private func chatActions(_ chat: SavedChat, current: String, archived: Bool) -> some View {
        ChatMenuRow(chat: chat, current: current, archived: archived, isBusy: store.isBusy,
                    onOpen: { Task { await store.openChat(chat.id) } },
                    onArchive: { Task { await store.archiveChat(chat.id, archived: !archived) } },
                    onDelete: { Task { await store.deleteChat(chat.id) } },
                    onRead: { range in
                        if chat.id == current { store.readAloud(range) }  // the open chat: what's on screen, saved or not
                        else { Task { await store.readSavedChat(chat.id, range) } }
                    })
    }
}

private struct ChatMenuRow: View {
    let chat: SavedChat
    let current: String
    let archived: Bool
    let isBusy: Bool
    let onOpen: () -> Void
    let onArchive: () -> Void
    let onDelete: () -> Void
    let onRead: (ReadAloud.Range) -> Void
    @State private var isHovering = false

    var body: some View {
        HStack(spacing: 6) {
            Button(action: onOpen) {
                HStack(spacing: 8) {
                    Image(systemName: chat.id == current ? "checkmark.circle.fill" : (archived ? "archivebox" : "bubble.left"))
                    VStack(alignment: .leading, spacing: 1) {
                        Text(chat.title).lineLimit(1).foregroundStyle(.primary)
                        Text(chat.when).font(.caption2).foregroundStyle(.secondary)
                    }
                }
            }
            .buttonStyle(.borderless)
            .disabled(isBusy || chat.id == current)
            .accessibilityHint(chat.id == current ? "Already selected" : "Click to continue this conversation")

            Spacer(minLength: 4)

            HStack(spacing: 2) {
                Menu {
                    ReadAloudChoices(read: onRead)
                } label: {
                    Image(systemName: "speaker.wave.2")
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .fixedSize()
                .help("Read aloud, without opening it")

                Button(action: onArchive) {
                    Image(systemName: archived ? "tray.and.arrow.up" : "archivebox")
                }
                .help(archived ? "Restore to Recents" : "Archive")

                Button(role: .destructive, action: onDelete) {
                    Image(systemName: "trash")
                }
                .help("Delete")
            }
            .buttonStyle(.borderless)
            .controlSize(.small)
            .opacity(isHovering ? 1 : 0)
            .allowsHitTesting(isHovering && !isBusy)
            .accessibilityHidden(!isHovering)
            .frame(width: 78, alignment: .trailing)
        }
        .padding(.vertical, 3)
        .onHover { isHovering = $0 }
        .contentShape(Rectangle())
    }
}

/// The header's surface: a faint layer of material over the panel's glass, closed by a hairline
/// (a light edge over a dark one, like a bevel) and a soft shadow, so the header reads as sitting
/// just above the conversation.
struct HeaderSurface: View {
    @AppStorage(Theme.key) private var selectedTheme = Theme.installDefault.rawValue
    @AppStorage(SoftUI.variantKey) private var softUIVariantRaw = SoftUIVariant.installDefault.rawValue

    var body: some View {
        if Theme(rawValue: selectedTheme) == .starfield {
            let palette = SoftUI.palette(for: SoftUIVariant(rawValue: softUIVariantRaw) ?? .light)
            SoftUIBackdrop()
                .overlay(alignment: .bottom) { SoftUIBoundary(palette: palette) }
                .allowsHitTesting(false)
        } else {
        Rectangle()
            .fill(.ultraThinMaterial)
            .opacity(0.15)
            .overlay(alignment: .bottom) {
                VStack(spacing: 0) {
                    Rectangle().fill(.white.opacity(0.16)).frame(height: 0.5)
                    Rectangle().fill(.black.opacity(0.14)).frame(height: 0.5)
                }
            }
            .shadow(color: .black.opacity(0.10), radius: 8, y: 3)
            .allowsHitTesting(false)
            .ignoresSafeArea()
        }
    }
}

/// Aura's name written in stars, centered at the top of the header. Drawn in screen blend mode with
/// its edges feathered away, so only the stars' light shows on the panel's background, never the
/// dark oval behind them. It glows softly while the model wakes or Aura speaks. Without the image
/// (tests, an unbundled build), the portrait and name stand in.
struct HeaderWordmark: View {
    let image: Image?
    let name: String
    let avatar: Image?
    var pulsing = false
    @State private var glow = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorScheme) private var scheme

    static let height: CGFloat = 56
    static let width: CGFloat = 112  // the image is about 2:1

    var body: some View {
        if let image {
            image.resizable().scaledToFit()
                .frame(height: Self.height)
                .mask(EllipticalGradient(colors: [.black, .black.opacity(0.9), .clear], center: .center,
                                         startRadiusFraction: 0.18, endRadiusFraction: 0.5))
                // Screen keeps the dark oval from muddying Clean Glass while preserving the
                // star-written lettering. A small light-theme contrast lift keeps “Aura” legible
                // against the translucent material.
                .blendMode(.screen)
                .contrast(scheme == .dark ? 1 : 1.22)
                .shadow(color: scheme == .dark ? .clear : .black.opacity(0.28), radius: 1.2, y: 1)
                .brightness(glow ? 0.12 : 0)
                .accessibilityLabel(name)
                .accessibilityAddTraits(.isHeader)
                .onChange(of: pulsing, initial: true) { _, isPulsing in
                    if isPulsing && !reduceMotion {
                        withAnimation(.easeInOut(duration: 0.9).repeatForever(autoreverses: true)) { glow = true }
                    } else {
                        withAnimation(.smooth(duration: 0.4)) { glow = false }
                    }
                }
        } else {
            AuraTitle(name: name, avatar: avatar, pulsing: pulsing)
        }
    }
}

/// Aura's portrait and name, centered at the top of the panel: one clean line, like a Mac app's
/// title, in the system face with a little extra letter spacing.
struct AuraTitle: View {
    let name: String
    let avatar: Image?
    var pulsing = false

    var body: some View {
        HStack(spacing: 7) {
            AvatarView(image: avatar, size: 24, pulsing: pulsing)
            Text(name)
                .font(.system(size: 15, weight: .semibold))
                .tracking(0.6)
                .foregroundStyle(.primary)
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }
}

/// Where the current turn is, for the progress bar under the status: each stage it moves
/// through has its place on the bar. nil when nothing is happening.
struct TurnStage: Equatable {
    let label: String
    /// A real percentage when a plan reports completed steps. Ordinary turns are intentionally
    /// indeterminate: their phase is observable, but Aura cannot know the final work remaining.
    let progress: Double?
    let planSteps: [ActivePlan.Step]?
    var tint: Color = .accentColor

    init(label: String, progress: Double? = nil, planSteps: [ActivePlan.Step]? = nil,
         tint: Color = .accentColor) {
        self.label = label
        self.progress = progress
        self.planSteps = planSteps
        self.tint = tint
    }

    @MainActor init?(store: ChatStore, speaking: Bool) {
        switch store.connection {
        case .starting: self.init(label: "Starting Aura", progress: 0.3); return
        case .offline: return nil
        case .connected: break
        }
        if let plan = store.activePlan, plan.total > 0 {
            let completed = min(max(plan.done, 0), plan.total)
            let label: String
            if let current = plan.current, let index = plan.steps.firstIndex(where: { $0.id == current.id }) {
                label = "Plan · Step \(index + 1)/\(plan.steps.count) · \(current.does)"
            } else {
                label = "Plan complete"
            }
            self.init(label: label, progress: Double(completed) / Double(plan.total), planSteps: plan.steps)
            return
        }
        if store.isAnsweringElsewhere {
            self.init(label: "Answering from Slack"); return
        }
        switch store.phase {
        case .idle:
            if speaking { self.init(label: "Speaking the reply", progress: 1) } else { return nil }
        case .waking: self.init(label: "Loading the model", tint: .orange)
        case .thinking: self.init(label: "Thinking")
        case let .prefill(elapsed): self.init(label: "Preparing model context (\(elapsed)s)")
        case .streaming:
            // A tool line is the newest thing: Aura is working; otherwise it is writing.
            if store.items.last?.role == .status {
                self.init(label: Self.tool(store.items.last?.text ?? ""))
            } else {
                self.init(label: "Writing the reply")
            }
        case .awaitingApproval: self.init(label: "Waiting for your approval", tint: .orange)
        case .stopping: self.init(label: "Stopping", tint: .orange)
        }
    }

    /// "[Tool: Web_Search_Tool] Searching…" reads as "Using Web Search".
    static func tool(_ status: String) -> String {
        guard let match = status.firstMatch(of: /\[Tool: ([^\]]+)\]/) else { return "Working" }
        let name = String(match.1).replacingOccurrences(of: "_Tool", with: "").replacingOccurrences(of: "_", with: " ")
        return "Using \(name)"
    }
}

/// A slim progress bar with the stage's name: it glides from stage to stage, fills when the turn
/// ends, then fades away. Nothing is shown while Aura is idle.
struct TurnProgress: View {
    let stage: TurnStage?
    var width: CGFloat = TurnProgress.width
    @State private var done: TurnStage?  // the full bar after a turn, while it fades
    @State private var fading: Task<Void, Never>?

    private var shown: TurnStage? { stage ?? done }
    static let width: CGFloat = 220

    var body: some View {
        Group {
            if let shown {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(alignment: .firstTextBaseline) {
                        Text(shown.label)
                            .lineLimit(1)
                            .contentTransition(.opacity)
                        Spacer(minLength: 8)
                        if let progress = shown.progress {
                            Text("\(Int((progress * 100).rounded()))%")
                                .monospacedDigit()
                                .contentTransition(.numericText(value: progress))
                        }
                    }
                    .font(.caption2.weight(.medium))
                    .foregroundStyle(.secondary)
                    GeometryReader { geometry in
                        ZStack(alignment: .leading) {
                            Capsule().fill(.quaternary)
                            if let steps = shown.planSteps {
                                PlanStepProgressBar(steps: steps)
                            } else if let progress = shown.progress {
                                Capsule().fill(shown.tint.gradient)
                                    .frame(width: max(3, geometry.size.width * progress))
                            } else {
                                ProgressView()
                                    .progressViewStyle(.linear)
                                    .controlSize(.mini)
                                    .tint(shown.tint)
                                    .frame(width: geometry.size.width, height: 2)
                            }
                        }
                    }
                    .frame(height: 2)
                }
                .frame(width: width)
                .transition(.opacity)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(shown.planSteps.map {
                    "\(shown.label). \(PlanStepProgressBar.summary($0))"
                } ?? shown.progress.map {
                    "\(shown.label), \(Int(($0 * 100).rounded())) percent"
                } ?? "\(shown.label), progress is indeterminate")
            }
        }
        .padding(.top, shown == nil ? 0 : HeaderView.rowGap + 2)
        .animation(.smooth(duration: 0.35), value: shown)
        .onChange(of: stage) { previous, next in
            fading?.cancel()
            guard next == nil, let previous else { done = nil; return }
            // The turn ended: fill the bar, then let it fade.
            done = TurnStage(label: previous.label == "Loading the model" ? "Ready" : "Done", progress: 1)
            fading = Task {
                try? await Task.sleep(for: .milliseconds(700))
                guard !Task.isCancelled else { return }
                done = nil
            }
        }
    }
}

/// Three quiet status lights, each showing only the thing it is named for: the connection to
/// Aura Server, the model the next message will use, and Aura's safeguards.
struct StatusChips: View {
    let store: ChatStore

    var body: some View {
        // One line when there's room; otherwise one light per line, their dots aligned.
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 10) { lights }
            VStack(alignment: .leading, spacing: 4) { lights }
        }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private var lights: some View {
        StatusLight(label: connection.label, color: connection.color, detail: connection.detail)
        StatusLight(label: model.label, color: model.color, detail: model.detail)
        StatusLight(label: safeguards.label, color: safeguards.color, detail: safeguards.detail)
    }

    typealias Light = (label: String, color: Color, detail: String)

    var connection: Light {
        switch store.connection {
        case .starting: ("Starting", .orange, "Aura Server is starting.")
        case let .offline(message): ("Offline", .red, "Aura Server is unavailable: \(message)")
        case .connected: ("Connected", .green, "Aura Server is connected.")
        }
    }

    var model: Light {
        let runtime = store.health?.runtimeHealth
        let detail = runtime.map { "\($0.model): \($0.detail)" } ?? "The model hasn't been checked yet."
        // A turn waking the model knows before the next health check does.
        if store.phase == .waking { return ("Model loading", .orange, detail) }
        switch runtime?.state {
        case "loaded": return ("Model ready", .green, detail)
        case "loading": return ("Model loading", .orange, detail)
        case "idle": return ("Model idle", .secondary, detail)  // normal: it loads with the next message
        case "unavailable": return ("No model", .red, detail)
        case "unknown": return ("Cloud model", .accentColor, detail)
        default: return ("Checking", .secondary, detail)
        }
    }

    var safeguards: Light {
        guard let governance = store.health?.governanceHealth else {
            return ("Checking", .secondary, "Aura's safeguards haven't been checked yet.")
        }
        let connections = governance.optionalConnectionAttention
        let detail = connections.isEmpty ? governance.agent.detail
            : "Optional connection attention: \(connections.joined(separator: ", ")). \(governance.agent.detail)"
        return governance.state == "attention" ? ("Review needed", .orange, detail) : ("Safeguards on", .green, detail)
    }
}

/// One status light: a small dot and a short word, with the full detail on hover.
private struct StatusLight: View {
    let label: String
    let color: Color
    let detail: String

    var body: some View {
        HStack(spacing: 4) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(label).lineLimit(1).fixedSize()
        }
        .font(.caption2.weight(.medium))
        .foregroundStyle(.secondary)
        .animation(.smooth(duration: 0.3), value: label)
        .help(detail)
        .accessibilityLabel("\(label): \(detail)")
    }
}

struct OfflineBanner: View {
    let message: String
    let onRestart: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: "bolt.horizontal.circle").font(.title3).foregroundStyle(.red)
            Text(message).font(.callout).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 4)
            Button("Restart Aura", action: onRestart).controlSize(.small)
        }
        .padding(10)
        .background(.red.opacity(0.10), in: .rect(cornerRadius: 12))
        .padding(.horizontal, 12)
        .padding(.bottom, 6)
    }
}

// MARK: - transcript

/// While Aura starts, and whenever the conversation is empty: Aura's welcome image, feathered
/// into the panel with no hard edge, and a short greeting. While starting, the image breathes
/// slowly as the loading cue (not with Reduce Motion).
struct WelcomeView: View {
    let avatar: Image?
    var name = "Aura"
    var starting = false
    var neoProtocol = false
    var onSetupHelp: (() -> Void)?
    @State private var breathe = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    static func subtitle(starting: Bool, neoProtocol: Bool) -> String {
        if starting { return "Starting Aura Server and your model." }
        if neoProtocol {
            return "Create leads implementation; Trinity plans and reviews, with specialist agents handling focused tasks."
        }
        return "Open Setup help to see what’s ready."
    }

    var body: some View {
        VStack(spacing: 18) {
            Spacer(minLength: 12)
            AvatarView(image: avatar, size: 72, pulsing: starting && !reduceMotion)
                .scaleEffect(breathe ? 1.04 : 1)
                .opacity(breathe ? 1 : 0.9)
            Text(starting ? "Getting \(name) ready…" : "Hi, I'm \(name).")
                .font(.title2.weight(.semibold))
                .contentTransition(.opacity)

            VStack(alignment: .center, spacing: 16) {
                Text(Self.subtitle(starting: starting, neoProtocol: neoProtocol))
                    .font(.body)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .contentTransition(.opacity)

                if neoProtocol {
                    Rectangle()
                        .fill(.primary.opacity(0.10))
                        .frame(height: 1)

                    Text("Create receives Trinity's plan only when you forward it. At the default belief level, you approve every file change.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                } else {
                    Text(starting ? "You can open Setup help while you wait." : "You can check your setup without sending a message.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(20)
            .frame(maxWidth: 520)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .strokeBorder(.primary.opacity(0.08), lineWidth: 1)
            }
            .contentTransition(.opacity)

            if let onSetupHelp {
                Button("Setup help", systemImage: "questionmark.circle", action: onSetupHelp)
                    .buttonStyle(.bordered)
            }
            Text("⌥Space shows or hides this panel")
                .font(.caption)
                .foregroundStyle(.tertiary)
                .opacity(starting ? 0 : 1)
            Spacer(minLength: 12)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(.horizontal, 24)
        .padding(.vertical, 12)
        .animation(.smooth(duration: 0.4), value: starting)
        .onChange(of: starting, initial: true) { _, isStarting in
            if isStarting && !reduceMotion {
                withAnimation(.easeInOut(duration: 2.4).repeatForever(autoreverses: true)) { breathe = true }
            } else {
                withAnimation(.smooth(duration: 0.6)) { breathe = false }
            }
        }
    }

}

struct TranscriptView: View {
    let store: ChatStore
    let avatar: Image?
    @State private var position = ScrollPosition(edge: .bottom)
    /// Whether the view follows the conversation's end, as a chat window does. Scrolling up yourself
    /// stops it; scrolling back to the bottom, or sending a message, starts it again.
    @State private var following = true
    @State private var phase = ScrollPhase.idle

    var body: some View {
        ScrollView {
            TranscriptContent(store: store, avatar: avatar, lazy: true)
        }
        // The scroll viewport must stay inside the flexible lane. The reviewer card is a
        // sibling below this view, so clipping here makes its top edge an actual paint boundary,
        // not just an arrangement convention.
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .clipped()
        .scrollIndicators(.automatic)
        .scrollPosition($position)
        .defaultScrollAnchor(.bottom, for: .initialOffset)
        .onScrollPhaseChange { _, new in phase = new }
        // Only your own scrolling changes `following`; content growing under a still view doesn't.
        .onScrollGeometryChange(for: Bool.self) { geometry in
            geometry.contentOffset.y + geometry.containerSize.height >= geometry.contentSize.height - 48
        } action: { _, atBottom in
            if phase != .idle { following = atBottom }
        }
        // A reply streaming in, a new bubble, the typing dots: stay at the end while following.
        .onScrollGeometryChange(for: CGFloat.self) { $0.contentSize.height } action: { _, _ in
            if following { position.scrollTo(edge: .bottom) }
        }
        // A card appearing under the transcript (Forward to Neo, the blueprint, the plan) shrinks the
        // viewport while the content stays the same height, so nothing above fired and the newest
        // lines ended up below the card's top edge (the user, 2026-12-09). The card's top is the new
        // bottom: follow it too, and once more after the card's own layout settles.
        .onScrollGeometryChange(for: CGFloat.self) { $0.containerSize.height } action: { old, new in
            guard following, new < old else { return }
            position.scrollTo(edge: .bottom)
            Task { @MainActor in
                for _ in 0..<3 {
                    try? await Task.sleep(for: .milliseconds(60))
                    if following { position.scrollTo(edge: .bottom) }
                }
            }
        }
        // Your own new message always brings the view to the end, once laid out (the lazy list
        // measures a new row a moment after it's added, so one scroll alone stopped short).
        .onChange(of: store.items.count) { old, new in
            guard new > old, store.items.last?.role == .user else { return }
            following = true
            position.scrollTo(edge: .bottom)
            Task { @MainActor in
                for _ in 0..<3 {
                    try? await Task.sleep(for: .milliseconds(60))
                    if following { position.scrollTo(edge: .bottom) }
                }
            }
        }
    }
}

/// A new bubble fades in as it rises a little into place. Only the newest one animates, and only
/// itself: the bubbles already shown never fade, move or redraw when one is added.
struct Arrival: ViewModifier {
    @State private var shown: Bool

    init(animated: Bool) { _shown = State(initialValue: !animated) }

    func body(content: Content) -> some View {
        content
            .opacity(shown ? 1 : 0)
            .offset(y: shown ? 0 : 8)
            .onAppear {
                guard !shown else { return }
                withAnimation(.smooth(duration: 0.25)) { shown = true }
            }
    }
}

/// The messages themselves (separate from the scroll view so snapshot tests can render them).
struct TranscriptContent: View {
    let store: ChatStore
    let avatar: Image?
    var lazy = true

    var body: some View {
        let rows = Group {
            let vaultRoot = store.health?.vault
            // One copy of the list for the whole pass. A row keeps the position it was built with, and
            // SwiftUI can refresh a row once more after the store's list has become shorter (a chat
            // deleted or left): looked up in the live list, that position is out of range and the
            // app stops (crash, 2026-12-23).
            let items = store.items
            let newest = items.last?.id
            // A lazy stack can overestimate the end of a long conversation when
            // wrapped tables vary in height. Give the scroll view a measured tail
            // to anchor on while older messages remain virtualized.
            let split = lazy ? max(0, items.count - 6) : 0
            if split > 0 {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(items.enumerated().prefix(split), id: \.element.id) { index, item in
                        ItemView(item: item, store: store, avatar: avatar, vaultRoot: vaultRoot)
                            .padding(.top, Self.spacing(before: index, in: items))
                    }
                }
            }
            ForEach(items.enumerated().dropFirst(split), id: \.element.id) { index, item in
                ItemView(item: item, store: store, avatar: avatar, vaultRoot: vaultRoot)
                    .modifier(Arrival(animated: item.id == newest))
                    .padding(.top, Self.spacing(before: index, in: items))
            }
            // Neo role activity belongs to each agent's own chat window. The main ChatView is
            // Trinity's conversation surface during Neo and must never accumulate persistent
            // roster/status cards. HOL still mirrors the read-only state for the terminal and
            // agent-specific windows.
            if store.phase == .thinking || store.phase == .waking || store.phase.isPrefilling {
                let elapsed: Int? = if case let .prefill(seconds) = store.phase { seconds } else { nil }
                TypingIndicator(waking: store.phase == .waking, prefillElapsed: elapsed, avatar: avatar)
                    .padding(.top, 10)
            } else if store.phase == .stopping {
                TypingIndicator(waking: false, stopping: true, avatar: avatar)
                    .accessibilityLabel("Stopping the current task")
                    .padding(.top, 10)
            }
        }
        VStack(alignment: .leading, spacing: 0) { rows }
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
    }

    /// Generous space between turns, tight space between a tool line and what it belongs to.
    /// `items` is the list the row was built from, never the store's live one.
    static func spacing(before index: Int, in items: [ChatStore.Item]) -> CGFloat {
        guard index > 0, index < items.count else { return 0 }
        let (previous, current) = (items[index - 1].role, items[index].role)
        if current == .status || previous == .status { return 6 }
        if previous == .user || current == .user { return 16 }
        return 10
    }
}

private struct BubbleEdgeModifier: ViewModifier {
    let color: Color
    let radius: CGFloat

    func body(content: Content) -> some View {
        // Message bubbles intentionally have no outline; their fill and spacing provide the
        // separation while cards and controls retain their own depth treatment.
        content
    }
}

extension View {  // module-wide: Neo's card (NeoMessageCard.swift) uses the same edge
    func bubbleEdge(_ color: Color, radius: CGFloat) -> some View {
        modifier(BubbleEdgeModifier(color: color, radius: radius))
    }
}

struct ItemView: View {
    let item: ChatStore.Item
    let store: ChatStore
    let avatar: Image?
    var vaultRoot: String? = nil  // a value, so a status refresh doesn't redraw every bubble
    @Environment(\.chatText) private var chat
    @Environment(\.bubbles) private var bubbles
    @Environment(\.openHOLTerminal) private var openHOLTerminal
    @AppStorage(ChatAppearance.avatarSizeKey) private var avatarSize = ChatAppearance.defaultAvatarSize
    @AppStorage(ChatAppearance.textPaddingKey) private var textPadding = ChatAppearance.defaultTextPadding

    var body: some View {
        content
    }

    @ViewBuilder private var content: some View {
        switch item.role {
        case .user:
            VStack(alignment: .trailing, spacing: 3) {
                HStack(alignment: .center) {
                    Spacer(minLength: 56)
                    UserAvatarView(size: ChatAppearance.avatarSize(avatarSize))
                    VStack(alignment: .leading, spacing: ChatAppearance.verticalTextPadding(textPadding)) {
                        ReadAloudBadge(item: item, store: store)
                        LongText(item.text)
                            .font(chat.font())
                            .textSelection(.enabled)
                    }
                        .padding(.horizontal, ChatAppearance.textPadding(textPadding))
                        .padding(.vertical, ChatAppearance.verticalTextPadding(textPadding))
                        .foregroundStyle(bubbles.userText)
                        .background(bubbles.userBackground, in: .rect(cornerRadius: 16))
                        .bubbleEdge(bubbles.userBorder, radius: 16)
                        .contextMenu { MessageMenu(item: item, store: store) }
                }
                if item.origin == "slack" {  // the owner wrote it in Slack (the Unified Command Stream)
                    Label("From Slack", systemImage: "iphone")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .padding(.trailing, 6)
                        .accessibilityLabel("Sent from Slack")
                }
                if let developer = item.developer {  // handed to Claude Code or Codex in the chat box
                    Label("To \(EngineInfo.named(developer)?.label ?? developer)", systemImage: DeveloperPicker.symbol)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .padding(.trailing, 6)
                }
            }
        case .aura where item.speaker == "notice":  // Neo launched: Aura's note, not a reply
            Label(DisplayNames.text(item.text), systemImage: "bolt.horizontal.circle")
                .font(chat.font(0.82))
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .center)
                .multilineTextAlignment(.center)
                .textSelection(.enabled)
        case .aura where item.speaker == "neo":
            NeoMessageCard(text: item.text, lead: item.lead)  // Neo's own card, as he wrote this reply
        case .aura:
            AuraMessage(item: item, store: store, avatar: avatar, vaultRoot: vaultRoot)
            if store.holSessionActive, let handoff = NeoHandoff.extract(from: item.text) {
                NeoHandoffCard(item: item, handoff: handoff, store: store)
            }
        case .status:
            ToolStatusView(text: item.text)
                .contextMenu { MessageMenu(item: item, store: store) }
        case .approval:
            if let ref = item.actions.first?.step {
                PlanStepBanner(ref: ref)
            }
            if item.isFileChanges {
                FileChangesCard(item: item, store: store)
            } else if item.actions.count == 1, let task = item.actions[0].developerTask {
                DeveloperTaskCard(item: item, task: task, store: store)
            } else if item.actions.count == 1, let plan = item.actions[0].plan {
                PlanCard(item: item, plan: plan, store: store)
            } else if item.actions.count == 1, item.actions[0].tool == ReviewCard.tool {
                ReviewCard(item: item, store: store)
            } else if item.actions.count == 1, let build = item.actions[0].build {
                SpecificationApprovalCard(item: item, proposal: build, store: store)
            } else {
                ApprovalCard(item: item, store: store)
            }
        case .advice:
            if let advice = item.advice {
                AdviceCard(item: item, advice: advice, store: store)
            }
        case .error:
            VStack(alignment: .leading, spacing: 6) {
                ReadAloudBadge(item: item, store: store)
                Label(DisplayNames.text(item.text), systemImage: "exclamationmark.triangle.fill")
                    .font(chat.font(0.92))
                    .foregroundStyle(.orange)
                    .contextMenu { MessageMenu(item: item, store: store) }
                if item.opensHOLTerminal {
                    Button("Open HOL Terminal…") { openHOLTerminal() }
                        .help("Finish \(DisplayNames.agent(.neo))'s missing phases there, then send your message again")
                }
            }
            .padding(.leading, 32)
        case .task:
            TaskCard(skill: item.text, taskID: item.actions.first?.description)
        case .build:
            TaskCard(skill: item.text, taskID: item.actions.first?.description, building: true)
        case .incoming:
            if let message = item.incoming {
                IncomingMessageCard(message: message)
                    .contextMenu { MessageMenu(item: item, store: store) }
            }
        case .hol:
            HOLTranscriptCard(text: item.text, avatar: avatar)
                .contextMenu { MessageMenu(item: item, store: store) }
        }
    }
}

/// Read-only, bounded observability from a Human-Out-of-Loop session. It uses the same bubble
/// language as Aura replies while keeping the lead's terminal role explicit. It intentionally has
/// no reply affordance, so the user's ordinary chat messages cannot reach the isolated container.
struct HOLTranscriptCard: View {
    let text: String
    let avatar: Image?
    @Environment(\.chatText) private var chat
    @Environment(\.bubbles) private var bubbles
    @AppStorage(ChatAppearance.avatarSizeKey) private var avatarSize = ChatAppearance.defaultAvatarSize
    @AppStorage(ChatAppearance.textPaddingKey) private var textPadding = ChatAppearance.defaultTextPadding
    @State private var hovering = false
    @State private var copied = false

    var body: some View {
        HStack(alignment: .bottom, spacing: 6) {
            HStack(alignment: .center, spacing: 10) {
                AvatarView(image: avatar, size: ChatAppearance.avatarSize(avatarSize))
                VStack(alignment: .leading, spacing: 4) {
                    Label("Human Out of the Loop · lead output", systemImage: "terminal.fill")
                        .font(chat.font(0.78, weight: .semibold))
                        .foregroundStyle(bubbles.auraText.opacity(0.78))
                    ParsedMarkdown(text: text, vaultRoot: nil).equatable()
                        .foregroundStyle(bubbles.auraText)
                        .tint(bubbles.auraText)
                        .textSelection(.enabled)
                }
                .padding(.horizontal, ChatAppearance.textPadding(textPadding))
                .padding(.vertical, ChatAppearance.verticalTextPadding(textPadding))
                .background(bubbles.auraBackground, in: .rect(cornerRadius: 16))
                .bubbleEdge(bubbles.auraBorder, radius: 16)
                .contextMenu {
                    Button("Copy Message") { Clipboard.copy(text) }
                }
            }
            Button {
                Clipboard.copy(text)
                copied = true
            } label: {
                Image(systemName: copied ? "checkmark" : "doc.on.doc").font(.caption)
            }
            .buttonStyle(.plain)
            .foregroundStyle(.secondary)
            .help("Copy HOL lead output")
            .opacity(hovering || copied ? 1 : 0)
            Spacer(minLength: 8)
        }
        .onHover { hovering = $0; if !$0 { copied = false } }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Human Out of the Loop lead output mirrored for Aura review: \(DisplayNames.text(text))")
    }
}

/// A read-only, attributed Neo role bubble. It is derived from HOL state and cannot dispatch work
/// by typing or by selecting a role. The only action shown is a human decision for an explicit
/// pending approval record from the existing HOL change gate.
struct NeoAgentBubble: View {
    let message: NeoAgentMessage
    let store: ChatStore
    @Environment(\.chatText) private var chat
    @Environment(\.bubbles) private var bubbles
    @AppStorage(ChatAppearance.avatarSizeKey) private var avatarSize = ChatAppearance.defaultAvatarSize
    @AppStorage(ChatAppearance.textPaddingKey) private var textPadding = ChatAppearance.defaultTextPadding
    @AppStorage(ChatAppearance.neoBubbleKey) private var neoBubble = ChatAppearance.defaultNeoBubble
    @AppStorage(ChatAppearance.neoBubbleTransparencyKey) private var neoBubbleTransparency = ChatAppearance.defaultNeoBubbleTransparency
    @State private var decisionSubmitted = false

    private var icon: Image? {
        AgentPortrait.image(for: message.agentID).map { Image(nsImage: $0) }
    }

    private var agentBubble: Color {
        (ChatAppearance.color(hex: neoBubble) ?? bubbles.auraBackground)
            .opacity(1 - min(max(neoBubbleTransparency, 0), 1))
    }

    private var agentText: Color {
        ChatAppearance.color(hex: neoBubble).map(ChatAppearance.textColor(on:)) ?? bubbles.auraText
    }

    private var agentBorder: Color {
        ChatAppearance.color(hex: neoBubble)?.opacity(0.62) ?? bubbles.auraBorder
    }

    var body: some View {
        HStack(alignment: .bottom, spacing: 6) {
            HStack(alignment: .center, spacing: 10) {
                if icon == nil {
                    AgentSymbolAvatar(agent: message.agentID, size: ChatAppearance.avatarSize(avatarSize) * 1.12)
                } else {
                    AvatarView(image: icon, size: ChatAppearance.avatarSize(avatarSize))
                }
                VStack(alignment: .leading, spacing: 5) {
                    HStack(spacing: 6) {
                        Text(DisplayNames.agent(message.agentID.rawValue))
                            .font(chat.font(0.82, weight: .semibold))
                        Text("Create")
                            .font(chat.font(0.72))
                            .foregroundStyle(.secondary)
                        Spacer()
                        Text(message.status.rawValue.capitalized)
                            .font(chat.font(0.68, weight: .semibold))
                            .foregroundStyle(message.status == .blocked ? .orange : .secondary)
                    }
                    Text(message.text.isEmpty ? "No activity detail reported." : message.text)
                        .font(chat.font(0.86))
                        .foregroundStyle(agentText)
                        .textSelection(.enabled)
                    if message.requiresHumanApproval, let approvalID = message.approvalID, !decisionSubmitted {
                        HStack(spacing: 8) {
                            Text("Human approval required")
                                .font(chat.font(0.72, weight: .semibold))
                                .foregroundStyle(.orange)
                            Spacer()
                            Button("Approve") {
                                decisionSubmitted = true
                                store.decideHOLTask(approvalID: approvalID, approve: true)
                            }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.small)
                            Button("Deny", role: .destructive) {
                                decisionSubmitted = true
                                store.decideHOLTask(approvalID: approvalID, approve: false)
                            }
                            .controlSize(.small)
                        }
                    }
                }
                .padding(.horizontal, ChatAppearance.textPadding(textPadding))
                .padding(.vertical, ChatAppearance.verticalTextPadding(textPadding))
                .background(agentBubble, in: .rect(cornerRadius: 16))
                .bubbleEdge(agentBorder, radius: 16)
            }
            Spacer(minLength: 8)
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Agent \(DisplayNames.agent(message.agentID.rawValue)) bubble. \(message.text)")
    }
}

/// A site Neo or Trinity asked to read with the Web Reader. Allow approves the host from now on
/// (removable in Settings → Web sites); Deny is the default button, and no answer in two minutes is a Deny.
/// Files dropped on ChatView from outside the Vault (T4): the user chooses, per drop, to copy them
/// into the Vault or to let Aura read them where they are (read-only, this conversation only).
/// Cancel is the default: nothing is copied and nothing is granted.
struct DropCard: View {
    let store: ChatStore
    let drop: ChatStore.PendingDrop
    @Environment(\.chatText) private var chat

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(drop.paths.count == 1 ? "Give Aura \(drop.names[0])?" : "Give Aura these \(drop.paths.count) files?",
                  systemImage: "tray.and.arrow.down")
                .font(chat.font(0.86, weight: .semibold))
            if drop.paths.count > 1 {
                Text(drop.names.joined(separator: ", "))
                    .font(chat.font(0.76).monospaced()).lineLimit(3).textSelection(.enabled)
            }
            Text("Copy into Vault puts a copy in Dropped/ in your Vault; the original isn't changed. "
                 + "Read where it is lets Aura read only \(drop.paths.count == 1 ? "this file" : "these files"), "
                 + "without changing \(drop.paths.count == 1 ? "it" : "them"), until you start a new chat. "
                 + "Read where it is takes text files only; copy a PDF.")
                .font(chat.font(0.78))
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Copy into Vault") { Task { await store.resolveDrop(.copy) } }
                Button("Read where it is") { Task { await store.resolveDrop(.read) } }
                Button("Cancel") { Task { await store.resolveDrop(nil) } }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
            }
        }
        .padding(12)
        .background(Color.primary.opacity(0.055), in: .rect(cornerRadius: 14))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 14), color: Color.orange, intensity: 0.75)
        .padding(.horizontal, 12)
        .padding(.bottom, 4)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Dropped files: \(drop.names.joined(separator: ", ")). Cancel is the default.")
    }
}

/// Why a dropped file wasn't attached (a refusal or an error), until it's dismissed or the next drop.
struct DropNoticeLine: View {
    let store: ChatStore
    let notice: String
    @Environment(\.chatText) private var chat

    var body: some View {
        HStack(alignment: .top) {
            Label(notice, systemImage: "exclamationmark.triangle.fill")
                .font(chat.font(0.76)).foregroundStyle(.orange)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
            Spacer()
            Button("Dismiss") { store.dismissDropNotice() }.buttonStyle(.borderless)
        }
        .padding(.horizontal, 16)
        .padding(.bottom, 4)
    }
}

/// A web search Aura's session asks to make. Every search asks, with the query shown whole and exactly
/// as it would be sent; Allow sends that one query, once, and approves no site. Deny is the default.
struct SearchRequestCard: View {
    let store: ChatStore
    let request: SearchRequest
    @Environment(\.chatText) private var chat

    /// What the card says an Allow does, with where the query goes in the server's words.
    static func explains(_ request: SearchRequest) -> String {
        "Aura makes the search for \(DisplayNames.text(request.who)) and passes on the results as text. Allow sends this "
            + "one query to \(request.destinations), once. Nothing is remembered: the next search asks again."
    }

    /// The line about private data that every search card carries: the server's words, and a fixed line of
    /// the app's own where the server sent none. A card is never drawn without it.
    static func privateLine(_ request: SearchRequest) -> String {
        let sent = request.note.trimmingCharacters(in: .whitespacesAndNewlines)
        return sent.isEmpty ? "This session holds your private data: check the query contains none of it." : sent
    }

    /// How long the query is, since a space at either end can't be seen.
    static func length(_ request: SearchRequest) -> String {
        "This exact query, \(request.query.unicodeScalars.count) characters."
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label {  // verbatim: a name is shown as it came, never read as formatting
                Text(verbatim: "\(DisplayNames.text(request.who)) wants to search the web")
            } icon: {
                Image(systemName: "magnifyingglass")
            }
            .font(chat.font(0.86, weight: .semibold))
            Text(verbatim: Self.explains(request))
                .font(chat.font(0.78))
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Text(verbatim: request.query)  // whole and unchanged: what the user allows is what is sent
                .font(chat.font(0.8).monospaced())
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
            Text(verbatim: Self.length(request))  // spaces at an end don't show: the count does, as on the chat's card
                .font(chat.font(0.72))
                .foregroundStyle(.secondary)
            Label {  // on every such card: the server's line, or this one if it sent none (Aura's review)
                Text(verbatim: Self.privateLine(request))
            } icon: {
                Image(systemName: "exclamationmark.triangle")
            }
            .font(chat.font(0.78, weight: .medium))
            .foregroundStyle(.orange)
            .fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Allow This Search") { store.decideSearch(request.id, allow: true) }
                Button("Deny") { store.decideSearch(request.id, allow: false) }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
            }
            .disabled(store.decidingSearch != nil)
        }
        .padding(12)
        .background(Color.primary.opacity(0.055), in: .rect(cornerRadius: 14))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 14), color: Color.orange, intensity: 0.75)
        .padding(.horizontal, 12)
        .padding(.bottom, 4)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Text(verbatim: "\(DisplayNames.text(request.who)) asks to search the web for: \(request.query). Deny is the default."))
    }
}

struct SiteRequestCard: View {
    let store: ChatStore
    let request: SiteRequest
    @Environment(\.chatText) private var chat

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("\(DisplayNames.text(request.who)) wants to read \(request.host)", systemImage: "globe")
                .font(chat.font(0.86, weight: .semibold))
            Text("Aura reads it for \(DisplayNames.text(request.who)) in a sandbox and passes on the page as text. Allow lets "
                 + "\(request.host) be read from now on; you can remove it in Settings. Links to other sites stay refused.")
                .font(chat.font(0.78))
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if !request.purpose.isEmpty {
                Text(request.purpose)  // verbatim: what the user allows
                    .font(chat.font(0.76).monospaced())
                    .lineLimit(2)
                    .textSelection(.enabled)
            }
            HStack {
                Spacer()
                Button("Allow \(request.host)") { store.decideSite(request.id, allow: true) }
                Button("Deny") { store.decideSite(request.id, allow: false) }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
            }
            .disabled(store.decidingSite != nil)
        }
        .padding(12)
        .background(Color.primary.opacity(0.055), in: .rect(cornerRadius: 14))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 14), color: Color.orange, intensity: 0.75)
        .padding(.horizontal, 12)
        .padding(.bottom, 4)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("\(DisplayNames.text(request.who)) asks to read \(request.host). Deny is the default.")
    }
}

/// S5 (docker-sandboxes-s5.md): Neo asks to pull one Docker Hub image into his sandbox. Two cards, each
/// Deny by default: the lookup (his image's name goes to Docker Hub), then the pull of the exact digest
/// it found. The image, the digest and the profile are shown as the server sent them.
struct PullRequestCard: View {
    let store: ChatStore
    let request: SandboxPullRequest
    @Environment(\.chatText) private var chat

    static func title(_ request: SandboxPullRequest) -> String {
        let who = DisplayNames.text(request.who)
        return request.isPull ? "\(who) wants to pull \(request.image)"
            : "\(who) wants to look up \(request.image) on Docker Hub"
    }

    static func allowLabel(_ request: SandboxPullRequest) -> String { request.isPull ? "Allow pull" : "Allow lookup" }

    /// The pull card's digest, whole: what an Allow allows. None on the lookup card.
    static func digestLine(_ request: SandboxPullRequest) -> String? { request.isPull ? request.digest : nil }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(Self.title(request), systemImage: "shippingbox")
                .font(chat.font(0.86, weight: .semibold))
            Text(request.profile)
                .font(chat.font(0.78))
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if let digest = Self.digestLine(request) {
                Text(digest)  // verbatim: what the user allows
                    .font(chat.font(0.72).monospaced())
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
            HStack {
                Spacer()
                Button(Self.allowLabel(request)) { store.decidePull(request.id, allow: true) }
                Button("Deny") { store.decidePull(request.id, allow: false) }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
            }
            .disabled(store.decidingPull != nil)
        }
        .padding(12)
        .background(Color.primary.opacity(0.055), in: .rect(cornerRadius: 14))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 14), color: Color.orange, intensity: 0.75)
        .padding(.horizontal, 12)
        .padding(.bottom, 4)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("\(Self.title(request)). Deny is the default.")
    }
}

/// HOL Choice 1 · Goal and Blueprint in ChatView (D11): Aura's proposal for the user's message.
/// Nothing launches until Confirm; the other Choices keep their defaults (Claude Code, Low belief).
struct BlueprintCard: View {
    let store: ChatStore
    let pending: ChatStore.PendingBlueprint
    @Environment(\.chatText) private var chat

    /// The card's last line: how Neo starts and, with the sandbox tool on, where its commands run (S6).
    /// A task as the blueprint stores it: Confirm launches exactly this, so it is never renamed.
    static func taskLine(_ index: Int, _ task: String) -> String { "\(index + 1). \(task)" }

    static func startText(_ pending: ChatStore.PendingBlueprint) -> String {
        NeoSessionLaunchPrompt.blueprintStart(sandbox: pending.sandboxTool)
    }

    var body: some View {
        let blueprint = pending.blueprint
        VStack(alignment: .leading, spacing: 8) {
            Label("This is a \(blueprint.kind) blueprint", systemImage: "square.stack.3d.up")
                .font(chat.font(0.86, weight: .semibold))
            if let note = blueprint.proposedByNote {
                Text(DisplayNames.text(note)).font(chat.font(0.74)).foregroundStyle(.secondary)
            }
            if !blueprint.tasks.isEmpty {
                VStack(alignment: .leading, spacing: 2) {
                    ForEach(Array(blueprint.tasks.enumerated()), id: \.offset) { index, task in
                        Text(verbatim: Self.taskLine(index, task)).font(chat.font(0.78))
                    }
                }
            }
            Text("It will involve: " + (blueprint.skills.isEmpty ? "no skills" : blueprint.skills.joined(separator: ", ")) + ".")
                .font(chat.font(0.78)).fixedSize(horizontal: false, vertical: true)
            if !blueprint.gaps.isEmpty {
                Text("Missing: " + blueprint.gaps.map(\.name).joined(separator: ", ")
                     + ". Change it in the HOL Terminal to request them in the Workshop.")
                    .font(chat.font(0.76)).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
            if let needs = blueprint.suggestedNeedsLine {  // R11: names no skill has, apart from the gaps
                Text(DisplayNames.text(needs))
                    .font(chat.font(0.76)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Text(DisplayNames.text(Self.startText(pending)))
                .font(chat.font(0.76)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button("Cancel") { store.dismissPendingBlueprint() }
                Spacer()
                Button("Change in the HOL Terminal") { store.changePendingBlueprintInHOL() }
                Button("Confirm and launch") { store.confirmPendingBlueprint() }
                    .buttonStyle(.borderedProminent)
                    .disabled(store.isBusy)
                    .help(store.isBusy ? "Wait for the current reply to finish." : "Launches \(DisplayNames.agent(.neo)) with this blueprint.")
            }
        }
        .padding(12)
        .background(Color.primary.opacity(0.055), in: .rect(cornerRadius: 14))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 14), color: MatrixTerminalTheme.green, intensity: 0.75)
        .padding(.horizontal, 12)
        .padding(.bottom, 4)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Aura proposes a \(blueprint.kind) blueprint for your message. Nothing launches until you confirm.")
    }
}

/// "Forward to Neo": sends Trinity's latest reply and the user's note to Neo as reviewer feedback.
/// Nothing reaches Neo from here without this deliberate action.
/// The plan card (create-full-cycle-design.md, P3/P4). One approval opens every ticket from the text
/// shown here, which is the server's stored copy: each ticket's whole handoff, its check, and the
/// whole-goal check. Deny is the default; only this card approves a plan.
struct NeoPlanCard: View {
    /// The intent as the server stored it: the approval is for exactly this text, so it is never renamed.
    static func intentText(_ summary: String) -> String { summary }

    let store: ChatStore
    let plan: NeoPlanState
    var panel = CGSize(width: CGFloat.infinity, height: .infinity)
    @State private var clarification = ""
    @Environment(\.chatText) private var chat

    /// A window too small for the card's fixed text beside its packages (in a narrow one that text is tall):
    /// all of it scrolls, the warning first, and only the title, the intent and the buttons stay in place.
    static func isShort(_ plan: NeoPlanState, _ panel: CGSize) -> Bool {
        plan.addsPackages && (panel.height < 1100 || panel.width < 700)
    }
    private var short: Bool { Self.isShort(plan, panel) }

    static func title(_ plan: NeoPlanState) -> String {
        if plan.state == "shipped", let goal = plan.goal { return "Cycle \(goal.cycles.count) of this goal has shipped" }
        if plan.tickets.isEmpty { return "Trinity's plan can't be approved" }
        let cycle = plan.goal.map { $0.earlier.isEmpty ? "" : " · cycle \($0.cycles.count + 1) of at most \($0.max)" } ?? ""
        return "Trinity's plan · \(plan.tickets.count) tickets\(cycle)"
    }

    private var explanation: some View {
        Text("Approve it once and Create opens every ticket from the text below, in this order. Later changes to a ticket need your Forward. Each file still needs an Allow: yours, or Create's within the Belief level you chose.")
            .font(chat.font(0.76)).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private var limits: some View {
        if let limits = plan.limitsLine {
            Text(DisplayNames.text(limits)).font(chat.font(0.72)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        if let vendor = plan.vendorLine {
            Text(vendor).font(chat.font(0.72)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        Text(plan.estimateLine).font(chat.font(0.72)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(Self.title(plan),
                  systemImage: "list.bullet.clipboard")
                .font(chat.font(0.86, weight: .semibold))
            if !plan.problem.isEmpty {
                Label(DisplayNames.text(plan.problem), systemImage: "exclamationmark.triangle.fill")
                    .font(chat.font(0.76)).foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let intent = plan.intent {
                ScrollView {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Intent · revision \(intent.revision)").fontWeight(.semibold)
                        Text(verbatim: Self.intentText(intent.summary)).textSelection(.enabled)
                        if !intent.changed.isEmpty {
                            Text("Changed requirements · \(intent.changed.joined(separator: ", "))")
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 105).font(chat.font(0.76))
                if intent.enforced && plan.state != "approved" {
                    HStack {
                        TextField(intent.question == "purpose" ? "What should this accomplish?" : "Revised objective and purpose",
                                  text: $clarification)
                        Button("Update intent") { store.clarifyPlan(intent, answer: clarification) }
                            .disabled(store.decidingHOLPlan || clarification.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }.onChange(of: intent.ack) { _, _ in clarification = "" }
                }
            }
            if !plan.tickets.isEmpty {
                if !short {
                    explanation
                    if let needs = plan.needs, !needs.toAdd.isEmpty { NeoPlanNeedsSummary(needs: needs) }
                }
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        if let needs = plan.needs, !needs.toAdd.isEmpty {
                            if short { NeoPlanNeedsSummary(needs: needs) }
                            NeoPlanNeedsList(needs: needs)
                        }
                        if short { explanation }
                        ForEach(plan.tickets) { ticket in NeoPlanTicketRow(ticket: ticket) }
                        VStack(alignment: .leading, spacing: 3) {
                            Text("Whole-goal check, run when you approve and again before anything ships:")
                                .font(chat.font(0.72)).foregroundStyle(.secondary)
                            Text(plan.goalCheck).font(chat.font(0.78).monospaced().weight(.semibold)).textSelection(.enabled)
                            Text("It must fail now with: \(plan.expectedFailure). At the Ship it must pass, and no reason replaces it.")
                                .font(chat.font(0.72)).foregroundStyle(.secondary)
                        }
                        if short { limits }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: short ? min(320, panel.height * 0.4) : 320)
                if !short { limits }
            }
            if let goal = plan.goal, plan.state != "approved", !goal.earlier.isEmpty {
                GoalChainView(store: store, goal: goal, planWaits: plan.canDeny)
            }
            if let error = store.holPlanError {
                Label(DisplayNames.text(error), systemImage: "exclamationmark.triangle.fill")
                    .font(chat.font(0.74)).foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
            }
            if plan.canDeny {
                HStack {
                    if store.decidingHOLPlan {
                        ProgressView().controlSize(.small)
                        Text("Create is working…").font(chat.font(0.74)).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Approve plan") { store.decideHOLPlan(approve: true, shown: plan) }
                        .disabled(!plan.canApprove)
                        .help("Runs the whole-goal check, which must fail now, then opens the tickets and starts Create.")
                    Button("Deny") { store.decideHOLPlan(approve: false, shown: plan) }
                        .keyboardShortcut(.defaultAction)
                        .help("Drops this plan. Nothing is opened.")
                }
                .disabled(store.decidingHOLPlan)
            }
        }
        .padding(12)
        .background(Color.primary.opacity(0.055), in: .rect(cornerRadius: 14))
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Trinity's plan card. Nothing opens unless you press Approve plan. Deny is the default.")
    }
}

/// One ticket on the plan card: what it is for, its check, and the whole handoff, folded.
struct NeoPlanTicketRow: View {
    let ticket: NeoPlanTicket
    @Environment(\.chatText) private var chat

    /// A ticket's heading and details as stored: one approval opens every ticket from this text,
    /// so the display-name rewrite never touches it (code review, 2026-12-13).
    static func heading(_ ticket: NeoPlanTicket) -> String {
        "Ticket \(ticket.number)\(ticket.number == 0 ? " · the acceptance test" : ""): \(ticket.title)"
    }

    static func details(_ ticket: NeoPlanTicket) -> String {
        ([ticket.size] + (ticket.stages.isEmpty ? [] : [ticket.stages])
            + (ticket.skills.isEmpty ? [] : ["skills: " + ticket.skills.joined(separator: ", ")])).joined(separator: " · ")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(verbatim: Self.heading(ticket))
                .font(chat.font(0.8, weight: .semibold))
                .fixedSize(horizontal: false, vertical: true)
            Text(verbatim: Self.details(ticket)).font(chat.font(0.72)).foregroundStyle(.secondary)
            if !ticket.scope.isEmpty {
                Text("Scope: " + ticket.scope.joined(separator: ", ")).font(chat.font(0.72)).foregroundStyle(.secondary)
            }
            Text(ticket.check).font(chat.font(0.76).monospaced()).textSelection(.enabled)
            DisclosureGroup("The handoff Create receives") {
                Text(ticket.handoff)
                    .font(chat.font(0.74).monospaced())
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .textSelection(.enabled)
            }
            .font(chat.font(0.72))
        }
    }
}

struct ReviewerFeedbackCard: View {
    let store: ChatStore
    @Binding var annotation: String
    @Environment(\.chatText) private var chat
    @Environment(\.bubbles) private var bubbles

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("Forward to Create", systemImage: "arrowshape.turn.up.right.fill")
                .font(chat.font(0.86, weight: .semibold))
            Text("Sends Trinity's latest reply and your note to Create for review. To give Create work, press Forward handoff to Create under Trinity's handoff.")
                .font(chat.font(0.78))
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if let reply = store.trinityLatestReply {
                Text(reply)  // verbatim: Forward sends exactly this
                    .font(chat.font(0.76))
                    .foregroundStyle(bubbles.auraText.opacity(0.82))
                    .lineLimit(6)
                    .textSelection(.enabled)
                    .padding(8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(bubbles.auraBackground.opacity(0.5), in: .rect(cornerRadius: 9))
                    .auraDepthBorder(RoundedRectangle(cornerRadius: 9), color: bubbles.auraBorder, intensity: 0.75)
            }
            TextField("Note for Create (optional)", text: $annotation, axis: .vertical)
                .textFieldStyle(.roundedBorder)
                .lineLimit(2...5)
            HStack {
                if let error = store.reviewerFeedbackError {
                    Label(DisplayNames.text(error), systemImage: "exclamationmark.triangle.fill")
                        .font(chat.font(0.72))
                        .foregroundStyle(.orange)
                }
                Spacer()
                Button {
                    store.forwardHOLFeedback(annotation: annotation) { sent in
                        if sent { annotation = "" }  // kept if it didn't go, so it needn't be retyped
                    }
                } label: {
                    Label(store.forwardingHOLFeedback ? "Forwarding…" : "Forward to Create", systemImage: "paperplane.fill")
                }
                .buttonStyle(.borderedProminent)
                .disabled(!store.canForwardHOLFeedback || store.forwardingHOLFeedback)
            }
        }
        .padding(12)
        .background(Color.primary.opacity(0.055), in: .rect(cornerRadius: 14))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 14), color: Color.accentColor, intensity: 0.75)
        .padding(.horizontal, 12)
        .padding(.bottom, 4)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Forward to Create card. Sends Trinity's latest reply and your note to Create only when you press Forward.")
    }
}

/// Trinity's handoff for Neo. It reaches Neo only when the user presses Forward, through the same
/// checked envelope as Reviewer feedback (Agent Smith and Agent Jones check it on the server).
struct NeoHandoffCard: View {
    let item: ChatStore.Item
    let handoff: String
    let store: ChatStore
    @Environment(\.chatText) private var chat

    var body: some View {
        let sent = store.forwardedHandoffs.contains(item.id)
        VStack(alignment: .leading, spacing: 8) {
            Label("Handoff for \(DisplayNames.agent(.neo))", systemImage: "arrowshape.turn.up.right.fill")
                .font(chat.font(0.82).weight(.semibold))
            Text(handoff)  // verbatim: Forward sends exactly this
                .font(chat.font(0.78).monospaced())
                .textSelection(.enabled)
                .lineLimit(12)
            // Aura's W4 review (Q4): before forwarding, the user sees the exact command that will run.
            if let check = NeoHandoff.check(from: handoff) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Forwarding runs this exact command, in an isolated throwaway copy, before and after \(DisplayNames.agent(.neo))'s work:")
                        .font(chat.font(0.72)).foregroundStyle(.secondary)
                    Text(check)
                        .font(chat.font(0.78).monospaced().weight(.semibold))
                        .textSelection(.enabled)
                }
            } else {
                Label("No Check: line. The ticket can't complete Verify.", systemImage: "exclamationmark.circle")
                    .font(chat.font(0.72)).foregroundStyle(.orange)
            }
            HStack {
                if let error = store.reviewerFeedbackError {
                    Label(DisplayNames.text(error), systemImage: "exclamationmark.triangle.fill")
                        .font(chat.font(0.72)).foregroundStyle(.orange)
                }
                Spacer()
                Button {
                    store.forwardNeoHandoff(from: item)
                } label: {
                    Label(sent ? "Handoff forwarded to Create" : (store.forwardingHOLFeedback ? "Forwarding…" : "Forward handoff to Create"),
                          systemImage: sent ? "checkmark.circle.fill" : "paperplane.fill")
                }
                .buttonStyle(.borderedProminent)
                .disabled(sent || !store.canForwardNeoHandoff)
            }
        }
        .padding(12)
        .background(Color.primary.opacity(0.055), in: .rect(cornerRadius: 14))
        .padding(.leading, 32)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Trinity's handoff for Create. It is sent only if you press Forward handoff to Create.")
    }
}

/// A live Slack or Discord message: who wrote it, where, and what they said. Aura answers only
/// the user's own messages to it in Slack (when switched on); anything else, the user can ask it to.
struct IncomingMessageCard: View {
    let message: IncomingMessage
    @Environment(\.chatText) private var chat

    /// People's words, shown as written.
    private var messageText: AttributedString { AttributedString(message.text) }

    private var badge: String? {
        switch message.kind {
        case "mention": "mentions Aura"
        case "reply": "not posted"
        default: nil
        }
    }

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: message.source == "Slack" ? "number.square.fill" : "bubble.left.and.bubble.right.fill")
                .font(chat.font(1.05))
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(message.heading).font(chat.font(0.82).weight(.semibold)).foregroundStyle(.secondary)
                    if let badge {
                        Text(badge)
                            .font(chat.font(0.75).weight(.medium))
                            .padding(.horizontal, 6).padding(.vertical, 1)
                            .background(Color.accentColor.opacity(0.18), in: .capsule)
                    }
                }
                (Text(message.author).bold() + Text(": ") + Text(messageText))
                    .font(chat.font(0.95))
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 8)
        }
        .padding(10)
        .background(Color.primary.opacity(0.06), in: .rect(cornerRadius: 12))
        .overlay(alignment: .leading) {
            if message.isToAura {  // written to Aura: a stripe in Aura's color
                Capsule().fill(Color.accentColor).frame(width: 3).padding(.vertical, 8)
            }
        }
        .padding(.leading, 32)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("New \(message.source) message in \(message.place) from \(message.author): \(message.text)")
    }
}

/// Aura's reply: in its bubble (violet unless the user chose another color), with a copy button
/// on hover and Copy Message / Copy Conversation on right-click.
/// A reply's Markdown, parsed again only when its own text changes: a long reply isn't re-parsed
/// (and its text laid out again) because something else in the panel changed.
struct ParsedMarkdown: View, Equatable {
    let text: String
    let vaultRoot: String?

    var body: some View { MarkdownView(text, vaultRoot: vaultRoot) }
}

struct AuraMessage: View {
    let item: ChatStore.Item
    let store: ChatStore
    let avatar: Image?
    var vaultRoot: String? = nil
    @Environment(\.bubbles) private var bubbles
    @AppStorage(ChatAppearance.avatarSizeKey) private var avatarSize = ChatAppearance.defaultAvatarSize
    @AppStorage(ChatAppearance.textPaddingKey) private var textPadding = ChatAppearance.defaultTextPadding
    @State private var hovering = false
    @State private var copied = false

    var body: some View {
        HStack(alignment: .bottom, spacing: 6) {
            HStack(alignment: .center, spacing: 10) {
                AvatarView(image: avatar, size: ChatAppearance.avatarSize(avatarSize))
                VStack(alignment: .leading, spacing: ChatAppearance.verticalTextPadding(textPadding)) {
                    ReadAloudBadge(item: item, store: store)
                    ParsedMarkdown(text: item.text, vaultRoot: vaultRoot).equatable()
                }
                    .foregroundStyle(bubbles.auraText)
                    .tint(bubbles.auraText)  // links: underlined, in the bubble's text color
                    .padding(.horizontal, ChatAppearance.textPadding(textPadding))
                    .padding(.vertical, ChatAppearance.verticalTextPadding(textPadding))
                    .background(bubbles.auraBackground, in: .rect(cornerRadius: 16))
                    .bubbleEdge(bubbles.auraBorder, radius: 16)
                    .contextMenu { MessageMenu(item: item, store: store) }
            }
            Button {
                Clipboard.copy(ChatStore.copyText(item))
                copied = true
            } label: {
                Image(systemName: copied ? "checkmark" : "doc.on.doc").font(.caption)
            }
            .buttonStyle(.plain)
            .foregroundStyle(.secondary)
            .help("Copy this reply")
            .opacity(hovering || copied ? 1 : 0)
            Spacer(minLength: 8)
        }
        .onHover { hovering = $0; if !$0 { copied = false } }
    }
}

/// Right-click on any message.
struct MessageMenu: View {
    let item: ChatStore.Item
    let store: ChatStore

    var body: some View {
        Button("Copy Message") { Clipboard.copy(ChatStore.copyText(item)) }
        Button("Copy Conversation") { Clipboard.copy(store.conversationText()) }
        if ReadAloud.mayRead(item) {
            Divider()
            Button(store.speech?.reading == item.id.uuidString ? "Stop Reading" : "Read Aloud") { store.readItem(item) }
            Button("Read From Here") { store.readFrom(item) }
        }
    }
}

/// A skill audit (or a Developer build) started from the chat: it continues in the Workshop.
struct TaskCard: View {
    let skill: String
    let taskID: String?
    var building = false
    @Environment(\.openWorkshop) private var openWorkshop

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: building ? "wrench.and.screwdriver.fill" : "hammer.fill").foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(building ? "Building the **\(skill)** skill" : "Auditing the **\(skill)** skill").font(.callout)
                Text(building ? "In an isolated container, then the Security Governor. Follow it live in the Workshop."
                    : "Checks run in a shadow project; you decide in the Workshop.")
                    .font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 8)
            Button("Open Workshop") { openWorkshop(taskID) }.controlSize(.small)
        }
        .padding(10)
        .background(Color.primary.opacity(0.06), in: .rect(cornerRadius: 12))
        .padding(.leading, 32)
    }
}

/// Opens the Workshop window, optionally on a task (like SwiftUI's OpenURLAction).
public struct OpenWorkshopAction: Sendable {
    private let handler: @MainActor @Sendable (String?) -> Void

    public init(_ handler: @escaping @MainActor @Sendable (String?) -> Void) {
        self.handler = handler
    }

    @MainActor public func callAsFunction(_ taskID: String?) { handler(taskID) }
}

public extension EnvironmentValues {
    /// Provided by the app.
    @Entry var openWorkshop = OpenWorkshopAction { _ in }
    /// Opens the HOL Terminal (a missing Neo phase is finished there).
    @Entry var openHOLTerminal = OpenHOLTerminalAction {}
}

/// ChatView's HOL Terminal opener, for its rows. Called only from views, on the main actor.
public struct OpenHOLTerminalAction: @unchecked Sendable {
    private let handler: () -> Void

    public init(_ handler: @escaping () -> Void) { self.handler = handler }
    @MainActor public func callAsFunction() { handler() }
}

/// Tool activity: smaller and quieter than Aura's speech.
struct ToolStatusView: View {
    let text: String
    @Environment(\.chatText) private var chat

    var body: some View {
        Label {
            Text(Self.readable(text))  // copy: right-click → Copy Message
        } icon: {
            Image(systemName: icon)
        }
        .font(chat.font(0.85))
        .foregroundStyle(.secondary)
        .lineLimit(2)
        .padding(.leading, 32)
    }

    private var icon: String {
        if text.contains("Web_Search_Tool") { return "globe" }
        if text.contains("Code_Interpreter_Tool") { return "terminal" }
        if text.contains("Voice_Tool") { return "speaker.wave.2" }
        if text.contains("Persona_Tool") { return "person.crop.circle" }
        if text.contains("Skill_Tool") { return "puzzlepiece.extension" }
        if text.contains("Governor") { return "checkmark.shield" }
        if text.contains("Workshop") { return "hammer" }
        if text.contains("[Tool: Gmail]") { return "envelope" }
        if text.contains("[Tool: Calendar]") { return "calendar" }
        if text.contains("[Tool: Drive]") { return "doc.text" }
        if text.contains("[Tool: Slack]") { return "number" }
        if text.contains("[Tool: Discord]") { return "bubble.left.and.bubble.right" }
        if text.contains("[Tool: Connections]") { return "link" }
        if text.contains("[Tool: Developer]") { return DeveloperPicker.symbol }
        return "folder"
    }

    /// "[Tool: File_System_Tool] Reading 'a.csv'..." -> "Reading 'a.csv'…" (the icon names the tool).
    static func readable(_ status: String) -> String { StatusLine.readable(status) }
}

/// Safety first: Deny is the default button (Return); allowing takes a deliberate click.
struct ApprovalCard: View {
    let item: ChatStore.Item
    let store: ChatStore

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ReadAloudBadge(item: item, store: store)
                .padding(.bottom, 4)  // gap to the content = the card's 12-point padding
            Label("\(store.persona.name) wants to:", systemImage: "hand.raised.fill")
                .font(.subheadline.weight(.semibold))
            ForEach(Array(item.actions.enumerated()), id: \.offset) { _, action in
                Text(action.description)  // verbatim: what the user approves is what runs
                    .font(.system(.callout, design: .monospaced))
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let decisions = item.decisions {
                Label(Self.outcome(decisions, elsewhere: item.answeredElsewhere), systemImage: decisions.contains(true) ? "checkmark.circle" : "xmark.circle")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                HStack(spacing: 8) {
                    Spacer()
                    Button("Allow") { store.decide(Array(repeating: true, count: item.actions.count), on: item.id) }
                    Button("Deny") { store.decide(Array(repeating: false, count: item.actions.count), on: item.id) }
                        .keyboardShortcut(.defaultAction)
                }
                .controlSize(.regular)
            }
        }
        .padding(12)
        .background(.orange.opacity(0.10), in: .rect(cornerRadius: 12))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 12), color: .orange, intensity: 0.8)
        .padding(.leading, 32)
    }

    static func outcome(_ decisions: [Bool], elsewhere: String? = nil) -> String {
        if decisions.isEmpty, elsewhere == "slack" { return "Answered in Slack" }
        if decisions.isEmpty { return "Expired: Aura restarted before you answered" }
        if decisions.allSatisfy({ $0 }) { return "Allowed" }
        return decisions.contains(true) ? "Partly allowed" : "Denied"
    }
}

/// "Thinking…" / "Waking up…": quieter than speech, with a gentle pulse.
struct TypingIndicator: View {
    let waking: Bool
    var prefillElapsed: Int?
    var stopping = false
    let avatar: Image?
    @State private var animating = false

    var body: some View {
        HStack(spacing: 10) {
            AvatarView(image: avatar, size: 22, pulsing: waking)
            Text(stopping ? "Stopping…" : waking ? "Waking up…" : prefillElapsed.map { "Preparing model context (\($0)s)" } ?? "Thinking")
                .font(.caption)
                .foregroundStyle(.tertiary)
            if !waking && !stopping {
                HStack(spacing: 3) {
                    ForEach(0..<3, id: \.self) { i in
                        Circle()
                            .frame(width: 4, height: 4)
                            .opacity(animating ? 0.9 : 0.25)
                            .animation(.easeInOut(duration: 0.6).repeatForever().delay(Double(i) * 0.2), value: animating)
                    }
                }
                .foregroundStyle(.tertiary)
            }
        }
        .onAppear { animating = true }
    }
}

// MARK: - input

/// The chat box's live text editor, known from its last caret move.
@MainActor private final class ComposerEditor { weak var view: NSTextView? }

struct InputBar: View {
    let store: ChatStore
    let speechInput: WhisperInputController?
    @State private var draft = ""
    @State private var fieldHeight: CGFloat = 0  // the text's full height (it can exceed what's shown)
    @State private var spokenHeight: CGFloat = 0  // the same, for the words shown while dictating
    @State private var editor = ComposerEditor()
    @State private var dictated: String?
    @State private var composerWidth: CGFloat = 0
    @FocusState private var focused: Bool
    @Environment(\.chatText) private var chat
    @Environment(\.bubbles) private var bubbles
    @Environment(\.colorScheme) private var colorScheme

    init(store: ChatStore, speechInput: WhisperInputController? = nil) {
        self.store = store
        self.speechInput = speechInput
    }

    private var composerTextColor: Color {
        ChatComposerStyle.inputTextColor(for: colorScheme)
    }

    private var composerPlaceholderColor: Color {
        ChatComposerStyle.placeholderColor(for: colorScheme)
    }

    private var skillQuery: String? {
        guard store.developer == nil, !(store.holSessionActive && store.holNeo != nil) else { return nil }
        return ChatSkillCommand.query(draft)
    }

    var body: some View {
        VStack(spacing: 0) {
            if let query = skillQuery, let transport = store.transport {
                ChatSkillPicker(transport: transport, query: query) { command in
                    draft = command
                    focused = true
                }
            }
            if speechInput?.isDictating != true, let speechFailure {
                Text(speechFailure).font(.callout).foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true).padding(.horizontal, 16)
            }
            composer
        }
        .onChange(of: store.dictationContext) { speechInput?.cancelDictation(); clearDelivery() }
        .onChange(of: store.momentOptions) { clearDelivery() }
        .onChange(of: draft) {
            if let dictated, dictated != draft {
                self.dictated = draft.isEmpty ? nil : ""
                speechInput?.clearMeasurement()
            }
        }
        .onDisappear { speechInput?.cancelDictation(); clearDelivery() }
    }

    private func clearDelivery() {
        dictated = nil
        speechInput?.clearMeasurement()
    }

    private var composer: some View {
        HStack(alignment: .center, spacing: 0) {
            // While dictating, the box is the recorder (the user, 2026-12-14): cancel, the mic's waveform, stop.
            // The draft and the words said so far stand above the waveform (the user, 2026-12-21).
            if speechInput?.isDictating == true {
                recorder
            } else {
                draftControls
            }
        }
        .padding(.leading, 8)
        .padding(.trailing, 6)
        .padding(.vertical, 6)
        .background(bubbles.userBackground, in: .rect(cornerRadius: 18))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 18), color: bubbles.userBorder, intensity: 1)
        .padding(12)
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { composerWidth = $0 }
        .onChange(of: store.focusRequests) { focused = true }
        .onChange(of: store.lastRejectedInput) { _, rejected in
            if let rejected { draft = rejected }
        }
        .onChange(of: store.attachedText) { _, attached in  // T4: a dropped file's line joins the draft
            guard let attached else { return }
            draft = draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                ? attached.text + "\n" : draft + (draft.hasSuffix("\n") ? "" : "\n") + attached.text + "\n"
            focused = true
        }
    }

    @ViewBuilder private var recorder: some View {
        RoundButton(symbol: "xmark", enabled: true) { speechInput?.cancelDictation() }
            .help("Cancel dictation")
            .accessibilityLabel("Cancel dictation")
            .padding(.horizontal, 3)
        VStack(alignment: .leading, spacing: 2) {
            if !spokenDraft.isEmpty {
                ScrollView(.vertical) {
                    spokenText
                        .font(chat.font())
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.vertical, Self.fieldPadding)
                        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { spokenHeight = $0 }
                }
                .scrollIndicators(spokenHeight > cap ? .automatic : .never)
                .defaultScrollAnchor(.bottom)
                .frame(height: min(max(spokenHeight, chat.lineHeight + 2 * Self.fieldPadding), cap))
                .accessibilityLabel("Dictated so far")
                .accessibilityValue(spokenDraft)
            }
            recordingStatus
        }
        .padding(.horizontal, 8)
        RoundButton(symbol: "stop.fill", enabled: speechCanToggle, action: toggleSpeech)
            .help(speechIsStopping ? "Finishing transcription…" : "Stop recording")
            .accessibilityLabel(speechIsStopping ? "Finishing transcription" : "Stop recording")
            .padding(.horizontal, 3)
    }

    /// The draft as it will read once the dictation ends.
    private var spokenDraft: String { Dictation.appending(speechInput?.transcript ?? "", to: draft) }

    /// Solid once a second live pass agrees; the newest guesses are fainter, as they may still change (the user, 2026-12-21).
    private var spokenText: Text {
        let words = (speechInput?.transcript ?? "").split(whereSeparator: \.isWhitespace)
        let sure = min(speechInput?.sureWords ?? 0, words.count)
        let solid = Dictation.appending(words[..<sure].joined(separator: " "), to: draft)
        let guess = Dictation.appending(words[sure...].joined(separator: " "), to: solid).dropFirst(solid.count)
        return Text("\(Text(solid).foregroundStyle(composerTextColor))\(Text(String(guess)).foregroundStyle(composerTextColor.opacity(0.5)))")
    }

    private var recordingStatus: some View {
        Group {
            if speechIsPreparing {
                Label("Preparing microphone…", systemImage: "hourglass")
            } else if speechIsStopping {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.small)
                    Text("Transcribing…")
                }
            } else {
                DictationWaveform(levels: speechInput?.levels ?? [], color: composerTextColor)
            }
        }
        .font(chat.font())
        .foregroundStyle(composerPlaceholderColor)
        .frame(maxWidth: .infinity, minHeight: chat.lineHeight + 2 * Self.fieldPadding)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(speechIsPreparing ? "Preparing microphone" : speechIsStopping ? "Transcribing" : "Recording")
    }

    @ViewBuilder private var draftControls: some View {
            HStack(spacing: 4) {
                DeveloperPicker(store: store, chipWidth: store.developer == nil ? 32 : 80)
                if store.developer == nil { ChatModelPicker(store: store, chipWidth: 90) }
            }
            // Keep the controls visually centered in their own left-hand lane whether it holds
            // Aura's two selectors or one chosen Developer.
            .frame(width: store.developer == nil ? 130 : 80, alignment: .center)
            .clipped()

            Rectangle()
                .fill(bubbles.userText.opacity(0.5))
                // A bare Rectangle is vertically flexible; constraining it keeps the composer
                // to the field's natural one-line height until the user adds more text.
                .frame(width: 1, height: 26)
                .padding(.horizontal, 5)
                .accessibilityHidden(true)

            // The field is always as tall as its text; the box shows up to `maxLines` of it and
            // scrolls the rest, kept at the bottom where the typing is. (A capped field alone
            // drew lines past the cap over the border: the bigger the font, the sooner.)
            ScrollView(.vertical) {
                ZStack(alignment: .topLeading) {
                    if draft.isEmpty {
                        Text(placeholder)
                            .font(chat.font())
                            .foregroundColor(composerPlaceholderColor)
                            .padding(.vertical, Self.fieldPadding)
                            .allowsHitTesting(false)
                    }
                    TextField("", text: $draft, axis: .vertical)
                        .textFieldStyle(.plain)
                        .font(chat.font())
                        .foregroundStyle(composerTextColor)
                        // On macOS, tint is also the insertion-point color for the native
                        // editor. Keep the caret in the same readable color as the draft text.
                        .tint(composerTextColor)
                        // Keep writing assistance local to macOS. Suggestions and spell checking use
                        // the person's own Writing Tools settings; draft text is never sent anywhere
                        // until they press Send.
                        .autocorrectionDisabled(false)
                        .lineLimit(1...)
                        .focused($focused)
                        // Return sends. Shift-Return starts a new line, and the next item in a list.
                        // Held down it repeats, and never sends. Text still being composed keeps its own Return.
                        .onKeyPress(keys: [.return], phases: [.down, .repeat]) { press in
                            guard press.modifiers.contains(.shift), editor.view?.hasMarkedText() != true else { return .ignored }
                            change(ComposerText.newLine)
                            return .handled
                        }
                        .onSubmit(send)
                        .disabled(store.transport == nil || store.phase == .awaitingApproval)
                        .padding(.vertical, Self.fieldPadding)
                        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { fieldHeight = $0 }
                        .help("Spell checking and text completion follow your Mac’s Writing Tools settings.")
                        .accessibilityLabel(placeholder)
                }
            }
            .scrollIndicators(fieldHeight > cap ? .automatic : .never)
            .defaultScrollAnchor(.bottom)
            .frame(height: min(max(fieldHeight, chat.lineHeight + 2 * Self.fieldPadding), cap))  // one line until measured
            // The field's editor only scrolls its own clip view: when the caret moves above or below
            // what the box shows (arrow keys, a click, ⌘↑), scroll the box to it.
            .onReceive(NotificationCenter.default.publisher(for: NSTextView.didChangeSelectionNotification)) { note in
                guard focused, let view = note.object as? NSTextView, view.isFieldEditor else { return }
                editor.view = view
                Self.reveal(view)
            }
            .layoutPriority(1)
            if composerWidth >= 400 { structureMenu }  // in a narrower panel the text needs the room; Shift-Return still works
            // Shown near the limit only, at its full width: squeezed, it wrapped and stretched the box.
            if let limit = store.chatInputCapacity?.maxCharacters, !draft.isEmpty, draft.count >= limit * 4 / 5 {
                Text("\(draft.count.formatted()) / \(limit.formatted())")
                    .font(.caption2.monospacedDigit())
                    .fixedSize()
                    .foregroundStyle(draft.count > limit ? Color.red : .secondary)
                    .padding(.horizontal, 6)
                    .help("Available input adapts to the loaded model's context window and reply headroom.")
            }
            if store.isBusy {
                RoundButton(symbol: store.isStopping ? "hourglass" : "stop.fill", enabled: !store.isStopping, action: store.stop)
                    .help(store.isStopping ? "Stopping current task" : "Stop")
                    .padding(.horizontal, 3)
            } else {
                RoundButton(symbol: "arrow.up", enabled: canSend && !speechIsActive, action: send).help("Send")
                    .padding(.horizontal, 3)
            }
            // Another view's recording (the HOL Terminal) shares the controller: the button waits for it.
            RoundButton(symbol: speechIsActive ? "hourglass" : "mic.fill",
                        enabled: speechCanToggle,
                        action: toggleSpeech)
                .help(speechIsActive ? "The microphone is in use" : "Dictate into the draft")
                .accessibilityLabel(speechIsActive ? "The microphone is in use" : "Dictate into the draft")
                .padding(.horizontal, 3)
    }

    /// New lines and lists by mouse, for the text at the caret or selected.
    private var structureMenu: some View {
        Menu {
            Button("New line (Shift-Return)") { change(ComposerText.newLine) }
            Button("New paragraph") { change(ComposerText.newParagraph) }
            Divider()
            Button("Bulleted list") { change { ComposerText.list(.bullets, in: $0, at: $1) } }
            Button("Numbered list") { change { ComposerText.list(.numbers, in: $0, at: $1) } }
        } label: {
            Image(systemName: "list.bullet").font(.system(size: 12, weight: .bold)).foregroundStyle(composerTextColor.opacity(0.8))
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .frame(width: 26, height: 26)
        .disabled(store.transport == nil || store.phase == .awaitingApproval)
        .help("New lines and lists")
        .accessibilityLabel("New lines and lists")
    }

    /// Through the box's own editor while it is in use, so the caret and undo follow; else at the draft's end.
    private func change(_ make: (String, NSRange) -> ComposerText.Edit) {
        if focused, let view = editor.view, view.window?.firstResponder === view, view.string == draft {
            let edit = make(view.string, view.selectedRange())
            view.insertText(edit.text, replacementRange: edit.range)
        } else {
            guard editor.view?.hasMarkedText() != true else { return }
            draft = ComposerText.applying(make(draft, NSRange(location: (draft as NSString).length, length: 0)), to: draft)
            focused = true
            Task {  // a field that gains focus selects all its text, and the next key would replace it
                try? await Task.sleep(for: .milliseconds(50))
                guard focused, let view = editor.view, view.string == draft else { return }
                view.setSelectedRange(NSRange(location: (draft as NSString).length, length: 0))
            }
        }
    }

    private var canSend: Bool {
        let withinModelLimit = store.chatInputCapacity.map { capacity in
            guard let limit = capacity.maxCharacters else { return true }
            return draft.count <= limit
        } ?? true
        return skillQuery == nil && store.canSend && withinModelLimit && !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var speechIsActive: Bool { speechInput?.isActive == true }

    private var speechIsPreparing: Bool { speechInput?.state.isPreparing == true }

    private var speechIsStopping: Bool { speechInput?.state == .stopping }

    private var speechFailure: String? { speechInput?.failureMessage }

    private var speechCanToggle: Bool {
        guard let speechInput else { return false }
        if speechInput.state.isPreparing || speechIsStopping { return false }
        if speechInput.isActive { return speechInput.isDictating }
        return !store.isBusy && store.transport != nil && store.phase != .awaitingApproval
    }

    static let maxLines: CGFloat = 15
    static let fieldPadding: CGFloat = 6  // above and below the text

    /// The box's tallest: `maxLines` lines in the chat's typeface, plus the field's padding.
    static func maxHeight(_ chat: ChatTextStyle) -> CGFloat {
        chat.lineHeight * maxLines + 2 * fieldPadding
    }

    private var cap: CGFloat { Self.maxHeight(chat) }

    /// Scroll the box (the closest scroll view around the field) so the caret is in view.
    static func reveal(_ editor: NSTextView) {
        guard let layout = editor.layoutManager, let container = editor.textContainer,
              let document = editor.enclosingScrollView?.documentView else { return }
        let at = min(editor.selectedRange().location, max(layout.numberOfGlyphs - 1, 0))
        var caret = layout.numberOfGlyphs == 0 ? .zero
            : layout.boundingRect(forGlyphRange: NSRange(location: at, length: 1), in: container)
        caret.origin.x += editor.textContainerOrigin.x
        caret.origin.y += editor.textContainerOrigin.y
        document.scrollToVisible(editor.convert(caret, to: document).insetBy(dx: 0, dy: -4))
    }

    private var placeholder: String {
        if store.transport == nil { return "Aura is offline" }
        if store.isAnsweringElsewhere { return "Aura is answering from Slack…" }
        if store.phase == .awaitingApproval { return "Answer the approval request first" }
        if let developer = store.developer, let engine = EngineInfo.named(developer) {
            return Self.neoProtocolPrompt(for: engine)
        }
        if store.holSessionActive && store.holNeo != nil { return "Ask Trinity…" }
        return "Ask \(store.persona.name)… or type / for commands"
    }

    static func neoProtocolPrompt(for engine: EngineInfo) -> String {
        "Use \(engine.label) for Create..."
    }

    private func send() {
        guard canSend, !speechIsActive else { return }
        var expression: TurnExpression?
        if store.momentOptions.recognition, let dictated {
            let audio = store.momentOptions.acoustic ? speechInput?.takeMeasurement(for: draft) : nil
            expression = TurnExpression(mode: dictated == draft ? "dictated" : "edited", delivery: audio)
        }
        if store.send(draft, expression: expression) { draft = ""; clearDelivery() }
    }

    private func toggleSpeech() {
        guard let speechInput else { return }
        if speechInput.isDictating {
            speechInput.stop()
            return
        }
        let context = store.dictationContext
        let standalone = draft.isEmpty
        speechInput.startDictation(analyzeVoice: standalone && store.momentOptions.acoustic) { words in
            guard context == store.dictationContext else { return }
            draft = Dictation.appending(words, to: draft)
            if store.momentOptions.recognition { dictated = standalone ? draft : "" }
            focused = true
        }
    }
}

/// Who the next message goes to: Aura (who may still decide to bring in a Developer), or a
/// continuing isolated Claude Code or Codex session through Aura. Developer file changes still
/// need the user's approval. The choice stays until it's changed.
struct DeveloperPicker: View {
    let store: ChatStore
    let chipWidth: CGFloat?
    static let symbol = "chevron.left.forwardslash.chevron.right"
    private var engines: [EngineInfo] { store.developerInfo?.engines ?? EngineInfo.known }

    init(store: ChatStore, chipWidth: CGFloat? = nil) {
        self.store = store
        self.chipWidth = chipWidth
    }

    var body: some View {
        Menu {
            Picker("Send to", selection: Binding(get: { store.developer ?? "" },
                                                 set: { store.developer = $0.isEmpty ? nil : $0 })) {
                Text(store.persona.name).tag("")
                ForEach(engines) { engine in
                    Text(Self.menuLabel(for: engine)).tag(engine.name).disabled(engine.problem != nil)
                }
            }
            .pickerStyle(.inline)
        } label: {
            DeveloperChip(developer: store.developer, width: chipWidth)
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .help(store.developer == nil ? "Send to \(store.persona.name), or start a Claude Code or Codex session"
              : "Start or continue an isolated \(EngineInfo.named(store.developer ?? "")?.label ?? "Developer") session through Aura; changed files still need approval.")
        .accessibilityLabel(accessibilityLabel)
    }

    private var accessibilityLabel: String {
        guard let developer = store.developer,
              let engine = EngineInfo.named(developer) else {
            return "Send to \(store.persona.name), Claude Code, or Codex"
        }
        return "Continue an isolated \(engine.label) session through Aura; Aura's chat model is bypassed"
    }

    static func neoProtocolLabel(for engine: EngineInfo) -> String {
        "\(engine.label) (Create)"
    }

    /// "Claude Code (Create) · Opus 5.5 · medium": the model chosen in Model settings, when the server says.
    static func menuLabel(for engine: EngineInfo) -> String {
        [neoProtocolLabel(for: engine), engine.modelSummary].compactMap { $0 }.joined(separator: " · ")
    }
}

/// The chat box's choice, at a glance: a quiet code symbol, or the chosen Developer's name.
struct DeveloperChip: View {
    let developer: String?
    let width: CGFloat?
    @Environment(\.bubbles) private var bubbles

    init(developer: String?, width: CGFloat? = nil) {
        self.developer = developer
        self.width = width
    }

    var body: some View {
        HStack(spacing: 3) {
            Image(systemName: DeveloperPicker.symbol)
            if let developer, let engine = EngineInfo.named(developer) {
                Text(engine.label)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .font(.system(size: 11, weight: .semibold))
        .foregroundStyle(bubbles.userText)
        .padding(.leading, developer == nil ? 9 : 7)
        .padding(.trailing, developer == nil ? 5 : 7)
        .frame(width: width, height: 26, alignment: developer == nil ? .center : .leading)
        .clipped()
        .background(developer == nil ? Color.clear : Color.accentColor.opacity(0.14), in: .capsule)
    }
}

/// An icon and its text, close together (the top row is narrow). Every icon gets the same width,
/// so the gaps between items are the same whatever the symbol's shape.
private struct CompactLabel: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 3) { configuration.icon.frame(width: 12); configuration.title }
    }
}

/// Live resource use in one row at the top left: CPU, memory, storage, and the local model's
/// last speed (after a local reply).
private struct AuraUsageView: View {
    @ObservedObject var usage: AuraRuntimeUsage
    let performance: LocalModelPerformance?

    var body: some View {
        // One line when there's room; otherwise two (CPU and memory over storage and speed).
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 10) { cpu; memory; storage; speed }
            Grid(alignment: .leading, horizontalSpacing: 10, verticalSpacing: 3) {
                GridRow { cpu; memory }
                GridRow { storage; speed }
            }
        }
        .labelStyle(CompactLabel())
        .font(.system(size: 10, weight: .medium, design: .rounded).monospacedDigit())
        .foregroundStyle(.secondary)
        .lineLimit(1)
        .fixedSize(horizontal: false, vertical: true)  // wraps to two lines in a narrow column
        .animation(.smooth(duration: 0.3), value: performance == nil)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Resource use: CPU \(usage.cpuText), memory \(usage.memoryText), storage \(usage.storageText)"
                            + (performance.map { ", \(Self.detail($0))" } ?? ""))
    }

    private var cpu: some View {
        Label(usage.cpuText, systemImage: "gauge.with.dots.needle.50percent")
            .help("CPU currently used by Aura's macOS app process.")
    }

    private var memory: some View {
        Label(usage.memoryText, systemImage: "memorychip").help(usage.memoryDetail)
    }

    private var storage: some View {
        Label(usage.storageText, systemImage: "internaldrive")
            .help("Aura app bundle, application data and logs. Local model downloads and disposable developer workspaces are excluded.")
    }

    @ViewBuilder private var speed: some View {
        if let performance {
            Label("\(performance.outputTokensPerSecond.formatted(.number.precision(.fractionLength(1)))) tok/s · "
                  + "\(performance.totalDuration.formatted(.number.precision(.fractionLength(1))))s",
                  systemImage: "speedometer")
                .help(Self.detail(performance))
                .transition(.opacity)
        }
    }

    static func detail(_ performance: LocalModelPerformance) -> String {
        "Local model's last reply: \(performance.totalDuration.formatted(.number.precision(.fractionLength(2)))) seconds total; \(performance.outputTokens) tokens at \(performance.outputTokensPerSecond.formatted(.number.precision(.fractionLength(2)))) tokens per second."
    }
}

/// The Aura model for the next messages. It starts on the Startup model saved in Settings;
/// "Automatic" sends each message to its role's model instead.
/// Developer turns use the selected coding harness, so this control is shown only for Aura turns.
struct ChatModelPicker: View {
    let store: ChatStore
    let chipWidth: CGFloat?
    @Environment(\.openModels) private var openModels
    @Environment(\.bubbles) private var bubbles
    static let automatic = ""
    static let labelLength = 14  // characters before the chip applies its final width constraint

    init(store: ChatStore, chipWidth: CGFloat? = nil) {
        self.store = store
        self.chipWidth = chipWidth
    }

    /// A long model file name, shortened in the middle so its family and size stay readable
    /// ("Ternary-…Q2_0"). macOS draws this menu as a native pop-up sized to its whole title, so
    /// the title itself must be short. The full name is in the menu and the help.
    static func short(_ name: String, _ length: Int = labelLength) -> String {
        guard name.count > length else { return name }
        let head = (length - 1) / 2, tail = length - 1 - head
        return "\(name.prefix(head))…\(name.suffix(tail))"
    }
    static let sections = [(provider: "ollama", title: "Local Ollama"), (provider: "llamacpp", title: "Local llama.cpp"),
                           (provider: "mlx", title: "Local MLX"), (provider: "omlx", title: "Local oMLX"),
                           (provider: "anthropic", title: "Anthropic cloud")]

    private var catalog: ModelCatalog? { store.modelCatalog }
    private var selection: Binding<String> {
        Binding(
            get: {
                guard let model = store.chatModel else { return Self.automatic }
                return "\(model.provider)|\(model.model)"
            },
            set: { value in
                let pieces = value.split(separator: "|", maxSplits: 1).map(String.init)
                store.pickChatModel(pieces.count == 2 ? ModelChoice(provider: pieces[0], model: pieces[1]) : nil)
            }
        )
    }

    var body: some View {
        Menu {
            Picker("Aura model", selection: selection) {
                Text("Automatic (model by task)").tag(Self.automatic)
                if let catalog {
                    ForEach(Self.sections, id: \.provider) { section in
                        let models = catalog.models(for: section.provider)
                        if !models.isEmpty {
                            Section(section.title) {
                                ForEach(models, id: \.self) { model in
                                    Text(model).tag("\(section.provider)|\(model)")
                                }
                            }
                        }
                    }
                }
            }
            .pickerStyle(.inline)
            Divider()
            Button("Model settings…") { openModels(.settings, model: store.chatModel ?? store.automaticModel) }
        } label: {
            HStack(spacing: 3) {
                Image(systemName: "cpu")
                // A long model file name keeps to its lane: shortened in the middle, so both its
                // family and its size stay readable (the full name is in the menu and the help).
                Text(modelLabel)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .font(.system(size: 11, weight: .semibold))
            .foregroundStyle(bubbles.userText)
            .padding(.horizontal, 7)
            .frame(width: chipWidth, height: 26, alignment: .leading)
            .clipped()
            .background(store.chatModel == nil ? Color.clear : Color.accentColor.opacity(0.14), in: .capsule)
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .disabled(store.developer != nil || catalog == nil)
        .help(store.developer != nil ? "Developer turns use their selected coding harness"
              : "\(store.chatModel?.model ?? "Automatic"): choose the model for your Aura messages, or Automatic to pick one by task")
    }

    private var modelLabel: String {
        if let model = store.chatModel { return Self.short(model.model) }
        if let model = store.automaticModel { return "Auto · \(Self.short(model.model, Self.labelLength - 7))" }
        return "Auto"
    }
}

/// Aura asks to hand a job to Claude Code or Codex: who gets what (the task, and a measured copy of
/// a vault folder), then the task itself. Deny is the default (Return).
struct DeveloperTaskCard: View {
    let item: ChatStore.Item
    let task: DeveloperTask
    let store: ChatStore
    @Environment(\.chatText) private var chat

    private var label: String { EngineInfo.named(task.engine)?.label ?? "a Developer" }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ReadAloudBadge(item: item, store: store)
                .padding(.bottom, 4)  // gap to the content = the card's 12-point padding
            Label("\(store.persona.name) wants to hand this to \(label):", systemImage: DeveloperPicker.symbol)
                .font(.subheadline.weight(.semibold))
            Text(task.task)
                .font(chat.font(0.95))
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.primary.opacity(0.05), in: .rect(cornerRadius: 8))
            VStack(alignment: .leading, spacing: 4) {
                Text(task.summary.prefix(1).uppercased() + task.summary.dropFirst())
                ForEach(task.notes, id: \.self) { Text($0) }
            }
            .font(.caption)
            .foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
            if let decisions = item.decisions {
                Label(decisions.isEmpty ? ApprovalCard.outcome(decisions, elsewhere: item.answeredElsewhere) : decisions.contains(true) ? "Sent to \(label)" : "Denied: nothing was sent",
                      systemImage: decisions.contains(true) ? "checkmark.circle" : "xmark.circle")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                HStack(spacing: 8) {
                    Spacer()
                    Button("Send to \(label)") { store.decide([true], on: item.id) }
                    Button("Deny") { store.decide([false], on: item.id) }
                        .keyboardShortcut(.defaultAction)
                }
                .controlSize(.regular)
            }
        }
        .padding(12)
        .background(.orange.opacity(0.10), in: .rect(cornerRadius: 12))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 12), color: .orange, intensity: 0.8)
        .padding(.leading, 32)
    }
}

/// Allow or deny one file: drawn in SwiftUI (compact, and it renders in snapshots).
struct AllowDenySwitch: View {
    @Binding var allowed: Bool

    var body: some View {
        HStack(spacing: 0) {
            segment("Deny", selected: !allowed) { allowed = false }
            segment("Allow", selected: allowed) { allowed = true }
        }
        .padding(2)
        .background(Color.primary.opacity(0.08), in: .capsule)
        .accessibilityElement(children: .contain)
        .accessibilityValue(allowed ? "Allowed" : "Denied")
    }

    private func segment(_ title: String, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.caption.weight(.semibold))
                .padding(.horizontal, 9)
                .padding(.vertical, 3)
                .foregroundStyle(selected ? (title == "Allow" ? Color.white : Color.primary) : Color.secondary)
                .background(selected ? (title == "Allow" ? Color.green : Color.primary.opacity(0.14)) : Color.clear,
                            in: .capsule)
                .contentShape(.capsule)
        }
        .buttonStyle(.plain)
    }
}

/// The files a Developer changed in the vault, each with its diff and its own Allow / Deny. Every
/// file starts at Deny, Return denies them all, and applying the allowed ones takes a click.
struct FileChangesCard: View {
    let item: ChatStore.Item
    let store: ChatStore
    @State private var allowed: [Bool] = []
    @State private var open: Set<Int>

    /// `openAll`: show every diff from the start (snapshots and previews).
    init(item: ChatStore.Item, store: ChatStore, openAll: Bool = false) {
        self.item = item
        self.store = store
        _open = State(initialValue: openAll ? Set(item.actions.indices) : [])
    }

    private var changes: [FileChange] { item.actions.compactMap(FileChange.init) }
    private var engine: String {
        EngineInfo.named(EngineInfo.engineName(item.actions.first?.args?["engine"]?.string))?.label ?? "The Developer"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ReadAloudBadge(item: item, store: store)
                .padding(.bottom, 4)  // gap to the content = the card's 12-point padding
            Label("\(engine) changed \(changes.count == 1 ? "1 file" : "\(changes.count) files"). Allow each one you want in your vault:",
                  systemImage: "doc.badge.gearshape")
                .font(.subheadline.weight(.semibold))
            ForEach(Array(changes.enumerated()), id: \.offset) { i, change in
                row(i, change)
            }
            if let decisions = item.decisions {
                Label(decisions.isEmpty ? ApprovalCard.outcome(decisions, elsewhere: item.answeredElsewhere)
                      : "Allowed \(decisions.filter { $0 }.count) of \(decisions.count)",
                      systemImage: decisions.contains(true) ? "checkmark.circle" : "xmark.circle")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                HStack(spacing: 8) {
                    Button("Allow All") { allowed = Array(repeating: true, count: changes.count) }
                        .disabled(decisions.allSatisfy { $0 })
                    Spacer()
                    Button("Deny All") { store.decide(Array(repeating: false, count: changes.count), on: item.id) }
                        .keyboardShortcut(.defaultAction)  // safety first, as on every approval card
                    Button(applyTitle) { store.decide(decisions, on: item.id) }
                        .disabled(!decisions.contains(true))
                }
                .controlSize(.regular)
            }
        }
        .padding(12)
        .background(.orange.opacity(0.10), in: .rect(cornerRadius: 12))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 12), color: .orange, intensity: 0.8)
        .padding(.leading, 32)
        .onAppear { if allowed.count != changes.count { allowed = Array(repeating: false, count: changes.count) } }
    }

    private var decisions: [Bool] { changes.indices.map { allowed.indices.contains($0) && allowed[$0] } }

    private var applyTitle: String {
        let n = decisions.filter { $0 }.count
        return n == 0 ? "Apply Allowed" : n == decisions.count ? "Apply All" : "Apply \(n) of \(decisions.count)"
    }

    @ViewBuilder
    private func row(_ i: Int, _ change: FileChange) -> some View {
        let decided = item.decisions.flatMap { $0.indices.contains(i) ? $0[i] : nil }
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
                Button {
                    if open.contains(i) { open.remove(i) } else { open.insert(i) }
                } label: {
                    Image(systemName: open.contains(i) ? "chevron.down" : "chevron.right")
                        .font(.caption.weight(.semibold))
                        .frame(width: 12)
                }
                .buttonStyle(.plain)
                .disabled(change.diff.isEmpty)
                .opacity(change.diff.isEmpty ? 0.3 : 1)
                .help(change.diff.isEmpty ? "" : open.contains(i) ? "Hide the changes" : "Show the changes")
                Text(change.verb).font(.caption.weight(.semibold)).foregroundStyle(color(change.kind))
                Text(change.detail).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                Spacer(minLength: 4)
                if let decided {
                    Label(decided ? "Allowed" : "Denied", systemImage: decided ? "checkmark.circle.fill" : "xmark.circle")
                        .font(.caption)
                        .foregroundStyle(decided ? .green : .secondary)
                } else {
                    AllowDenySwitch(allowed: Binding(get: { allowed.indices.contains(i) && allowed[i] },
                                                     set: { if allowed.indices.contains(i) { allowed[i] = $0 } }))
                }
            }
            Text(change.path)  // whole, on its own line: the user decides on exactly this file
                .font(.system(.callout, design: .monospaced))
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.leading, 18)
            if open.contains(i) {
                DiffView(lines: change.diff)
            }
        }
        .padding(.vertical, 2)
    }

    private func color(_ kind: FileChange.Kind) -> Color {
        switch kind {
        case .create, .createFolder: .green
        case .modify: .blue
        case .delete, .deleteFolder: .red
        }
    }
}

/// A unified diff: additions green, removals red, hunk headers quiet.
struct DiffView: View {
    let lines: [String]

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                Text(line.isEmpty ? " " : line)
                    .font(.system(size: 11, design: .monospaced))
                    .foregroundStyle(line.hasPrefix("@@") || line.hasPrefix("…") ? Color.secondary : Color.primary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 6)
                    .background(background(line))
            }
        }
        .textSelection(.enabled)
        .padding(.vertical, 4)
        .background(Color.primary.opacity(0.04), in: .rect(cornerRadius: 6))
        .padding(.leading, 18)
    }

    private func background(_ line: String) -> Color {
        line.hasPrefix("+") ? .green.opacity(0.14) : line.hasPrefix("-") ? .red.opacity(0.14) : .clear
    }
}

/// The composer's waveform while dictating, as ChatGPT draws it: one thin bar per recent mic frame,
/// newest on the right, the rest of the line dotted until speech fills it.
struct DictationWaveform: View {
    let levels: [Float]
    let color: Color

    var body: some View {
        Canvas { context, size in
            let step: CGFloat = 4
            let slots = max(1, Int(size.width / step))
            let recent = levels.suffix(slots)
            let empty = slots - recent.count
            for (slot, level) in (Array(repeating: Float(0), count: empty) + recent).enumerated() {
                // A square root lifts quiet speech; a peak of 0.25 already fills half the height.
                let height = max(2, CGFloat(min(1, max(0, level)).squareRoot()) * size.height)
                let bar = CGRect(x: CGFloat(slot) * step + 1, y: (size.height - height) / 2, width: 2, height: height)
                context.fill(Path(roundedRect: bar, cornerRadius: 1), with: .color(color.opacity(height > 3 ? 0.9 : 0.35)))
            }
        }
        .frame(height: 22)
        .accessibilityHidden(true)
    }
}

struct RoundButton: View {
    let symbol: String
    let enabled: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 12, weight: .bold))
                .frame(width: 26, height: 26)
                .foregroundStyle(.white)
                .background(Circle().fill(enabled ? Color.accentColor : Color.secondary.opacity(0.35)))
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
    }
}

/// The choices for reading a chat aloud, shared by the ⋯ menu and the chats list (chat-read-aloud.md).
/// No "…" at the end of an item (the user, 2026-12-21).
struct ReadAloudChoices: View {
    let read: (ReadAloud.Range) -> Void

    var body: some View {
        Button("Whole Conversation") { read(.whole) }
        Button("From the Middle") { read(.fromMiddle) }
        Button("First 5 Messages") { read(.first(5)) }
        Button("Last 5 Messages") { read(.last(5)) }
    }
}

/// The first row inside a message or card, at its top left: a speaker that reads it aloud (pressed again, stops) and
/// when it was said; older messages have no time (the user, 2026-12-21).
struct ReadAloudBadge: View {
    let item: ChatStore.Item
    let store: ChatStore

    private var readable: Bool { ReadAloud.mayRead(item) && item.speaker != "notice" && store.speech != nil }
    private var reading: Bool { store.speech?.reading == item.id.uuidString && store.speech?.isSpeaking == true }

    var body: some View {
        if readable || item.time != nil {
            HStack(spacing: 4) {
                if readable {
                    Button { store.readItem(item) } label: {
                        Image(systemName: reading ? "stop.fill" : "speaker.wave.2.fill")
                            .font(.system(size: 9, weight: .semibold))
                            .frame(width: 16, height: 16)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(reading ? Color.accentColor : .secondary)
                    .help(reading ? "Stop reading" : "Read this aloud")
                    .accessibilityLabel(reading ? "Stop reading" : "Read this aloud")
                }
                if let time = item.time {
                    Text(ChatTime.label(time))
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .help(ChatTime.full(time))
                }
            }
            .fixedSize()
        }
    }
}
