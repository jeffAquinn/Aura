import AuraKit
import SwiftUI

/// The Observer's Security page (Security T6): the user's private, read-only cases. Nothing is
/// fetched or drawn until the user presses Show, and Hide drops it again. The app also hides it
/// before it carries out any action of Neo's in this window. Flagging and releasing a file stay the
/// owner's own command in Terminal: nothing here changes a case.
struct SecurityCaseView: View {
    let store: SecurityCaseStore

    var body: some View {
        Group {
            if store.hidden {
                covered
            } else {
                shown
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .onDisappear { store.hide() }
    }

    private var covered: some View {
        VStack(spacing: 12) {
            Image(systemName: "eye.slash").font(.largeTitle).foregroundStyle(.secondary)
            Text("Security cases are hidden").font(.headline)
            Text("They name files you flagged and what used them. Aura, \(DisplayNames.agent("neo")) and the Developers are never shown this page.")
                .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 380)
            if let error = store.error {
                Text(verbatim: error).font(.callout).foregroundStyle(.orange)
            }
            Button("Show") { Task { await store.reveal() } }
                .keyboardShortcut(.defaultAction)
        }
        .padding(24)
    }

    @ViewBuilder private var shown: some View {
        VStack(spacing: 0) {
            HStack {
                Text(verbatim: SecurityCaseView.summary(store.list)).font(.callout).foregroundStyle(.secondary)
                Spacer()
                Button("Hide") { store.hide() }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            Divider()
            if store.list.cases.isEmpty {
                ContentUnavailableView(SecurityCaseView.emptyTitle(store.list.state), systemImage: "lock.shield",
                                       description: Text(SecurityCaseView.emptyNote(store.list.state)))
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        ForEach(store.list.cases) { SecurityCaseCard(item: $0) }
                    }
                    .padding(12)
                }
            }
        }
    }

    static func summary(_ list: SecurityCaseList) -> String {
        switch list.state {
        case .unavailable: return "The hold records can't be read"
        case .none: return "No file is held"
        case .active:
            let held = list.cases.count == 1 ? "1 file is held" : "\(list.cases.count) files are held"
            let other = list.otherStops.reduce(0) { $0 + $1.count }
            return other == 0 ? held : held + " · \(other) other stop\(other == 1 ? "" : "s") on record, from an earlier case or shared content"
        }
    }

    static func emptyTitle(_ state: SecurityCaseList.State) -> String {
        state == .unavailable ? "The hold records can't be read" : "No file is held"
    }

    static func emptyNote(_ state: SecurityCaseList.State) -> String {
        state == .unavailable
            ? "While they can't be read, Aura refuses every use of the Vault. Nothing is listed, because nothing can be told apart."
            : "When you flag a file, what used it and what was stopped appear here."
    }
}

/// One case. Every name is drawn with `Text(verbatim:)`: plain text, never Markdown or a link.
struct SecurityCaseCard: View {
    let item: SecurityCase

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text(verbatim: item.title).font(.headline).lineLimit(3)
                Text(verbatim: item.headline).font(.callout)
                Text(verbatim: "Flagged \(item.flagged) · case \(item.id)").font(.caption).foregroundStyle(.secondary)
            }
            section("What matched", [item.source, item.placeLine])
            if item.affected.known {
                section("Affected work", SecurityCaseCard.counts(item.affected.work, none: "No work on record used it."))
                section("Stops", SecurityCaseCard.stops(item.stops))
                section("Blocked outputs", SecurityCaseCard.outputs(item.blockedOutputs))
            } else {
                section("Affected work", ["What used this file can't be shown: the records of file use were lost or can't be read. "
                                          + "Files changed since it could first be read are withheld."])
                section("Stops on record, for every case", SecurityCaseCard.stops(item.stops))
            }
            section("Possible exposure",
                    [item.sendsLine] + SecurityCaseCard.sends("Confirmed", item.sends.confirmed) + SecurityCaseCard.sends("Possible", item.sends.possible)
                        + SecurityCaseCard.sends("Failed, nothing transmitted", item.sends.failed) + [item.sends.note, item.sync.note, item.earlierUse])
            section("Still open", item.remainingAccess.map { "\($0.name): \($0.note)" })
            Text("Keep the hold in place while you review the affected work. Releasing it is your own command in Terminal, "
                 + "and it reopens no old approval and restarts no stopped work.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 8))
    }

    private func section(_ title: String, _ lines: [String]) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).font(.subheadline.weight(.semibold))
            ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                Text(verbatim: line).font(.callout).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    static func counts(_ counts: [SecurityCase.Count], none: String) -> [String] {
        counts.isEmpty ? [none] : counts.map { "\($0.kind): \($0.count)" }
    }

    static func stops(_ stops: SecurityCase.Stops) -> [String] {
        if stops.confirmed.isEmpty && stops.pending.isEmpty && stops.uncertain.isEmpty { return ["No stop is on record for this case."] }
        return stops.confirmed.map { "Stopped: \($0.kind) (\($0.count))" }
            + stops.pending.map { "Told to stop, not yet ended: \($0.kind) (\($0.count))" }
            + stops.uncertain.map { "Could not be told to stop: \($0.kind) (\($0.count)). Aura tries again." }
    }

    static func outputs(_ outputs: SecurityCase.Outputs) -> [String] {
        guard let count = outputs.count, count > 0 else { return ["No file written from it is on record."] }
        let more = count - outputs.files.count
        // What is known is the place each was written to and the bytes written then. A file changed since is not told apart here.
        return ["\(count) file\(count == 1 ? "" : "s") written from it \(count == 1 ? "is" : "are") on record. Aura withholds what was written; "
                + "a file changed since then isn't told apart here."]
            + outputs.files + (more > 0 ? ["and \(more) more, not listed or no longer in the Vault"] : [])
    }

    static func sends(_ label: String, _ sends: [SecurityCase.Send]) -> [String] {
        sends.map { "\(label): \($0.destination) (\($0.count))" }
    }
}
