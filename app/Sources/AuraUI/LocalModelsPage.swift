import AppKit
import AuraKit
import SwiftUI

/// The Models window's Local page (step 3 of docs/models-window.md): the models on this Mac and
/// what is loaded, memory in use, Sleep Mode and installing a local model (Ollama, llama.cpp, MLX, or oMLX),
/// and where to find more models. It refreshes every 5 seconds while shown,
/// since models load and unload on their own.
struct LocalModelsPage: View {
    let store: ChatStore
    let catalog: ModelCatalog
    @StateObject private var usage = AuraRuntimeUsage()

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            ModelsCard("Ollama", symbol: "shippingbox") {
                if let state = store.localModels {
                    if state.ollama.installed == false {
                        Label("Ollama isn't installed.", systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                        ProviderInstallButton(store: store, providerID: "ollama", providerName: "Ollama",
                                              detail: "Aura uses the official Homebrew cask: brew install --cask ollama.")
                        ProviderInstallLink(provider: "Ollama", url: "https://ollama.com/download/mac",
                                            detail: "Download Ollama for macOS, then return here to install models.")
                    } else if !state.ollama.answering {
                        Label("Ollama isn't answering. Start the Ollama app to use its models.", systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                        ProviderInstallLink(provider: "Ollama", url: "https://ollama.com/download/mac",
                                            detail: "If Ollama is not installed, download it here. Aura can start its daemon for model downloads once it is installed.")
                    } else if state.ollama.models.isEmpty {
                        Text("No Ollama models installed yet.").foregroundStyle(.secondary)
                    } else {
                        ForEach(state.ollama.models) { LocalModelRow(model: $0) }
                    }
                } else {
                    Text("Checking…").foregroundStyle(.secondary)
                }
            }
            ModelsCard("llama.cpp", symbol: "cpu") {
                if let llama = store.localModels?.llamacpp {
                    if !llama.installed {
                        Label("llama.cpp isn't installed. Install it with brew install llama.cpp.", systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                        ProviderInstallButton(store: store, providerID: "llamacpp", providerName: "llama.cpp",
                                              detail: "Aura uses the official Homebrew formula: brew install llama.cpp.")
                        ProviderInstallLink(provider: "llama.cpp", url: "https://formulae.brew.sh/formula/llama.cpp",
                                            detail: "Install the Homebrew formula, then restart Aura. GGUF downloads can be staged before that.")
                    }
                    if llama.models.isEmpty {
                        Text("No .gguf model files in the models folder yet.").foregroundStyle(.secondary)
                    } else {
                        ForEach(llama.models) { LocalModelRow(model: $0) }
                    }
                    HStack {
                        Text(llama.folder).font(.caption.monospaced()).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                        Spacer()
                        Button("Show in Finder") { NSWorkspace.shared.open(URL(fileURLWithPath: llama.folder)) }
                            .controlSize(.small)
                    }
                    Text(llama.server.running ? "Aura's llama-server is running \(llama.server.model ?? "a model")."
                         : "llama-server isn't running: Aura starts it when a llama.cpp model is picked.")
                        .font(.caption).foregroundStyle(.secondary)
                    Text("Loading a llama.cpp model first unloads Ollama's models, so the two never compete for memory.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            ModelsCard("MLX", symbol: "bolt.horizontal.circle") {
                if let mlx = store.localModels?.mlx {
                    if !mlx.installed {
                        Label("MLX-LM isn't installed. Install it with `uv tool install mlx-lm`.", systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                        ProviderInstallButton(store: store, providerID: "mlx", providerName: "MLX-LM",
                                              detail: "Aura uses uv to install the official MLX-LM package. Apple silicon is required.")
                        ProviderInstallLink(provider: "MLX-LM", url: "https://github.com/ml-explore/mlx-lm#installation",
                                            detail: "Install MLX-LM with uv on Apple silicon, then return here to download Hugging Face models.")
                    }
                    if mlx.models.isEmpty {
                        Text("No MLX models installed yet.").foregroundStyle(.secondary)
                    } else {
                        ForEach(mlx.models) { LocalModelRow(model: $0) }
                    }
                    Text(mlx.server.running ? "Aura's MLX-LM server is running \(mlx.server.model ?? "a model")."
                         : "MLX-LM starts when Aura uses an MLX model.")
                        .font(.caption).foregroundStyle(.secondary)
                } else {
                    Text("Checking…").foregroundStyle(.secondary)
                }
            }
            ModelsCard("oMLX", symbol: "bolt.circle") {
                if let omlx = store.localModels?.omlx {
                    if !omlx.installed {
                        Label("oMLX isn't installed. Install it with the official Homebrew tap.", systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                        ProviderInstallButton(store: store, providerID: "omlx", providerName: "oMLX",
                                              detail: "Aura adds the official jundot/omlx Homebrew tap, tries the optimized custom-kernel build, and falls back to the supported no-kernel install if full Xcode is unavailable.")
                        ProviderInstallLink(provider: "Xcode", label: "Download Xcode", url: "https://developer.apple.com/xcode/",
                                            detail: "Download Apple's full Xcode app. Command Line Tools alone cannot compile oMLX's native kernels.")
                        ProviderInstallButton(store: store, providerID: "omlx-metal", providerName: "Metal Toolchain",
                                              detail: "After Xcode is installed, download Apple's optional Metal Toolchain component.")
                    }
                    if omlx.models.isEmpty {
                        Text("No oMLX models installed yet.").foregroundStyle(.secondary)
                    } else {
                        ForEach(omlx.models) { LocalModelRow(model: $0) }
                    }
                    Text(omlx.server.running ? "Aura's oMLX server is running \(omlx.server.model ?? "a model")."
                         : "oMLX starts with an aggressive memory guard and SSD KV caching so large Apple-silicon models can load. Set AURA_OMLX_MEMORY_GUARD=balanced or safe if you need more headroom for other apps.")
                        .font(.caption).foregroundStyle(.secondary)
                    if let memory = omlx.memory {
                        VStack(alignment: .leading, spacing: 3) {
                            Text("Live footprint: \(ByteCountFormatter.string(fromByteCount: memory.currentBytes, countStyle: .memory)) of \(ByteCountFormatter.string(fromByteCount: memory.dynamicLimitBytes, countStyle: .memory)) dynamic limit")
                            if memory.metalCapBytes > 0 {
                                Text("Metal wired cap: \(ByteCountFormatter.string(fromByteCount: memory.metalCapBytes, countStyle: .memory))")
                            }
                            if memory.modelBytes > 0 {
                                Text("Loaded model: \(ByteCountFormatter.string(fromByteCount: memory.modelBytes, countStyle: .memory))")
                            }
                            Text("Memory pressure: \(memory.pressureLevel). Resident runtime usage; oMLX cache spill and prefix reuse remain on its SSD cache.")
                        }
                        .font(.caption)
                        .foregroundStyle(memory.pressureLevel.lowercased() == "critical" ? .orange : .secondary)
                    }
                } else {
                    Text("oMLX isn't installed yet.").foregroundStyle(.secondary)
                    ProviderInstallButton(store: store, providerID: "omlx", providerName: "oMLX",
                                          detail: "Aura adds the official jundot/omlx Homebrew tap, tries the optimized custom-kernel build, and falls back to the supported no-kernel install if full Xcode is unavailable.")
                    ProviderInstallLink(provider: "Xcode", label: "Download Xcode", url: "https://developer.apple.com/xcode/",
                                        detail: "Download Apple's full Xcode app. Command Line Tools alone cannot compile oMLX's native kernels.")
                    ProviderInstallButton(store: store, providerID: "omlx-metal", providerName: "Metal Toolchain",
                                          detail: "After Xcode is installed, download Apple's optional Metal Toolchain component.")
                }
            }
            ModelsCard("Install a model", symbol: "arrow.down.circle") {
                InstallLocalModel(store: store)
            }
            ModelsCard("Memory", symbol: "memorychip") {
                LabeledContent("In use on this Mac") {
                    Text("\(usage.memoryText) of \(ByteCountFormatter.string(fromByteCount: Int64(usage.memoryTotal), countStyle: .memory))")
                        .monospacedDigit()
                }
                Text("Loaded models take most of it. An idle model unloads after \(store.localModels?.idleUnload ?? "10m").")
                    .font(.caption).foregroundStyle(.secondary)
            }
            .task { usage.start() }
            ModelsCard("Sleep Mode", symbol: "moon") {
                SleepModeControls(store: store, catalog: catalog)
            }
            ModelsCard("Find models", symbol: "magnifyingglass") {
                FindModelLink(title: "llama.cpp models (GGUF) on Hugging Face", url: "https://huggingface.co/models?library=gguf",
                              note: "Copy a GGUF URL or hf://owner/repository/file.gguf into Install a model; Aura saves it to the models folder and starts llama-server when you pick it.")
                FindModelLink(title: "MLX models (MLX Community)", url: "https://huggingface.co/mlx-community",
                              note: "MLX runs Hugging Face models on Apple silicon's GPU through Aura's MLX-LM server. Download an MLX Community repo with Install a model above.")
                FindModelLink(title: "oMLX models and documentation", url: "https://github.com/jundot/omlx",
                              note: "oMLX serves MLX SafeTensors repositories with a guarded large-model profile and paged SSD KV caching on Apple silicon.")
                FindModelLink(title: "Ollama's most-downloaded models", url: "https://ollama.com/library?sort=popular",
                              note: "Install one by name with Install a model, above.")
            }
        }
        .task {
            while !Task.isCancelled {
                await store.loadLocalModels()
                try? await Task.sleep(for: .seconds(5))
            }
        }
        .task {
            while !Task.isCancelled {
                await store.loadDownloadProgress()
                try? await Task.sleep(for: .milliseconds(500))
            }
        }
    }
}

/// A section of a Models page: a titled card.
struct ModelsCard<Content: View>: View {
    let title: String
    let symbol: String
    @ViewBuilder let content: Content

    init(_ title: String, symbol: String, @ViewBuilder content: () -> Content) {
        self.title = title
        self.symbol = symbol
        self.content = content()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(title, systemImage: symbol).font(.headline)
            content
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quaternary.opacity(0.35), in: .rect(cornerRadius: 12))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 12), color: .primary, intensity: 0.55)
    }
}

/// One local model: its name, size, and whether it is loaded now.
struct LocalModelRow: View {
    let model: LocalModels.Model

    var body: some View {
        HStack {
            Text(model.name).textSelection(.enabled)
            Spacer()
            if model.loaded {
                Label("Loaded", systemImage: "circle.fill").labelStyle(.titleAndIcon)
                    .font(.caption.weight(.medium)).foregroundStyle(.green)
            }
            if let gb = model.gb {
                Text(String(format: "%.1f GB", gb)).font(.caption).monospacedDigit().foregroundStyle(.secondary)
            }
        }
    }
}

struct FindModelLink: View {
    let title: String
    let url: String
    let note: String

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            if let link = URL(string: url) { Link(title, destination: link) }
            Text(note).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// A provider installation route. Aura never silently installs a runtime or runs a package
/// manager command; the user chooses the provider's official download instructions explicitly.
struct ProviderInstallLink: View {
    let provider: String
    var label: String = "Download (provider)"
    let url: String
    let detail: String

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            if let link = URL(string: url) {
                Link(label, destination: link)
            }
            Text(detail)
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// A shared determinate progress row for provider installs and model downloads.
struct DownloadProgressView: View {
    let progress: DownloadProgress?
    let operation: String

    var body: some View {
        if let progress, progress.operation == operation,
           progress.active || progress.phase == "complete" || progress.phase == "failed" {
            VStack(alignment: .leading, spacing: 3) {
                if let percent = progress.percent {
                    ProgressView(value: Double(percent), total: 100)
                    Text("\(percent)% · \(progress.message ?? "Working…")")
                } else {
                    ProgressView()
                    Text(progress.message ?? "Working…")
                }
                if let error = progress.error {
                    Text(error).font(.caption).foregroundStyle(.orange)
                } else if progress.phase == "complete" {
                    Text(progress.message ?? "Complete").font(.caption).foregroundStyle(.green)
                }
            }
            .font(.caption)
            .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// A user-confirmed installation action for a missing local runtime. The server never exposes
/// this as an Aura tool; it is reachable only from this Models-window control.
struct ProviderInstallButton: View {
    let store: ChatStore
    let providerID: String
    let providerName: String
    let detail: String
    @State private var confirm = false
    @State private var installing = false
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Button(installing ? "Installing \(providerName)…" : "Install \(providerName)") {
                confirm = true
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.small)
            .disabled(installing)
            if installing && store.downloadProgress?.operation != providerID {
                ProgressView().controlSize(.small)
            } else {
                DownloadProgressView(progress: store.downloadProgress, operation: providerID)
            }
            Text(detail)
                .font(.caption).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if let error { WarningLabel(error) }
        }
        .confirmationDialog("Install \(providerName)?", isPresented: $confirm, titleVisibility: .visible) {
            Button("Install \(providerName)") { install() }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("\(detail) This installs the latest available stable package from the official source. You may be asked for your administrator password. No model will be downloaded yet.")
        }
    }

    private func install() {
        installing = true
        error = nil
        Task {
            error = await store.installProvider(providerID)
            installing = false
            await store.loadLocalModels()
        }
    }
}

/// Sleep Mode, moved from Settings unchanged: after 10 idle minutes every model unloads; with Sleep
/// Mode on, this one Ollama model then stays loaded.
struct SleepModeControls: View {
    let store: ChatStore
    let catalog: ModelCatalog
    @State private var sleepMode = SleepMode(model: "")
    @State private var saving = false
    @State private var confirm = false
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Toggle("Sleep Mode", isOn: enabled)
                .disabled(saving || catalog.ollamaModels.isEmpty)
            if !catalog.ollamaModels.isEmpty {
                Picker("Keep this local model loaded", selection: $sleepMode.model) {
                    ForEach(catalog.ollamaModels, id: \.self) { Text($0).tag($0) }
                }
                .disabled(saving)
                .onChange(of: sleepMode.model) { _, _ in
                    if sleepMode.enabled { save() }
                }
            }
            Text("After 10 minutes with nothing happening, Aura unloads every model to free your Mac's memory. With Sleep Mode on, it then loads this one local model and keeps it ready, so your next message answers quickly; it can use several GB of memory and stays loaded after Aura closes. With Sleep Mode off, nothing stays loaded.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let error {
                WarningLabel(error)
            }
        }
        .onAppear { sleepMode = catalog.sleepMode }
        .onChange(of: catalog.sleepMode) { _, current in sleepMode = current }
        .confirmationDialog("Enable Sleep Mode?", isPresented: $confirm, titleVisibility: .visible) {
            Button("Keep \(sleepMode.model) Loaded") {
                sleepMode.enabled = true
                save()
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("After 10 idle minutes, Aura unloads every other model and keeps this one loaded in Ollama until you use Aura again. It may make a smaller Mac feel less responsive.")
        }
    }

    private var enabled: Binding<Bool> {
        Binding(
            get: { sleepMode.enabled },
            set: { on in
                if on { confirm = true } else {
                    sleepMode.enabled = false
                    save()
                }
            }
        )
    }

    private func save() {
        saving = true
        error = nil
        Task {
            error = await store.updateSleepMode(sleepMode)
            saving = false
        }
    }
}

/// Installing an Ollama tag or a llama.cpp GGUF source, with one explicit confirmation.
struct InstallLocalModel: View {
    let store: ChatStore
    @State private var provider = "ollama"
    @State private var name = ""
    @State private var confirm = false
    @State private var downloading = false
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Install a model").font(.callout.weight(.medium))
            HStack {
                Picker("Provider", selection: $provider) {
                    Text("Ollama").tag("ollama")
                    Text("llama.cpp").tag("llamacpp")
                    Text("MLX").tag("mlx")
                    Text("oMLX").tag("omlx")
                }
                .pickerStyle(.menu)
                .disabled(downloading)
                TextField(inputPlaceholder, text: $name)
                    .textFieldStyle(.roundedBorder)
                    .disabled(downloading)
                Button(downloading ? "Downloading…" : "Download") { confirm = true }
                    .disabled(downloading || trimmed.isEmpty || runtimeMissing)
                if downloading { ProgressView().controlSize(.small) }
            }
            Text(downloadNote)
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if downloading && store.downloadProgress?.operation != "model:\(provider)" {
                ProgressView().controlSize(.small)
            } else {
                DownloadProgressView(progress: store.downloadProgress, operation: "model:\(provider)")
            }
            if runtimeMissing {
                Text("Install (provider) before downloading its models.")
                    .font(.caption.weight(.medium)).foregroundStyle(.orange)
                ProviderInstallButton(store: store, providerID: provider, providerName: providerDisplayName,
                                      detail: installDetail)
                ProviderInstallLink(provider: provider, url: installURL,
                                    detail: "Aura will enable this provider after you install it and reopen the Models window.")
            }
            if let error {
                WarningLabel(error)
            }
        }
        .confirmationDialog("Download local model?", isPresented: $confirm, titleVisibility: .visible) {
            Button("Download \(trimmed)") { download() }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Aura will download this local model. It may consume several GB of disk space.")
        }
    }

    private var trimmed: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }

    private var inputPlaceholder: String {
        switch provider {
        case "llamacpp": "HTTPS GGUF URL or hf://owner/repo/file.gguf"
        case "mlx": "Hugging Face repo, e.g. mlx-community/Qwen3-4B-4bit"
        case "omlx": "Hugging Face repo, e.g. mlx-community/Qwen3-Coder-30B-A3B-Instruct-3bit"
        default: "Ollama tag, e.g. qwen3:8b"
        }
    }

    private var downloadNote: String {
        switch provider {
        case "llamacpp": "Aura downloads the GGUF directly into the configured llama.cpp models folder. llama-server starts when you choose the model."
        case "mlx": "Aura starts MLX-LM to download and validate the Hugging Face model, records it locally, then stops the temporary server. MLX-LM starts again when you choose the model."
        case "omlx": "Aura downloads the MLX SafeTensors repository, then restarts your oMLX service if it is running, so it finds the model. Otherwise oMLX starts when you choose the model."
        default: "Aura uses Ollama's local daemon and starts it temporarily if needed, stopping only the daemon Aura started. Use a tag such as qwen3-coder:30b."
        }
    }

    private var runtimeMissing: Bool {
        guard let state = store.localModels else { return false }
        switch provider {
        case "ollama": return state.ollama.installed == false
        case "mlx": return state.mlx?.installed == false
        case "omlx": return state.omlx?.installed == false
        default: return false  // GGUF files can be staged before llama.cpp is installed.
        }
    }

    private var installURL: String {
        switch provider {
        case "ollama": "https://ollama.com/download/mac"
        case "llamacpp": "https://formulae.brew.sh/formula/llama.cpp"
        case "omlx": "https://github.com/jundot/omlx#installation"
        default: "https://github.com/ml-explore/mlx-lm#installation"
        }
    }

    private var providerDisplayName: String {
        provider == "llamacpp" ? "llama.cpp" : provider == "mlx" ? "MLX-LM" : provider == "omlx" ? "oMLX" : "Ollama"
    }

    private var installDetail: String {
        switch provider {
        case "llamacpp": "Uses the official Homebrew formula: brew install llama.cpp."
        case "mlx": "Uses uv to install MLX-LM; Apple silicon is required."
        case "omlx": "Uses the official oMLX Homebrew tap; Aura falls back to the supported no-kernel package when the optional full-Xcode kernel build is unavailable."
        default: "Uses the official Homebrew cask: brew install --cask ollama."
        }
    }

    private func download() {
        downloading = true
        error = nil
        let requested = trimmed
        Task {
            error = await store.pullLocalModel(ModelChoice(provider: provider, model: requested))
            if error == nil { name = "" }
            downloading = false
            await store.loadLocalModels()
        }
    }
}
