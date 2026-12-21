import AuraKit
import SwiftUI

/// The Observer's Changes view (Trust Ledger B2, T8): every agent change to the Vault, newest first, with
/// Diff, Flag, Undo, Edit and Correct, and the user's corrections with how many times each has held.
public struct LedgerChangesView: View {
    let store: ChangesStore
    @State private var opened: [String: ChangeDetail] = [:]
    @State private var sheet: Sheet?

    enum Sheet: Identifiable {
        case flag(ChangeRecord), edit(ChangeRecord, ChangeDetail), correct(ChangeRecord)

        var id: String {
            switch self {
            case let .flag(c): "flag-\(c.id)"
            case let .edit(c, _): "edit-\(c.id)"
            case let .correct(c): "correct-\(c.id)"
            }
        }
    }

    public init(store: ChangesStore) {
        self.store = store
    }

    public var body: some View {
        @Bindable var store = store
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                TextField("Actor", text: $store.actor).frame(width: 110)
                TextField("Session", text: $store.session).frame(width: 110)
                TextField("Path contains", text: $store.path)
                Button("Apply") { Task { await store.load() } }
            }
            .textFieldStyle(.roundedBorder)
            .onSubmit { Task { await store.load() } }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            if let error = store.error {
                Text(DisplayNames.text(error)).font(.caption).foregroundStyle(.red).padding(.horizontal, 12).padding(.bottom, 6)
            }
            if let conflict = store.conflict { ConflictBanner(conflict: conflict, store: store) }
            Divider()
            if store.changes.isEmpty && store.corrections.isEmpty && store.resolution.isEmpty && store.resolution.error == nil
                && store.concepts.isEmpty && store.concepts.error == nil {
                ContentUnavailableView("No agent changes", systemImage: "doc.badge.clock",
                                       description: Text("When Aura, \(DisplayNames.agent(.neo)) or its crew change a file in your Vault, it's listed here with its earlier content, so you can undo it."))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                list
            }
        }
        .task { await store.load() }
        .sheet(item: $sheet) { sheet in
            switch sheet {
            case let .flag(change): FlagSheet(change: change, store: store)
            case let .edit(change, detail): EditSheet(change: change, detail: detail, store: store)
            case let .correct(change): CorrectSheet(change: change, store: store)
            }
        }
    }

    private var list: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                if !store.concepts.isEmpty || store.concepts.error != nil {
                    ConceptSection(store: store.concepts)
                    Divider()
                }
                if !store.resolution.isEmpty || store.resolution.error != nil {
                    ResolutionSection(store: store.resolution)
                    Divider()
                }
                if !store.corrections.isEmpty {
                    CorrectionsSection(store: store)
                    Divider()
                }
                ForEach(store.changes) { change in
                    ChangeRow(change: change, detail: opened[change.id],
                              diff: { await toggle(change) },
                              flag: { sheet = .flag(change) },
                              undo: { await store.undo(change.id) },
                              edit: { if let detail = await store.editable(change.id) { sheet = .edit(change, detail) } },
                              correct: { sheet = .correct(change) })
                    Divider().opacity(0.4)
                }
            }
        }
    }

    private func toggle(_ change: ChangeRecord) async {
        if opened[change.id] != nil {
            opened[change.id] = nil
        } else if let detail = await store.detail(change.id) {
            opened[change.id] = detail
        }
    }
}

struct ChangeRow: View {
    let change: ChangeRecord
    let detail: ChangeDetail?
    let diff: () async -> Void
    let flag: () -> Void
    let undo: () async -> Void
    let edit: () async -> Void
    let correct: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(ObserverEvent.clock(change.ts)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    .frame(width: 58, alignment: .leading)
                Text(change.path).font(.callout.monospaced()).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                Spacer(minLength: 8)
                Button(detail == nil ? "Diff" : "Hide") { Task { await diff() } }
                Button("Flag", action: flag)
                Button("Undo") { Task { await undo() } }
                    .disabled(change.earlierExpired == true || change.followedBy != nil)
                Button("Edit") { Task { await edit() } }.disabled(change.kind == "deleted")
                Button("Correct", action: correct)
            }
            .buttonStyle(.borderless)
            .controlSize(.small)
            HStack(spacing: 8) {
                Text(change.summary).font(.caption).foregroundStyle(.secondary)
                if let note = change.flag { Text("Flagged: \(note.isEmpty ? "wrong" : note)").font(.caption).foregroundStyle(.orange) }
                if change.earlierExpired == true { Text("Earlier content expired").font(.caption).foregroundStyle(.secondary) }
                if let followed = change.followedBy { Text(followed.prefix(1).uppercased() + followed.dropFirst()).font(.caption).foregroundStyle(.secondary) }
            }
            .padding(.leading, 66)
            if let detail { LedgerDiffView(lines: ChangeDiff.lines(detail.earlier, detail.current), binary: detail.current == nil && detail.earlier == nil) }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
    }
}

