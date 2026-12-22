import AuraKit
import SwiftUI

/// The Models window's Model settings page (step 6 of docs/models-window.md; docs/model-settings.md):
/// pick any model Aura knows and set its own values. A blank field isn't sent, so the model's own
/// default applies. A setting its provider doesn't accept is greyed out with a short note (Aura's
/// revision). Use recommended fills in the model's recommended values; nothing changes until Save.
struct ModelSettingsPage: View {
    let store: ChatStore
    let catalog: ModelCatalog
    let navigation: ModelsNavigation
    @State private var selected = ""  // "provider|model"
    @State private var info: ModelSettingsInfo?
    @State private var draft: [String: String] = [:]
    @State private var saving = false
    @State private var message: String?
    @State private var failed = false
    @State private var loadError: String?
    @State private var deleting = false
    @State private var confirmDelete = false
    @State private var hiddenModels: Set<String> = []

    /// `initial`: a model's settings to start from (snapshot tests; the app loads them).
    init(store: ChatStore, catalog: ModelCatalog, navigation: ModelsNavigation, initial: ModelSettingsInfo? = nil) {
        self.store = store
        self.catalog = catalog
        self.navigation = navigation
        _info = State(initialValue: initial)
        _draft = State(initialValue: Self.texts(initial?.saved ?? [:]))
        _selected = State(initialValue: initial.map { "\($0.provider)|\($0.model)" } ?? "")
    }

