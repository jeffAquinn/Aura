import AuraKit
import SwiftUI

/// A snapshot of the same observations as Chat's status lights. No readiness probes.
enum SetupStatus: String, CaseIterable {
    case ready, missing, idle, loading, offline, unknown

    @MainActor static func current(_ store: ChatStore) -> Self {
        switch store.connection {
        case .offline: return .offline
        case .starting: return .loading
        case .connected: break
        }
        if store.phase == .waking { return .loading }
        switch store.health?.runtimeHealth?.state {
        case "loaded": return .ready
        case "unavailable": return .missing
        case "idle": return .idle
        case "loading": return .loading
        default: return .unknown
        }
    }
}

struct SetupPage: Decodable {
    struct Step: Decodable {
        let action, recovery: String
    }

    let title: String
    let steps: [Step]

    static func load(_ url: URL?) -> [String: SetupPage] {
        guard let url, url.isFileURL, let data = try? Data(contentsOf: url) else { return [:] }
        return (try? JSONDecoder().decode([String: SetupPage].self, from: data)) ?? [:]
    }

    static let bundled = load(Bundle.main.url(forResource: "setup_help", withExtension: "json"))
}

struct SetupHelp: View {
    let status: SetupStatus
    let page: SetupPage?
    let canStart: Bool
    let startBrief: () -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openModels) private var openModels

    init(status: SetupStatus, pages: [String: SetupPage] = SetupPage.bundled,
         canStart: Bool = false, startBrief: @escaping () -> Void = {}) {
        self.status = status
        self.page = pages[status.rawValue]
        self.canStart = canStart
        self.startBrief = startBrief
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("Setup help", systemImage: "questionmark.circle")
                .font(.headline).foregroundStyle(.secondary)
            ViewThatFits(in: .vertical) {
                instructions
                ScrollView { instructions }
            }
            Spacer(minLength: 0)
            if BriefField.bundled != nil {
                Button("Start a project brief", systemImage: "square.and.pencil", action: startBrief)
                    .buttonStyle(.borderedProminent)
                    .disabled(!canStart)
                    .help(canStart ? "Draft an idea offline without sending it" : "Wait for the current turn to finish")
            }
            HStack {
                if status != .offline {
                    Button("Open Models") {
                        dismiss()
                        openModels(status == .missing ? .local : .roles)
                    }
                }
                Spacer()
                Button("Close") { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }
        .padding(18)
        .frame(width: 380, height: 372)
    }

    private var instructions: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(page?.title ?? "Setup instructions are unavailable")
                .font(.title3.bold())
                .accessibilityAddTraits(.isHeader)
            if let page {
                ForEach(page.steps.indices, id: \.self) { i in
                    Text(page.steps[i].action)
                    Text(page.steps[i].recovery).foregroundStyle(.secondary)
                }
            } else {
                Text("Use the Models window to review your choices.")
            }
            Divider()
            Label("Keep keys and passwords out of chat and dictation.", systemImage: "lock")
            Text("Based on Aura’s last status. This guide doesn’t send a message or change settings.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
