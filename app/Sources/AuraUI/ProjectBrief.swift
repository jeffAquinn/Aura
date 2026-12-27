import SwiftUI

/// Bundled examples are read once. The editable copy belongs to one presentation.
struct BriefField: Decodable, Identifiable, Equatable {
    let id: String
    let label: String
    var example: String

    static func load(_ url: URL?) -> [Self]? {
        guard let url, url.isFileURL, let data = try? Data(contentsOf: url),
              let fields = try? JSONDecoder().decode([Self].self, from: data),
              fields.map(\.id) == ["function", "audience", "data", "destination", "done"],
              fields.allSatisfy({ !$0.label.isEmpty && !$0.example.isEmpty }) else { return nil }
        return fields
    }

    static let bundled = load(Bundle.main.url(forResource: "brief_template", withExtension: "json"))
}

struct ProjectBrief {
    private let initial: [BriefField]
    var fields: [BriefField]
    var confirmingDiscard = false

    init(template: [BriefField]) {
        initial = template
        fields = template
    }

    var edited: Bool { fields != initial }

    mutating func requestClose() -> Bool {
        confirmingDiscard = edited
        return !confirmingDiscard
    }
}

struct ProjectBriefEditor: View {
    @State private var draft: ProjectBrief
    @State private var reviewing = false
    @State private var confirmingQuit = false
    @State private var learning = BriefLearning()
    @State private var practicing = false
    let rules: ImpactRules?
    let quitGuard: BriefQuitGuard?
    @Environment(\.dismiss) private var dismiss

    init(template: [BriefField], rules: ImpactRules? = .bundled, quitGuard: BriefQuitGuard? = nil) {
        self.rules = rules
        self.quitGuard = quitGuard
        _draft = State(initialValue: ProjectBrief(template: template + (rules?.questions ?? [])))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label(reviewing ? "Project impact" : "Project brief", systemImage: reviewing ? "list.clipboard" : "square.and.pencil")
                .font(.title2.bold()).accessibilityAddTraits(.isHeader)
            if practicing, let example = BriefPractice.bundled {
                ScrollView { BriefPracticeView(example: example) }
            } else if reviewing, let rules {
                ScrollViewReader { scroll in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 16) {
                            BriefImpactView(impact: rules.review(draft.fields)).id("impact")
                            if let book = BriefLesson.bundled {
                                BriefLessonsView(choices: $learning, book: book).id("lessons")
                                Button("Back to summary") { scroll.scrollTo("impact", anchor: .top) }
                            }
                        }
                    }
                    if BriefLesson.bundled != nil {
                        Button("Explore topics", systemImage: "book") {
                            scroll.scrollTo("lessons", anchor: .top)
                        }
                        .buttonStyle(.link)
                    }
                }
            } else {
                editor
            }
            Divider()
            Text("Closing this draft discards your edits. Nothing is sent or saved.")
                .font(.callout).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                if practicing {
                    Button("Back to summary") { practicing = false }
                } else if rules != nil {
                    Button(reviewing ? "Edit brief" : "Review impact") { reviewing.toggle() }
                        .buttonStyle(.borderedProminent)
                    if reviewing, BriefPractice.bundled != nil {
                        Button("Practice a decision") { practicing = true }
                    }
                }
                Spacer()
                Button("Close") {
                    if draft.requestClose() { dismiss() }
                }
                .keyboardShortcut(.cancelAction)
            }
        }
        .padding(20)
        .frame(width: 460, height: 536)
        .interactiveDismissDisabled(draft.edited)
        .onChange(of: quitGuard?.menuState, initial: true) { _, state in
            switch state {
            case .asking: confirmingQuit = true
            case .dismissing: dismiss()
            default: break
            }
        }
        .confirmationDialog("Discard your project brief and quit Aura?", isPresented: $confirmingQuit,
                            titleVisibility: .visible) {
            Button("Discard and quit", role: .destructive) { quitGuard?.discardAndQuit() }
            Button("Keep editing", role: .cancel) { quitGuard?.keepEditing() }
        } message: {
            Text("There is no saved copy of this brief.")
        }
        .confirmationDialog("Discard your edits?", isPresented: $draft.confirmingDiscard, titleVisibility: .visible) {
            Button("Discard edits", role: .destructive) { dismiss() }
            Button("Keep editing", role: .cancel) {}
        } message: {
            Text("There is no saved copy of this brief.")
        }
    }

    private var editor: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Edit the game night example or replace it with your idea. Use nicknames and leave out private details.")
                .fixedSize(horizontal: false, vertical: true)
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    ForEach($draft.fields) { $field in
                        VStack(alignment: .leading, spacing: 5) {
                            Text(field.label).font(.headline)
                            TextField("Add your answer", text: Binding(
                                get: { field.example },
                                set: { value in
                                    field.example = value
                                    quitGuard?.hasEdits = draft.edited
                                }), axis: .vertical)
                                .accessibilityLabel(field.label)
                                .lineLimit(1...5)
                                .textFieldStyle(.roundedBorder)
                                .autocorrectionDisabled()
                                .writingToolsBehavior(.disabled)
                        }
                    }
                }
                .padding(4)
            }
        }
    }
}