    /// The settings, in the order shown: (name, label, what it does, whole number).
    static let fields: [(name: String, label: String, help: String, integer: Bool)] = [
        ("temperature", "Temperature", "How varied replies are. Lower is steadier.", false),
        ("top_p", "Top P", "Keeps the most likely words up to this share.", false),
        ("top_k", "Top K", "Considers only this many likely words.", true),
        ("min_p", "Min P", "Drops words far less likely than the best one.", false),
        ("presence_penalty", "Presence penalty", "Nudges toward new topics.", false),
        ("repeat_penalty", "Repeat penalty", "Discourages repeating itself.", false),
        ("effort", "Thinking effort", "How much the model reasons before answering.", false),
        ("context_budget", "Local context budget", "Tokens of conversation Aura keeps before summarizing for local models.", true),
        ("max_reply_tokens", "Reply length", "The longest reply, in tokens.", true),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            ModelsCard("Model", symbol: "cube") {
                Picker("Model", selection: $selected) {
                    ForEach(Self.groups(catalog, excluding: hiddenModels), id: \.provider) { group in
                        Section(group.title) {
                            ForEach(group.models, id: \.self) { Text($0).tag("\(group.provider)|\($0)") }
                        }
                    }
                }
                .labelsHidden()
                Text("Settings belong to a model, so every role that uses it shares them. A blank field uses the value shown under it: the recommended value, Aura's default, or the model's own.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            if let info {
                ModelsCard("Settings", symbol: "slider.horizontal.3") {
                    ForEach(Self.fields, id: \.name) { field in
                        SettingRow(field: field, info: info, text: binding(field.name))
                    }
                }
                HStack {
                    Button(saving ? "Saving…" : "Save") { save(parsed()) }
                        .keyboardShortcut(.defaultAction)
                        .disabled(saving)
                    if !info.recommended.isEmpty {
                        Button("Use recommended") { draft = Self.texts(info.recommended) }
                            .disabled(saving)
                            .help("Fills in this model's recommended values; nothing changes until you save.")
                    }
                    // Aura's review: say what Reset brings back (recommended values, or the model's own defaults).
                    Button(info.recommended.isEmpty ? "Reset to defaults" : "Reset to recommended") { save([:]) }
                        .disabled(saving || info.saved.isEmpty)
                        .help(info.recommended.isEmpty ? "Forgets these settings: the model's own defaults apply."
                              : "Forgets these settings: the recommended values apply again.")
                    Button("Delete model", role: .destructive) { confirmDelete = true }
                        .disabled(saving || deleting || !canDelete)
                        .help("Permanently removes this selected local model from its provider.")
                    Spacer()
                    if let message {
                        Label(message, systemImage: failed ? "exclamationmark.triangle" : "checkmark.circle")
                            .font(.caption).foregroundStyle(failed ? Color.orange : .green)
                    }
                }
            } else if let loadError {
                HStack {
                    WarningLabel(loadError)
                    Button("Retry") { Task { await load() } }.controlSize(.small)
                }
            } else {
                Text(store.transport == nil ? "Aura is offline." : "Loading this model's settings…").foregroundStyle(.secondary)
            }
            if info == nil, let message {
                Label(message, systemImage: failed ? "exclamationmark.triangle" : "checkmark.circle")
                    .font(.caption).foregroundStyle(failed ? Color.orange : .green)
            }
            DeveloperModelsCard(store: store)
        }
        .confirmationDialog("Delete this local model?", isPresented: $confirmDelete, titleVisibility: .visible) {
            if let choice {
                Button("Delete \(choice.model)", role: .destructive) { delete(choice) }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            if let choice {
                Text("This permanently removes \(choice.model) from \(ModelProviders.name(choice.provider)). Any roles still pointing to it will need another model.")
            }
        }
        .onAppear {
            if selected.isEmpty { selected = Self.firstTag(in: catalog) ?? "" }
            takeRequestedModel()
            reconcileSelection()
        }
        .onChange(of: navigation.settingsModel) { _, _ in takeRequestedModel() }
        .onChange(of: catalog) { _, _ in reconcileSelection() }
        .task(id: selected) {
            if info.map({ Self.tag(ModelChoice(provider: $0.provider, model: $0.model)) }) != selected { await load() }
        }
    }

    private var choice: ModelChoice? {
        let parts = selected.split(separator: "|", maxSplits: 1).map(String.init)
        return parts.count == 2 ? ModelChoice(provider: parts[0], model: parts[1]) : nil
    }

    /// The chat box asked for a model: show it, and clear the request so the same one can be asked again.
    private func takeRequestedModel() {
        guard let model = navigation.settingsModel else { return }
        let requested = Self.tag(model)
        selected = Self.groups(catalog).contains { group in group.models.contains { "\(group.provider)|\($0)" == requested } }
            ? requested : (Self.firstTag(in: catalog) ?? "")
        navigation.settingsModel = nil
    }

    private func reconcileSelection() {
        let available = Set(Self.groups(catalog).flatMap { group in group.models.map { "\(group.provider)|\($0)" } })
        guard !selected.isEmpty, !available.contains(selected) else { return }
        info = nil
        draft = [:]
        selected = Self.firstTag(in: catalog) ?? ""
    }

    private func binding(_ name: String) -> Binding<String> {
        Binding(get: { draft[name] ?? "" }, set: { draft[name] = $0 })
    }

    private func load() async {
        guard let choice else { return }
        message = nil
        loadError = nil
        switch await store.modelSettings(choice) {
        case let .success(loaded):
            guard Self.tag(choice) == selected else { return }  // another model was picked meanwhile
            info = loaded
            draft = Self.texts(loaded.saved)
        case let .failure(error):
            info = nil
            loadError = error.message
        }
    }

    /// The draft as values to send: blank fields left out; numbers as numbers (the server checks ranges).
    private func parsed() -> [String: JSONValue] {
        var out: [String: JSONValue] = [:]
        for (name, text) in draft {
            let value = text.trimmingCharacters(in: .whitespaces)
            guard !value.isEmpty, info?.accepted.contains(name) == true else { continue }
            out[name] = name == "effort" ? .string(value) : Double(value).map(JSONValue.number) ?? .string(value)
        }
        return out
    }

    private func save(_ values: [String: JSONValue]) {
        guard let choice else { return }
        saving = true
        Task {
            switch await store.saveModelSettings(choice, values) {
            case let .success(saved):
                // Another model may have been picked while this saved: show this one only if it's still the one shown.
                if Self.tag(ModelChoice(provider: saved.provider, model: saved.model)) == selected {
                    info = saved
                    draft = Self.texts(saved.saved)
                }
                (message, failed) = (!values.isEmpty ? "Saved." : saved.recommended.isEmpty ? "Back to defaults." : "Back to recommended values.", false)
            case let .failure(error):
                (message, failed) = (error.message, true)
            }
            saving = false
        }
    }

    private var canDelete: Bool {
        choice?.provider == "ollama" || choice?.provider == "llamacpp" || choice?.provider == "mlx" || choice?.provider == "omlx"
    }

    private func delete(_ choice: ModelChoice) {
        deleting = true
        message = nil
        loadError = nil
        Task {
            if let error = await store.deleteLocalModel(choice) {
                (message, failed) = (error, true)
            } else {
                hiddenModels.insert(Self.tag(choice))
                if let next = Self.groups(catalog, excluding: hiddenModels).first,
                   let model = next.models.first {
                    selected = "\(next.provider)|\(model)"
                } else {
                    selected = ""
                }
                info = nil
                draft = [:]
                (message, failed) = ("Deleted \(choice.model).", false)
            }
            deleting = false
        }
    }

    static func tag(_ choice: ModelChoice?) -> String {
        choice.map { "\($0.provider)|\($0.model)" } ?? ""
    }

    private static func firstTag(in catalog: ModelCatalog) -> String? {
        groups(catalog).first.flatMap { group in group.models.first.map { "\(group.provider)|\($0)" } }
    }

    static func texts(_ values: [String: JSONValue]) -> [String: String] {
        values.compactMapValues { value in
            switch value {
            case let .string(text): text
            case let .number(n): n.rounded() == n && abs(n) < 1e9 ? String(Int(n)) : String(n)
            default: nil
            }
        }
    }

    /// Every model currently reported by its provider. Saved role names are intentionally not
    /// merged here: a deleted local model must disappear from this picker immediately.
    static func groups(_ catalog: ModelCatalog, excluding hidden: Set<String> = []) -> [(provider: String, title: String, models: [String])] {
        ModelProviders.all.compactMap { provider, title in
            let models = Set(catalog.models(for: provider))
                .filter { !hidden.contains("\(provider)|\($0)") }
            return models.isEmpty ? nil : (provider, title, models.sorted())
        }
    }
}

/// One setting: its name and what it does, its range, and the field (or, for effort, a menu).
/// Greyed out, with a note, when the model's provider doesn't accept it.
struct SettingRow: View {
    let field: (name: String, label: String, help: String, integer: Bool)
    let info: ModelSettingsInfo
    @Binding var text: String

