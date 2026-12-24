import AppKit
import AuraKit
import SwiftUI

/// Voice, appearance, persona and keys. Changes made here are the user acting directly: no approval.
struct SettingsView: View {
    let store: ChatStore
    let audioRouting: AuraAudioRouting?
    @AppStorage(Theme.key) private var theme = Theme.installDefault.rawValue
    @AppStorage(SoftUI.variantKey) private var softUIVariant = SoftUIVariant.installDefault.rawValue
    @AppStorage(Theme.backgroundTransparencyKey) private var backgroundTransparency = Theme.defaultBackgroundTransparency
    @Environment(\.colorScheme) private var systemColorScheme
    @State private var speed = 1.0
    @State private var pitch = 1.0
    @State private var volume = 0.9
    @State private var confirmReset = false

    init(store: ChatStore, audioRouting: AuraAudioRouting? = nil) {
        self.store = store
        self.audioRouting = audioRouting
    }

    var body: some View {
        Form {
            Section("Voice") {
                Toggle("Speak replies", isOn: Binding(
                    get: { store.voice.speak },
                    set: { on in Task { await store.updateVoice(VoicePatch(speak: on)) } }))
                Picker("Voice", selection: Binding(
                    get: { store.voice.voice },
                    set: { id in Task { await store.updateVoice(VoicePatch(voice: id)) } })) {
                    Text("System default").tag(String?.none)
                    ForEach(VoiceGroups(store.voices).sections, id: \.title) { section in
                        Section(section.title) {
                            ForEach(section.voices) { v in Text(VoiceGroups.label(v)).tag(Optional(v.id)) }
                        }
                    }
                }
                slider("Speed", $speed, 0.5...2.0) { VoicePatch(speed: $0) }
                slider("Pitch", $pitch, 0.5...2.0) { VoicePatch(pitch: $0) }
                slider("Volume", $volume, 0.1...1.0) { VoicePatch(volume: $0) }
                HStack {
                    Button("Preview") { store.speech?.preview("Hello, I'm \(store.persona.name). This is how I sound.") }
                    Spacer()
                    Link("Get higher-quality voices…", destination: Self.spokenContentSettings).font(.caption)
                }
            }
            if let audioRouting {
                AudioRoutingSection(routing: audioRouting)
            }
            Section("Appearance") {
                Picker("Theme", selection: $theme) {
                    ForEach(Theme.allCases, id: \.rawValue) { Text($0.label).tag($0.rawValue) }
                }
                .pickerStyle(.segmented)
                if theme == Theme.starfield.rawValue {
                    Picker("Soft UI tone", selection: $softUIVariant) {
                        ForEach(SoftUIVariant.allCases, id: \.rawValue) { variant in
                            Text(variant.label).tag(variant.rawValue)
                        }
                    }
                    .pickerStyle(.segmented)
                    Text("Light keeps the current Soft UI surface; Medium adds contrast; Dark uses a low-light inverted palette.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                LabeledContent("Background transparency") {
                    HStack {
                        Slider(value: $backgroundTransparency, in: 0...1, step: 0.05)
                        Text("\(Int(backgroundTransparency * 100))%")
                            .monospacedDigit()
                            .foregroundStyle(.secondary)
                            .frame(width: 40, alignment: .trailing)
                    }
                }
                Text("Controls the Welcome image and image-backed themes. Clean Glass keeps its native translucency.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                ChatAppearanceSettings()
            }
            UserProfileSection()
            Section("Persona") {
                LabeledContent("Name", value: store.persona.name)
                if !store.persona.tone.isEmpty {
                    LabeledContent("Tone") { Text(store.persona.tone).foregroundStyle(.secondary).lineLimit(3) }
                }
                ForEach(store.persona.constraints, id: \.self) { Label($0, systemImage: "checkmark.circle").font(.callout) }
                if let error = store.persona.error {
                    Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.orange).font(.caption)
                }
                HStack {
                    Text(store.persona.history == 1 ? "1 change so far" : "\(store.persona.history) changes so far")
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Reset to default", role: .destructive) { confirmReset = true }
                }
                Text("Ask \(store.persona.name) to change its tone, brevity or style; you approve each change.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            ModelsSection(store: store)
            DeveloperAccountsSection(store: store)
            WebSitesSection(store: store)
            ConnectionsSection(store: store)
            PermissionsSection(store: store)
            KeysSection(store: store)
        }
        .formStyle(.grouped)
        .frame(width: 430, height: 760)
        .onAppear(perform: syncSliders)
        .task { await store.loadSecrets() }
        .onChange(of: store.voice) { syncSliders() }
        .confirmationDialog("Reset \(store.persona.name)'s persona to the default?", isPresented: $confirmReset) {
            Button("Reset", role: .destructive) { Task { await store.resetPersona() } }
        }
        .background { AuraThemeBackdrop() }
        .environment(\.colorScheme, theme == Theme.starfield.rawValue
                     ? (SoftUIVariant(rawValue: softUIVariant) ?? .light).colorScheme
                     : systemColorScheme)
    }

    static let spokenContentSettings = URL(string: "x-apple.systempreferences:com.apple.preference.universalaccess?SpokenContent")!

    private func syncSliders() {
        speed = store.voice.speed
        pitch = store.voice.pitch
        volume = store.voice.volume
    }

    /// Sends one update when the user lets go, not one per pixel of drag.
    private func slider(_ title: String, _ value: Binding<Double>, _ range: ClosedRange<Double>,
                        patch: @escaping (Double) -> VoicePatch) -> some View {
        LabeledContent(title) {
            Slider(value: value, in: range) { editing in
                if !editing { Task { await store.updateVoice(patch(value.wrappedValue)) } }
            }
        }
    }
}

/// Aura-scoped device selection. The input picker is live for Whisper; output selection is kept
/// as a local preference for Aura playback and never changes macOS's system-wide default output.
private struct AudioRoutingSection: View {
    let routing: AuraAudioRouting
    @State private var requestingAccess = false

    private var inputSelection: Binding<String> {
        Binding(
            get: { routing.preferredInputUID ?? "" },
            set: { routing.selectInput(uid: $0.isEmpty ? nil : $0) }
        )
    }

    private var outputSelection: Binding<String> {
        Binding(
            get: { routing.preferredOutputUID ?? "" },
            set: { routing.selectOutput(uid: $0.isEmpty ? nil : $0) }
        )
    }

    var body: some View {
        Section("Aura Audio") {
            LabeledContent("Microphone access") {
                HStack(spacing: 8) {
                    Label(routing.microphonePermission.label,
                          systemImage: routing.microphonePermission.symbol)
                        .foregroundStyle(routing.microphonePermission == .denied ? .orange : .secondary)
                    if routing.microphonePermission != .granted {
                        Button("Request Access") {
                            requestMicrophoneAccess()
                        }
                        .disabled(requestingAccess)
                    }
                }
            }
            Picker("Input for Whisper", selection: inputSelection) {
                Text("Automatic").tag("")
                ForEach(routing.inputDevices) { device in
                    Text(device.name).tag(device.uid)
                }
            }
            LabeledContent("Active input") {
                Text(routing.activeInputDevice?.name ?? "Unavailable")
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Text(routing.inputStatus)
                .font(.caption)
                .foregroundStyle(routing.inputDevices.isEmpty || routing.microphonePermission == .denied
                                  ? .orange : .secondary)
            Picker("Preferred output", selection: outputSelection) {
                Text("Automatic").tag("")
                ForEach(routing.outputDevices) { device in
                    Text(device.name).tag(device.uid)
                }
            }
            Text("Aura remembers this preference without changing macOS's system-wide output.")
                .font(.caption)
                .foregroundStyle(.secondary)
            if routing.inputDevices.isEmpty || routing.outputDevices.isEmpty {
                Button("Refresh devices") { routing.refresh() }
                    .font(.caption)
            }
        }
        .task { routing.startMonitoring() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            routing.refresh()
        }
    }

    private static let microphoneSettingsURL = URL(
        string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"
    )!

    private func requestMicrophoneAccess() {
        guard !requestingAccess else { return }
        requestingAccess = true
        Task { @MainActor in
            defer { requestingAccess = false }
            switch routing.microphonePermission {
            case .unknown:
                _ = await routing.requestMicrophonePermission()
                routing.refresh()
            case .denied:
                NSWorkspace.shared.open(Self.microphoneSettingsURL)
                routing.refresh()
            case .granted:
                routing.refresh()
            }
        }
    }
}

/// The coding harnesses deliberately use the user's own Claude and ChatGPT sign-ins, not the
/// Anthropic cloud-chat key or a selectable cloud model. A check sends only a fixed prompt to an
/// empty read-only container, so it is safe to run before asking either one to change files.
struct DeveloperAccountsSection: View {
    let store: ChatStore
    @State private var checking: String?
    @State private var error: String?

    private var engines: [EngineInfo] { store.developerInfo?.engines ?? EngineInfo.known }

    var body: some View {
        Section("Claude Code & Codex") {
            Text("Coding requests use your connected Claude Code or Codex account in Aura’s isolated Developer container. Cloud chat models, including unavailable ones such as Fable, are not used here.")
                .font(.caption).foregroundStyle(.secondary)
            ForEach(engines) { engine in
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text(engine.label).font(.body.weight(.medium))
                        Spacer()
                        Button(checking == engine.name ? "Checking…" : "Check account") { check(engine) }
                            .disabled(checking != nil || engine.problem != nil)
                    }
                    Text(engine.plan).font(.caption).foregroundStyle(.secondary)
                    if let problem = engine.problem {
                        Text(problem).font(.caption).foregroundStyle(.orange)
                    } else if let message = engine.checkMessage {
                        Label(message, systemImage: engine.checkState == "verified" ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                            .font(.caption).foregroundStyle(engine.checkState == "verified" ? .green : .orange)
                    } else {
                        Text("Configured; run Check account to verify current plan access.").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            if let error { Label(error, systemImage: "xmark.octagon").font(.caption).foregroundStyle(.red) }
        }
    }

    private func check(_ engine: EngineInfo) {
        checking = engine.name
        error = nil
        Task {
            error = await store.checkDeveloper(engine.name)
            checking = nil
        }
    }
}

/// The Web Reader's approved sites (2026-12-03): Aura, Neo and Trinity read pages only from these.
/// Removing one means the next read from it asks again. Changes here are the user acting directly.
struct WebSitesSection: View {
    let store: ChatStore
    @State private var hosts: [String]?
    @State private var error: String?

    var body: some View {
        Section("Web sites") {
            Text("Aura's Web Reader (Firecrawl Local, in a sandbox) reads pages only from sites you've allowed. The first read from a new site asks you.")
                .font(.caption).foregroundStyle(.secondary)
            if let hosts {
                if hosts.isEmpty {
                    Text("No sites allowed yet.").foregroundStyle(.secondary)
                }
                ForEach(hosts, id: \.self) { host in
                    HStack {
                        Text(host).font(.body.monospaced())
                        Spacer()
                        Button("Remove") { remove(host) }
                    }
                }
            } else {
                Text(store.transport == nil ? "Aura is offline." : "Loading…").foregroundStyle(.secondary)
            }
            if let error { Label(error, systemImage: "xmark.octagon").font(.caption).foregroundStyle(.red) }
        }
        .task { await load() }
    }

    private func load() async {
        guard let transport = store.transport else { return }
        do { hosts = try await transport.webSites().hosts } catch { self.error = FriendlyMessage.describe(error) }
    }

    private func remove(_ host: String) {
        Task {
            guard let transport = store.transport else { return }
            do { try await transport.removeSite(host); await load() } catch { self.error = FriendlyMessage.describe(error) }
        }
    }
}

/// The user's identity is local application preference, independent of Aura's editable persona.
struct UserProfileSection: View {
    @AppStorage(UserProfile.nameKey) private var name = ""
    @AppStorage(UserProfile.avatarPathKey) private var avatarPath = ""
    @AppStorage(UserProfile.backgroundPathKey) private var backgroundPath = ""
    @AppStorage(Theme.key) private var theme = Theme.installDefault.rawValue
    @State private var error: String?

    var body: some View {
        Section("Your Profile") {
            HStack(spacing: 10) {
                UserAvatarView(size: 44)
                TextField("Display name", text: $name, prompt: Text("Your name"))
                    .onChange(of: name) { _, value in if value.count > 80 { name = String(value.prefix(80)) } }
            }
            Text("This name and avatar identify you locally in Aura. They are not sent to a model or stored in Aura_Vault.")
                .font(.caption).foregroundStyle(.secondary)
            HStack {
                Button("Choose Avatar…") { choose("avatar") }
                if !avatarPath.isEmpty { Button("Remove", role: .destructive) { avatarPath = "" } }
            }
            HStack {
                Button("Choose Background…") { choose("background") }
                if !backgroundPath.isEmpty { Button("Remove", role: .destructive) { backgroundPath = ""; if theme == Theme.custom.rawValue { theme = Theme.installDefault.rawValue } } }
            }
            Text("Images are copied to Aura’s local Application Support folder (20 MB maximum). Custom backgrounds receive a dark contrast overlay.")
                .font(.caption).foregroundStyle(.secondary)
            if let error { Label(error, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.orange) }
        }
    }

    private func choose(_ kind: String) {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.image]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        do {
            let path = try UserProfile.importImage(url, named: kind)
            if kind == "avatar" { avatarPath = path } else { backgroundPath = path; theme = Theme.custom.rawValue }
            error = nil
        } catch { self.error = error.localizedDescription }
    }
}

/// Settings → Models. Choices are stored by role; keys remain in the Keychain and never appear here.
struct ModelsSection: View {
    let store: ChatStore
    @Environment(\.openModels) private var openModels

    var body: some View {
        Section("Models") {
            if let catalog = store.modelCatalog {
                // docs/models-window.md: every model setting is in the Models window now.
                HStack {
                    Label("Model roles, local and cloud models (the Anthropic key included) and Sleep Mode are in the Models window.",
                          systemImage: "arrow.triangle.branch")
                        .font(.callout)
                    Spacer()
                    Button("Open Models…") { openModels(.roles) }
                }
                if let problem = catalog.startupModelProblem {
                    Label(problem, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.orange)
                }
            } else {
                Text(store.transport == nil ? "Aura is offline." : "Loading model settings…").foregroundStyle(.secondary)
            }
        }
    }
}

/// The chat's font, text size and bubble colors, with a live preview.
struct ChatAppearanceSettings: View {
    @AppStorage(ChatAppearance.sizeKey) private var fontSize = ChatAppearance.defaultSize
    @AppStorage(ChatAppearance.styleKey) private var fontStyle = ChatAppearance.defaultFontStyle.rawValue
    @AppStorage(ChatAppearance.userBubbleKey) private var userBubble = ChatAppearance.defaultUserBubble
    @AppStorage(ChatAppearance.auraBubbleKey) private var auraBubble = ChatAppearance.defaultAura
    @AppStorage(ChatAppearance.neoBubbleKey) private var neoBubble = ChatAppearance.defaultNeoBubble
    @AppStorage(ChatAppearance.neoBubbleTransparencyKey) private var neoBubbleTransparency = ChatAppearance.defaultNeoBubbleTransparency
    @AppStorage(ChatAppearance.neoLeadBubbleKey) private var neoLeadBubble = ChatAppearance.defaultNeoLeadBubble
    @AppStorage(ChatAppearance.neoLeadTextKey) private var neoLeadText = ChatAppearance.defaultNeoLeadText
    @AppStorage(ChatAppearance.neoLeadBubbleTransparencyKey) private var neoLeadTransparency = ChatAppearance.defaultNeoLeadBubbleTransparency
    @AppStorage(ChatAppearance.userTextKey) private var userText = ChatAppearance.defaultUserText
    @AppStorage(ChatAppearance.auraTextKey) private var auraText = ChatAppearance.defaultAuraText
    @AppStorage(ChatAppearance.bubbleTransparencyKey) private var bubbleTransparency = ChatAppearance.defaultBubbleTransparency
    @AppStorage(ChatAppearance.textTransparencyKey) private var textTransparency = ChatAppearance.defaultTextTransparency
    @AppStorage(ChatAppearance.textPaddingKey) private var textPadding = ChatAppearance.defaultTextPadding
    @AppStorage(ChatAppearance.avatarSizeKey) private var avatarSize = ChatAppearance.defaultAvatarSize
    @AppStorage(ChatAppearance.userBubbleBorderKey) private var userBubbleBorder = ChatAppearance.defaultUserBubbleBorder
    @AppStorage(ChatAppearance.auraBubbleBorderKey) private var auraBubbleBorder = ChatAppearance.defaultAuraBubbleBorder
    @AppStorage(ChatAppearance.userBubbleBorderTransparencyKey) private var userBubbleBorderTransparency = ChatAppearance.defaultUserBubbleBorderTransparency
    @AppStorage(ChatAppearance.auraBubbleBorderTransparencyKey) private var auraBubbleBorderTransparency = ChatAppearance.defaultAuraBubbleBorderTransparency

    private var text: ChatTextStyle { ChatAppearance.textStyle(size: fontSize, style: fontStyle) }
    private var colors: BubbleColors {
        ChatAppearance.bubbles(user: userBubble, aura: auraBubble, userText: userText, auraText: auraText,
                               bubbleTransparency: bubbleTransparency, textTransparency: textTransparency,
                               userBorder: userBubbleBorder, auraBorder: auraBubbleBorder,
                               userBubbleBorderTransparency: userBubbleBorderTransparency,
                               auraBubbleBorderTransparency: auraBubbleBorderTransparency)
    }

    var body: some View {
        Picker("Font", selection: $fontStyle) {
            ForEach(ChatFontStyle.allCases, id: \.rawValue) { style in
                Text(style.label).font(style.font(size: 13, weight: .regular)).tag(style.rawValue)
            }
        }
        LabeledContent("Text size") {
            HStack {
                Slider(value: $fontSize, in: ChatAppearance.sizes, step: 1)
                Text("\(Int(fontSize)) pt").monospacedDigit().foregroundStyle(.secondary).frame(width: 40, alignment: .trailing)
            }
        }
        LabeledContent("Message text padding") {
            HStack {
                Slider(value: $textPadding, in: ChatAppearance.textPaddings, step: 1)
                Text("\(Int(textPadding)) pt").monospacedDigit().foregroundStyle(.secondary).frame(width: 40, alignment: .trailing)
            }
        }
        BubbleColorRow(title: "Your bubbles", hex: $userBubble)
        BubbleColorRow(title: "Aura's bubbles", hex: $auraBubble)
        BubbleColorRow(title: "Your text color", hex: $userText)
        BubbleColorRow(title: "Aura's text color", hex: $auraText)
        BubbleColorRow(title: "\(DisplayNames.agent(.neo))'s bubbles", hex: $neoLeadBubble)
        BubbleColorRow(title: "\(DisplayNames.agent(.neo))'s text color", hex: $neoLeadText)
        if !neoLeadText.isEmpty {
            HStack {
                Spacer()
                Button("Automatic text color") { neoLeadText = "" }
                    .help("Black or white, whichever reads on \(DisplayNames.agent(.neo))'s bubble")
            }
        }
        LabeledContent("\(DisplayNames.agent(.neo))'s bubble transparency") {
            HStack {
                Slider(value: $neoLeadTransparency, in: 0...1, step: 0.05)
                Text("\(Int(neoLeadTransparency * 100))%").monospacedDigit().frame(width: 34, alignment: .trailing)
            }
        }
        .help("\(DisplayNames.agent(.neo))'s own message card, in ChatView and the HOL Terminal.")
        Picker("\(DisplayNames.agent(.neo))'s crew bubbles", selection: $neoBubble) {
            ForEach(ChatAppearance.neoBubbleSwatches, id: \.name) { swatch in
                Text(swatch.name).tag(swatch.hex)
            }
        }
        .pickerStyle(.menu)
        .help("Change only the fills of the crew's cards in ChatView. The HOL Terminal keeps its own green styling.")
        LabeledContent("\(DisplayNames.agent(.neo))'s crew bubble transparency") {
            HStack {
                Slider(value: $neoBubbleTransparency, in: 0...1, step: 0.05)
                Text("\(Int(neoBubbleTransparency * 100))%")
                    .monospacedDigit()
                    .frame(width: 34, alignment: .trailing)
            }
        }
        .help("Controls the background transparency of the crew's bubbles in ChatView.")
        LabeledContent("Bubble transparency") {
            HStack { Slider(value: $bubbleTransparency, in: 0...1, step: 0.05); Text("\(Int(bubbleTransparency * 100))%").frame(width: 34, alignment: .trailing) }
        }
        LabeledContent("Text transparency") {
            HStack { Slider(value: $textTransparency, in: 0...1, step: 0.05); Text("\(Int(textTransparency * 100))%").frame(width: 34, alignment: .trailing) }
        }
        Picker("Chat avatar size", selection: $avatarSize) {
            Text("Small").tag("small")
            Text("Medium").tag("medium")
            Text("Large").tag("large")
        }
        BubblePreview(text: text, colors: colors)
        HStack {
            Spacer()
            Button("Reset Chat Appearance") {
                fontSize = ChatAppearance.defaultSize
                fontStyle = ChatAppearance.defaultFontStyle.rawValue
                userBubble = ChatAppearance.defaultUserBubble
                auraBubble = ChatAppearance.defaultAura
                neoBubble = ChatAppearance.defaultNeoBubble
                neoBubbleTransparency = ChatAppearance.defaultNeoBubbleTransparency
                neoLeadBubble = ChatAppearance.defaultNeoLeadBubble
                neoLeadText = ChatAppearance.defaultNeoLeadText
                neoLeadTransparency = ChatAppearance.defaultNeoLeadBubbleTransparency
                userText = ChatAppearance.defaultUserText
                auraText = ChatAppearance.defaultAuraText
                bubbleTransparency = ChatAppearance.defaultBubbleTransparency
                textTransparency = ChatAppearance.defaultTextTransparency
                textPadding = ChatAppearance.defaultTextPadding
                avatarSize = ChatAppearance.defaultAvatarSize
                userBubbleBorder = ChatAppearance.defaultUserBubbleBorder
                auraBubbleBorder = ChatAppearance.defaultAuraBubbleBorder
                userBubbleBorderTransparency = ChatAppearance.defaultUserBubbleBorderTransparency
                auraBubbleBorderTransparency = ChatAppearance.defaultAuraBubbleBorderTransparency
            }
            .controlSize(.small)
        }
    }
}

struct TransparencyRow: View {
    let title: String
    @Binding var value: Double

    var body: some View {
        LabeledContent(title) {
            HStack {
                Slider(value: $value, in: 0...1, step: 0.05)
                Text("\(Int(value * 100))%").monospacedDigit().frame(width: 34, alignment: .trailing)
            }
        }
    }
}

/// Preset swatches (they work without leaving the popover), plus the system color picker.
struct BubbleColorRow: View {
    let title: String
    @Binding var hex: String

    var body: some View {
        LabeledContent(title) {
            HStack(spacing: 5) {
                ForEach(ChatAppearance.swatches, id: \.name) { swatch in
                    Button { hex = swatch.hex } label: {
                        Circle()
                            .fill(ChatAppearance.color(hex: swatch.hex) ?? .accentColor)
                            .frame(width: 16, height: 16)
                            .overlay(Circle().strokeBorder(.primary.opacity(hex == swatch.hex ? 0.9 : 0), lineWidth: 2).padding(-3))
                    }
                    .buttonStyle(.plain)
                    .help(swatch.name)
                }
                ColorPicker(title, selection: Binding(
                    get: { ChatAppearance.color(hex: hex) ?? .accentColor },
                    set: { hex = ChatAppearance.hex($0) }), supportsOpacity: false)
                    .labelsHidden()
                    .help("Any color")
            }
        }
    }
}

/// How the chat will look.
struct BubblePreview: View {
    let text: ChatTextStyle
    let colors: BubbleColors
    @AppStorage(ChatAppearance.textPaddingKey) private var textPadding = ChatAppearance.defaultTextPadding
    @AppStorage(ChatAppearance.avatarSizeKey) private var avatarSize = ChatAppearance.defaultAvatarSize

    private var avatarDiameter: CGFloat { ChatAppearance.avatarSize(avatarSize) }

    var body: some View {
        VStack(spacing: 6) {
            HStack {
                Spacer(minLength: 40)
                Circle().fill(.secondary.opacity(0.25)).frame(width: avatarDiameter, height: avatarDiameter)
                Text("Hi Aura, can you summarise my notes?")
                    .font(text.font())
                    .padding(.horizontal, ChatAppearance.textPadding(textPadding))
                    .padding(.vertical, ChatAppearance.verticalTextPadding(textPadding))
                    .foregroundStyle(colors.userText)
                    .background(colors.userBackground, in: .rect(cornerRadius: 14))
            }
            HStack {
                Circle().fill(.secondary.opacity(0.25)).frame(width: avatarDiameter, height: avatarDiameter)
                Text("Of course. Your notes cover **three** things:")
                    .font(text.font())
                    .padding(.horizontal, ChatAppearance.textPadding(textPadding))
                    .padding(.vertical, ChatAppearance.verticalTextPadding(textPadding))
                    .foregroundStyle(colors.auraText)
                    .background(colors.auraBackground, in: .rect(cornerRadius: 14))
                Spacer(minLength: 40)
            }
        }
        .padding(.vertical, 4)
    }
}

/// Settings → Keys. A key goes from this field to the local Aura Server, which stores it in the
/// macOS Keychain; it is never shown again (only a masked hint), and never written to a file, a
/// log or the chat.
struct KeysSection: View {
    let store: ChatStore

    var body: some View {
        Section {
            // The Anthropic API key is on the Models window's Cloud page (Aura's ruling, 2026-11-27).
            ForEach(store.secrets.filter { !CloudModelsPage.keys.contains($0.name) }) { KeyRow(secret: $0, store: store) }
            if store.secrets.isEmpty {
                Text(store.transport == nil ? "Aura is offline." : "Loading…").foregroundStyle(.secondary)
            }
        } header: {
            Text("Keys")
        } footer: {
            Text("Stored in this Mac's Keychain, never in a file, a log or the chat.")
                .font(.caption).foregroundStyle(.secondary)
        }
    }
}

struct KeyRow: View {
    let secret: SecretInfo
    let store: ChatStore
    @State private var entering = false
    @State private var value = ""
    @State private var error: String?
    @State private var saving = false
    @State private var confirmRemove = false
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                VStack(alignment: .leading, spacing: 1) {
                    Text(secret.label)
                    Text(secret.purpose).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if !entering {
                    Text(secret.hint ?? "Not set").font(.callout.monospaced())
                        .foregroundStyle(secret.set ? Color.primary : Color.secondary)
                }
            }
            if entering {
                SecureField(secret.placeholder, text: $value)
                    .textFieldStyle(.roundedBorder)
                    .focused($focused)
                    .onSubmit(save)
                if let error {
                    Label(error, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.orange)
                }
                HStack {
                    if let source = secret.source { Link("Get a key…", destination: source).font(.caption) }
                    Spacer()
                    Button("Cancel") { reset() }
                    Button("Save to Keychain", action: save).disabled(value.isEmpty || saving)
                }
                .controlSize(.small)
            } else {
                HStack {
                    if let source = secret.source, !secret.set { Link("Get a key…", destination: source).font(.caption) }
                    Spacer()
                    if secret.set {
                        Button("Remove", role: .destructive) { confirmRemove = true }
                    }
                    if !secret.isRetired {
                        Button(secret.set ? "Replace…" : "Add…") { entering = true; focused = true }
                    }
                }
                .controlSize(.small)
            }
        }
        .confirmationDialog("Remove the \(secret.label) from the Keychain?", isPresented: $confirmRemove) {
            Button("Remove", role: .destructive) { Task { await store.removeSecret(secret.name) } }
        }
    }

    private func save() {
        guard !value.isEmpty, !saving else { return }
        saving = true
        Task {
            error = await store.saveSecret(secret.name, value: value)
            saving = false
            if error == nil { reset() }
        }
    }

    private func reset() {
        value = ""  // the key doesn't linger in the view
        error = nil
        entering = false
    }
}

/// Voices worth showing: best quality first, the user's languages, no novelty voices.
struct VoiceGroups {
    struct Group { let title: String; let voices: [VoiceInfo] }
    let sections: [Group]

    init(_ catalog: [VoiceInfo], languages: [String] = Locale.preferredLanguages) {
        let usable = catalog.filter { !$0.novelty }
        let mine = Set(languages.compactMap { $0.split(separator: "-").first.map(String.init) })
        let aura = usable.filter { $0.quality == "neural" }  // the server's curated order
        let recommended = usable.filter { ["premium", "enhanced"].contains($0.quality) }.sorted(by: Self.order)
        let local = usable.filter { $0.quality == "default" && mine.contains(String($0.language.prefix(2))) }
            .sorted(by: Self.order)
        sections = [
            Group(title: "Aura voices", voices: aura),
            Group(title: "macOS: recommended", voices: recommended),
            Group(title: "macOS: more voices", voices: local),
        ].filter { !$0.voices.isEmpty }
    }

    static func label(_ v: VoiceInfo) -> String {
        let quality = ["default", "neural"].contains(v.quality) ? "" : " (\(v.quality.capitalized))"
        return "\(v.name)\(quality) · \(v.language)"
    }

    private static func order(_ a: VoiceInfo, _ b: VoiceInfo) -> Bool {
        let rank = ["premium": 0, "enhanced": 1, "default": 2]
        return (rank[a.quality] ?? 3, a.language, a.name) < (rank[b.quality] ?? 3, b.language, b.name)
    }
}
