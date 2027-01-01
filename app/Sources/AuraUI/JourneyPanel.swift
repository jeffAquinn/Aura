import AuraKit
import SwiftUI

/// The project beside the chat (stage J): what the user decided, what works now and what shows it,
/// and the one decision waiting. It only shows: a change is made by telling Aura, as before.
struct JourneyPanel: View {
    let journey: Journey
    let onHide: () -> Void

    static let width: CGFloat = 264

    /// One section of the panel as words: its title and its lines. What the view draws is this.
    struct Section: Equatable {
        let title: String
        let lines: [String]
        /// Said when the section has no line.
        let empty: String
    }

    static func decidedLine(_ decision: Journey.Decision) -> String {
        "\(decision.number). \(decision.text)"
    }

    /// A works line says what shows it before what it is: nothing reads as working without a check.
    static func worksLine(_ working: Journey.Working) -> String {
        let detail = working.detail.isEmpty ? "" : " (\(working.detail))"
        return "\(working.mark)\(detail): \(working.text)"
    }

    static func sections(_ journey: Journey) -> [Section] {
        guard !journey.held else { return [] }
        var works = journey.works.map(worksLine)
        if journey.worksBefore > 0 {
            works.insert("\(journey.worksBefore) earlier \(journey.worksBefore == 1 ? "part is" : "parts are") on record.", at: 0)
        }
        return [
            Section(title: "Decided", lines: journey.decided.map(decidedLine), empty: "Nothing decided yet."),
            Section(title: "Works now", lines: works, empty: "Nothing is built yet."),
            Section(title: "Next", lines: journey.next.isEmpty ? [] : [journey.next], empty: "No decision is waiting."),
        ]
    }

    /// What a held project's panel says in place of its entries.
    static let heldNote = "A file this project drew on is on hold, so nothing of it is shown or added to."
    /// What the mark on an entry means, for its tooltip.
    static let localNote = "Written while private data was in view: it stays on this Mac and goes to no cloud model."

    /// The whole panel as one sentence for VoiceOver's summary.
    static func spoken(_ journey: Journey) -> String {
        guard !journey.held else { return "\(journey.title). \(heldNote)" }
        let waiting = journey.next.isEmpty ? "No decision is waiting." : "Next: \(journey.next)"
        return "Project \(journey.title). \(journey.modeWords). \(journey.decided.count) decided, "
            + "\(journey.works.filter(\.shown).count) shown to work. \(waiting)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(journey.title).font(.headline).lineLimit(2)
                    if !journey.held {
                        Text(journey.modeWords).font(.caption).foregroundStyle(.secondary)
                    }
                }
                Spacer(minLength: 4)
                Button(action: onHide) { Image(systemName: "sidebar.right") }
                    .buttonStyle(.borderless)
                    .help("Hide the project")
                    .accessibilityLabel("Hide the project")
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            Divider()
            if journey.held {
                Text(Self.heldNote).font(.callout).foregroundStyle(.secondary).padding(12)
                Spacer(minLength: 0)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        section("Decided", empty: "Nothing decided yet.", isEmpty: journey.decided.isEmpty) {
                            ForEach(journey.decided) { decision in
                                HStack(alignment: .firstTextBaseline, spacing: 6) {
                                    Text("\(decision.number).").monospacedDigit().foregroundStyle(.secondary)
                                    Text(decision.text).fixedSize(horizontal: false, vertical: true)
                                    if decision.local { stays }
                                }
                            }
                        }
                        section("Works now", empty: "Nothing is built yet.", isEmpty: journey.works.isEmpty && journey.worksBefore == 0) {
                            if journey.worksBefore > 0 {
                                Text(Self.sections(journey)[1].lines[0]).foregroundStyle(.secondary)
                            }
                            ForEach(Array(journey.works.enumerated()), id: \.offset) { _, working in
                                VStack(alignment: .leading, spacing: 1) {
                                    HStack(spacing: 4) {
                                        Image(systemName: working.shown ? "checkmark.circle.fill" : "circle.dashed")
                                            .foregroundStyle(working.shown ? Color.green : Color.secondary)
                                        Text(working.mark + (working.detail.isEmpty ? "" : " · \(working.detail)"))
                                            .font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                                        if working.local { stays }
                                    }
                                    Text(working.text)
                                        .foregroundStyle(working.shown ? .primary : .secondary)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                            }
                        }
                        section("Next", empty: "No decision is waiting.", isEmpty: journey.next.isEmpty) {
                            Text(journey.next).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .font(.callout)
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
        .frame(width: Self.width)
        .frame(maxHeight: .infinity, alignment: .top)
        .background(.ultraThinMaterial.opacity(0.6))
        .overlay(alignment: .leading) { Divider() }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Self.spoken(journey))
    }

    private var stays: some View {
        Image(systemName: "lock").font(.caption2).foregroundStyle(.secondary)
            .help(Self.localNote)
            .accessibilityLabel("Stays on this Mac")
    }

    private func section<Content: View>(_ title: String, empty: String, isEmpty: Bool,
                                        @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.caption).fontWeight(.semibold).foregroundStyle(.secondary).textCase(.uppercase)
            if isEmpty {
                Text(empty).foregroundStyle(.secondary)
            } else {
                content()
            }
        }
    }
}

/// The panel's place when it is hidden: one button that brings it back.
struct JourneyTab: View {
    let journey: Journey
    let onShow: () -> Void

    var body: some View {
        Button(action: onShow) { Image(systemName: "sidebar.right") }
            .buttonStyle(.borderless)
            .padding(8)
            .help("Show the project: \(journey.title)")
            .accessibilityLabel("Show the project \(journey.title)")
    }
}