    private var accepted: Bool { info.accepted.contains(field.name) }

    private var placeholder: String {
        if let value = info.inEffect?[field.name]?.value ?? info.effective[field.name] {
            return ModelSettingsPage.texts([field.name: value]).values.first ?? "Default"
        }
        return "Default"
    }

    /// Where the value in effect comes from, in a few words ("0.7 · recommended"); nil from an older server.
    var inEffectNote: String? {
        guard let shown = info.inEffect?[field.name] else { return nil }
        let value = shown.value.flatMap { ModelSettingsPage.texts([field.name: $0]).values.first }
        let source = switch shown.source {
        case "task": "for this task (model advice)"
        case "saved": "saved by you"
        case "recommended": "recommended for this model"
        case "aura": "Aura's default"
        case "runtime": "the window the server allocated"
        case "profile": "the window last seen for this model"
        case "cap": "your limit"
        case "fallback": "a safe guess until the model loads"
        default: value == nil ? "not sent: the model's own default" : "the model's own default, not sent"
        }
        return value.map { "In effect: \($0) · \(source)" } ?? "In effect: \(source)"
    }

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text(field.label).font(.callout.weight(.medium))
                Text(accepted ? field.help : "Not accepted by \(ModelProviders.name(info.provider)) models.")
                    .font(.caption).foregroundStyle(.secondary)
                if accepted, let inEffectNote {
                    Text(inEffectNote).font(.caption2).foregroundStyle(.tertiary)
                }
            }
            Spacer()
            if let range = info.ranges[field.name], accepted {
                Text("\(Self.number(range[0]))–\(Self.number(range[1]))").font(.caption2).monospacedDigit().foregroundStyle(.tertiary)
            }
            if field.name == "effort" {
                Picker(field.label, selection: $text) {
                    Text("Default").tag("")
                    ForEach(info.efforts, id: \.self) { Text($0.capitalized).tag($0) }
                }
                .labelsHidden()
                .frame(width: 120)
            } else {
                TextField(placeholder, text: $text)
                    .textFieldStyle(.roundedBorder)
                    .multilineTextAlignment(.trailing)
                    .frame(width: 110)
            }
        }
        .disabled(!accepted)
        .opacity(accepted ? 1 : 0.45)
    }

    static func number(_ n: Double) -> String {
        n.rounded() == n ? n.formatted(.number.grouping(.automatic)) : String(n)
    }
}