struct LedgerDiffView: View {
    let lines: [ChangeDiff.Line]
    let binary: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if lines.isEmpty {
                Text(binary ? "No text to compare (binary, or no file on either side)." : "No difference: the file is as it was before.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            ForEach(Array(lines.prefix(400).enumerated()), id: \.offset) { _, line in
                switch line {
                case let .same(text): Text("  " + text).foregroundStyle(.secondary)
                case let .removed(text): Text("− " + text).foregroundStyle(.red)
                case let .added(text): Text("+ " + text).foregroundStyle(.green)
                }
            }
        }
        .font(.caption.monospaced())
        .textSelection(.enabled)
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 6))
        .padding(.leading, 66)
    }
}

struct ConflictBanner: View {
    let conflict: ChangesStore.Conflict
    let store: ChangesStore

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(conflict.message).font(.callout.weight(.medium))
            Text("The file now:").font(.caption).foregroundStyle(.secondary)
            ScrollView {
                Text(conflict.current ?? "(binary, or no file)").font(.caption.monospaced()).textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxHeight: 120)
            HStack {
                if conflict.action == .undo {
                    Button("Undo Anyway") { Task { await store.confirmUndo() } }
                    Button("Cancel", role: .cancel) { store.cancelUndo() }
                } else {
                    Button("OK") { store.cancelUndo() }  // an Edit: open it again on the file as it is now
                }
            }
        }
        .padding(10)
        .background(.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
        .padding(.horizontal, 12)
        .padding(.bottom, 8)
    }
}

struct CorrectionsSection: View {
    let store: ChangesStore

    var body: some View {
        let active = store.corrections.filter { !$0.retired }
        let held = active.reduce(0) { $0 + $1.held }
        DisclosureGroup("Your corrections (\(active.count) active, held \(held) time\(held == 1 ? "" : "s"))") {
            ForEach(store.corrections) { c in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(c.text).font(.callout).strikethrough(c.retired)
                        Text(([c.id, "for \(c.scope)"] + (c.fence.map { ["fence \($0)"] } ?? []) + ["held \(c.held) time\(c.held == 1 ? "" : "s")"])
                            .joined(separator: " · "))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if !c.retired { Button("Retire") { Task { await store.retire(c.id) } }.controlSize(.small) }
                }
                .padding(.vertical, 3)
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
    }
}

struct FlagSheet: View {
    let change: ChangeRecord
    let store: ChangesStore
    @State private var note = ""
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        Form {
            Text("Flag the change to \(change.path) as wrong.").font(.headline)
            TextField("What's wrong with it (optional)", text: $note, axis: .vertical).lineLimit(2...5)
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                Button("Flag") { Task { await store.flag(change.id, note: note); dismiss() } }.keyboardShortcut(.defaultAction)
            }
        }
        .padding()
        .frame(width: 420)
    }
}

struct EditSheet: View {
    let change: ChangeRecord
    let detail: ChangeDetail
    let store: ChangesStore
    @State private var text = ""
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Edit \(change.path)").font(.headline)
            Text("Saved as your own change. If the file changes before you save, nothing is overwritten.")
                .font(.caption).foregroundStyle(.secondary)
            TextEditor(text: $text).font(.callout.monospaced()).frame(minHeight: 260)
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                Button("Save") {
                    Task { await store.edit(change.id, content: text, expectedSha256: detail.currentSha256); dismiss() }
                }
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding()
        .frame(width: 560, height: 420)
        .onAppear { text = detail.current ?? "" }
    }
}

struct CorrectSheet: View {
    let change: ChangeRecord
    let store: ChangesStore
    @State private var text = ""
    @State private var scope = "all"
    @State private var fenced = false
    @State private var fence = ""
    @Environment(\.dismiss) private var dismiss

    static var scopes: [(String, String)] { [("all", "All agents"), ("aura", "Aura"), ("neo", "\(DisplayNames.agent(.neo)) and its crew"), ("trinity", "Trinity")] }

    var body: some View {
        Form {
            Text("A correction is permanent until you retire it. Agents in its scope read it as law.").font(.callout)
            TextField("The correction, in your words", text: $text, axis: .vertical).lineLimit(2...6)
            Picker("Applies to", selection: $scope) {
                ForEach(Self.scopes, id: \.0) { Text($0.1).tag($0.0) }
            }
            Toggle("Fence a path: agents in scope can't create, change or delete it", isOn: $fenced)
            if fenced { TextField("Path pattern", text: $fence).font(.callout.monospaced()) }
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                Button("Save Correction") {
                    Task {
                        await store.correct(text: text, scope: scope, fence: fenced ? fence : nil, changes: [change.id])
                        dismiss()
                    }
                }
                .disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding()
        .frame(width: 480)
        .onAppear { fence = Self.suggestedFence(change.path) }
    }

    /// The changed file's folder, and everything in it.
    static func suggestedFence(_ path: String) -> String {
        guard let slash = path.lastIndex(of: "/") else { return path }
        return String(path[..<slash]) + "/**"
    }
}
