import AuraKit
import SwiftUI

/// The Concept Ledger in the Observer's Changes (reflective-synthesis.md). Aura proposes a concept; nothing is used
/// until the user approves it here. No button is the default, so a stray Return approves nothing.
struct ConceptSection: View {
    let store: ConceptStore
    @State private var open = true
    @State private var editing: Edit?

    struct Edit: Identifiable {
        let entry: ConceptEntry
        let action: ConceptAction
        var id: String { entry.id + action.rawValue }
    }

    var body: some View {
        DisclosureGroup(store.title, isExpanded: $open) {
            if let error = store.error {
                Text(DisplayNames.text(error)).font(.caption).foregroundStyle(.red)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            ForEach(store.list.pending) { row($0) }
            ForEach(store.list.approved) { row($0) }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .sheet(item: $editing) { ConceptSheet(entry: $0.entry, action: $0.action, store: store) }
    }

    private func row(_ entry: ConceptEntry) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: "\(entry.id) \(entry.name)").font(.callout.weight(.medium))
                Text(verbatim: "Why: \(entry.why)").font(.callout)
                Text(verbatim: "How: \(entry.how)").font(.callout)
                ForEach(entry.practices, id: \.self) { Text(verbatim: "• \($0)").font(.caption) }
                if !entry.conflicts.isEmpty { Text(verbatim: "Conflicts: \(entry.conflicts)").font(.caption) }
                Text(verbatim: entry.note).font(.caption).foregroundStyle(.secondary)
            }
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            Spacer()
            buttons(entry)
        }
        .padding(.vertical, 3)
    }

    @ViewBuilder private func buttons(_ entry: ConceptEntry) -> some View {
        Group {
            if entry.state == "proposed" {
                Button("Approve") { decide(entry, .approve) }
                Button("Edit…") { editing = Edit(entry: entry, action: .approve) }
                Button("Drop") { decide(entry, .drop) }
            } else if entry.state == "approved" {
                Button("Edit…") { editing = Edit(entry: entry, action: .edit) }
                Button("Retire") { decide(entry, .retire) }
            }
        }
        .controlSize(.small)
    }

    private func decide(_ entry: ConceptEntry, _ action: ConceptAction) {
        Task { await store.decide(entry.id, action) }
    }
}

struct ConceptSheet: View {
    let entry: ConceptEntry
    let action: ConceptAction
    let store: ConceptStore
    @State private var name = ""
    @State private var why = ""
    @State private var how = ""
    @State private var practices = ""
    @State private var conflicts = ""
    @Environment(\.dismiss) private var dismiss

    static let limit = 500
    static let practices = 4  // concepts.MAX_PRACTICES

    private var edits: ConceptEdits {
        ConceptEdits(name: name, why: why, how: how,
                     practices: practices.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty },
                     conflicts: conflicts)
    }

    private var ready: Bool {
        let filled = [name, why, how].allSatisfy { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        return filled && name.count <= 80 && [why, how, conflicts].allSatisfy { $0.count <= Self.limit }
            && (edits.practices?.count ?? 0) <= Self.practices
    }

    var body: some View {
        Form {
            Text(action == .approve ? "Change the concept, then approve it" : "Edit the concept").font(.headline)
            TextField("Name", text: $name)
            TextField("Why: the underlying problem", text: $why, axis: .vertical).lineLimit(2...4)
            TextField("How: the approach", text: $how, axis: .vertical).lineLimit(2...4)
            TextField("Best practices, one a line (at most 4), each with its [Source: path]", text: $practices, axis: .vertical).lineLimit(2...6)
            TextField("Conflicts", text: $conflicts, axis: .vertical).lineLimit(1...3)
            if let error = store.error { Text(DisplayNames.text(error)).font(.caption).foregroundStyle(.red) }
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button(action == .approve ? "Approve" : "Save") {
                    Task { if await store.decide(entry.id, action, edits: edits) { dismiss() } }
                }
                .disabled(!ready)
            }
        }
        .padding()
        .frame(width: 520)
        .onAppear {
            name = entry.name
            why = entry.why
            how = entry.how
            practices = entry.practices.joined(separator: "\n")
            conflicts = entry.conflicts
        }
    }
}