/// The model and thinking effort Claude Code and Codex run on when the chat box's </> starts or continues
/// a session, and for the jobs Aura gives them (the user, 2026-12-22). Saved as soon as it's picked.
/// Create (Neo, his crew and the reviewers) keeps Opus 5.5.
struct DeveloperModelsCard: View {
    let store: ChatStore
    @State private var message: String?
    @State private var failed = false
    @State private var saving = false

    private var engines: [EngineInfo] { (store.developerInfo?.engines ?? []).filter { !($0.models ?? []).isEmpty } }

    var body: some View {
        ModelsCard("Claude Code and Codex (</>)", symbol: DeveloperPicker.symbol) {
            if engines.isEmpty {
                Text(store.transport == nil ? "Aura is offline." : "Loading the Developers' models…").foregroundStyle(.secondary)
            }
            ForEach(engines) { engine in
                HStack(spacing: 10) {
                    Text(engine.label).frame(width: 96, alignment: .leading)
                    Picker("\(engine.label) model", selection: Binding(
                        get: { engine.model ?? "" },
                        set: { choose(engine, model: $0, effort: Self.effort(engine.effort, for: $0, in: engine)) })) {
                        ForEach(engine.models ?? []) { Text($0.label).tag($0.id) }
                    }
                    .labelsHidden()
                    Picker("\(engine.label) effort", selection: Binding(
                        get: { engine.effort ?? "" },
                        set: { choose(engine, model: engine.model ?? "", effort: $0) })) {
                        ForEach(Self.efforts(engine.model, in: engine), id: \.self) { Text($0).tag($0) }
                    }
                    .labelsHidden()
                    .frame(width: 120)
                }
                .disabled(saving)
            }
            Text("Sessions you start with </> in the chat box, and the jobs Aura gives Claude Code or Codex, run on these. Create keeps Opus 5.5. Each counts against your own plan.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let message {
                Label(message, systemImage: failed ? "exclamationmark.triangle" : "checkmark.circle")
                    .font(.caption).foregroundStyle(failed ? Color.orange : .green)
            }
        }
        .task { await store.refreshDeveloperInfo() }
    }

    static func efforts(_ model: String?, in engine: EngineInfo) -> [String] {
        engine.models?.first { $0.id == model }?.efforts ?? []
    }

    /// The effort kept when the model changes: the same one if the new model takes it, else medium, else its first.
    static func effort(_ current: String?, for model: String, in engine: EngineInfo) -> String {
        let efforts = efforts(model, in: engine)
        if let current, efforts.contains(current) { return current }
        return efforts.contains("medium") ? "medium" : efforts.first ?? "medium"
    }

    private func choose(_ engine: EngineInfo, model: String, effort: String) {
        guard model != engine.model || effort != engine.effort else { return }
        saving = true
        Task {
            let problem = await store.setDeveloperModel(engine.name, model: model, effort: effort)
            saving = false
            failed = problem != nil
            message = problem ?? "\(engine.label) now runs on \(store.developerInfo?.engines.first { $0.name == engine.name }?.modelSummary ?? model)."
        }
    }
}
