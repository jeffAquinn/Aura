import AuraKit
import SwiftUI

/// P6: the acceptance test Create wrote, for the user to read before anything is built on it. Deny is the default.
/// The files are shown as stored: the display-name rewrite never touches them.
struct AcceptanceCard: View {
    let store: ChatStore
    let test: AcceptanceTest
    @State private var note = ""
    @Environment(\.chatText) private var chat

    static func title(_ test: AcceptanceTest) -> String {
        !test.canAnswer ? "The acceptance test can't be shown"
            : test.wasChanged ? "The acceptance test you approved was changed" : "Acceptance test · read it before Create builds"
    }

    static func explanation(_ test: AcceptanceTest) -> String {
        test.wasChanged
            ? "Approve locks the new version. Deny puts the approved one back. Nothing else starts until you answer."
            : "It decides when this goal is done. Approve locks these files and starts the next ticket; a later change comes back to you. It is no Allow: nothing reaches the Vault. Deny sends it back to Create with your note."
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(Self.title(test), systemImage: "checklist").font(chat.font(0.86, weight: .semibold))
            if !test.problem.isEmpty { warning(test.problem) }
            if test.canAnswer {
                Text(Self.explanation(test)).font(chat.font(0.76)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        Text(verbatim: "Check: \(test.check)").font(chat.font(0.76).monospaced()).textSelection(.enabled)
                        if test.files.isEmpty { Text("None of its files is in the workspace.").font(chat.font(0.76)) }
                        ForEach(test.files) { file in AcceptanceFileRow(file: file) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: 320)
            }
            if let error = store.holPlanError { warning(error) }
            if test.canAnswer {
                TextField("If you deny it: what should Create change?", text: $note, axis: .vertical)
                    .lineLimit(1...4).font(chat.font(0.76)).disabled(store.decidingHOLPlan)
                HStack {
                    if store.decidingHOLPlan {
                        ProgressView().controlSize(.small)
                        Text("Create is working…").font(chat.font(0.74)).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Approve test") { store.decideAcceptance(test, approve: true, note: "") }
                        .disabled(test.files.isEmpty)
                        .help("Locks these files as shown and starts the next ticket.")
                    Button("Deny") { store.decideAcceptance(test, approve: false, note: String(note.prefix(2_000))) }
                        .keyboardShortcut(.defaultAction)
                        .help(test.wasChanged ? "Puts the approved version back, exactly as it was." : "Sends the test back to Create with your note.")
                }
                .disabled(store.decidingHOLPlan)
            }
        }
        .padding(12)
        .background(Color.primary.opacity(0.055), in: .rect(cornerRadius: 14))
        .onChange(of: test.digest) { _, _ in note = "" }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Acceptance test card. Nothing else starts unless you press Approve test. Deny is the default.")
    }

    private func warning(_ text: String) -> some View {
        Label(DisplayNames.text(text), systemImage: "exclamationmark.triangle.fill")
            .font(chat.font(0.76)).foregroundStyle(.orange)
            .fixedSize(horizontal: false, vertical: true)
            .textSelection(.enabled)
    }
}

/// One file of the test: what changed since it was approved, and its text.
struct AcceptanceFileRow: View {
    let file: AcceptanceTest.File
    @Environment(\.chatText) private var chat

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(verbatim: file.path).font(chat.font(0.8, weight: .semibold)).textSelection(.enabled)
            if !file.note.isEmpty { Text(verbatim: "Note: \(file.note).").font(chat.font(0.72)).foregroundStyle(.orange) }
            if file.changed {
                code(file.diff.isEmpty ? "Changed, with no text to compare." : file.diff)
                DisclosureGroup("The whole file now") { code(file.text) }.font(chat.font(0.72))
            } else if !file.text.isEmpty {
                code(file.text)
            }
        }
    }

    private func code(_ text: String) -> some View {
        Text(verbatim: text).font(chat.font(0.74).monospaced())
            .frame(maxWidth: .infinity, alignment: .leading)
            .textSelection(.enabled)
    }
}
