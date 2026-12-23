import AuraKit
import SwiftUI

/// make_plan's card (docs/orchestration.md T5): the goal, each step with its tool, what it waits for
/// and when it's done. Starting a plan approves its direction only, and the card says so: every step
/// that writes, runs code, searches the web, hands work to the Developer or sends still asks. Deny is
/// the default, as on every card.
struct PlanCard: View {
    let item: ChatStore.Item
    let plan: PlanProposal
    let store: ChatStore

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ReadAloudBadge(item: item, store: store)
                .padding(.bottom, 2)  // gap to the content = the card's 12-point padding
            Label("\(store.persona.name) wants to start a plan:", systemImage: "list.bullet.rectangle")
                .font(.subheadline.weight(.semibold))
            Text(plan.goal)
                .font(.callout.weight(.semibold))
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            if let intent = plan.intent {
                Text(verbatim: intent.summary)
                    .font(.callout)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let agreement = plan.agreement {
                PlanCardLines(title: "Includes", lines: agreement.includes)
                PlanCardLines(title: "Leaves alone", lines: agreement.excludes)
            }
            if let criteria = plan.criteria, !criteria.isEmpty {
                PlanCardLines(title: "Reached when", lines: criteria.map(\.line))
            }
            VStack(alignment: .leading, spacing: 8) {
                ForEach(plan.steps) { PlanStepRow(step: $0) }
            }
            .padding(10)
            .background(Color.black.opacity(0.08), in: .rect(cornerRadius: 8))
            if let learned = plan.learned, !learned.isEmpty {
                PlanCardLines(title: "From earlier plans, approved by you", lines: learned.map(\.line))
            }
            if let replaced = plan.replaces {
                Label("Replaces the plan still running: \(replaced.goal)", systemImage: "arrow.triangle.2.circlepath")
                    .font(.caption)
                    .foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text("Starting the plan doesn't approve its steps: each one that writes, runs code, searches the web, hands work to the Developer or sends still asks you first.")
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if let decisions = item.decisions {
                Label(decisions == [true] ? "Started" : ApprovalCard.outcome(decisions, elsewhere: item.answeredElsewhere),
                      systemImage: decisions.contains(true) ? "checkmark.circle" : "xmark.circle")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                HStack(spacing: 8) {
                    Spacer()
                    Button("Start Plan") { store.decide([true], on: item.id) }
                    Button("Deny") { store.decide([false], on: item.id) }
                        .keyboardShortcut(.defaultAction)
                }
                .controlSize(.regular)
            }
        }
        .padding(12)
        .background(.orange.opacity(0.10), in: .rect(cornerRadius: 12))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 12), color: .orange, intensity: 0.8)
        .padding(.leading, 32)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Plan card: \(plan.goal), \(plan.steps.count) steps")
    }
}

/// One part of the plan card's agreement: a title and its lines.
struct PlanCardLines: View {
    let title: String
    let lines: [String]

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                Text(verbatim: "• " + line)
                    .font(.callout)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// One step on the plan card: its number, what it does and its tool, then what it waits for and
/// when it counts as done.
struct PlanStepRow: View {
    let step: PlanProposal.Step

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(step.id)
                .font(.caption.monospaced().weight(.semibold))
                .foregroundStyle(.secondary)
                .frame(minWidth: 22, alignment: .leading)
            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(step.does).font(.callout)
                    Text(PlanTool.label(step.tool))
                        .font(.caption2.monospaced())
                        .padding(.horizontal, 5).padding(.vertical, 1)
                        .background(.quaternary, in: .capsule)
                }
                Text(details).font(.caption).foregroundStyle(.secondary)
            }
            .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var details: String {
        let waits = step.after.isEmpty ? "" : "After \(step.after.joined(separator: ", ")). "
        return waits + "Done when: \(step.doneWhen)"
    }
}

/// Above a card raised during a plan: which step of which plan the card is for (T6). Deny on the
/// card fails that step, and the steps that depend on it are blocked.
struct PlanStepBanner: View {
    let ref: PlanStepRef

    var body: some View {
        Label {
            Text("Step \(ref.index) of \(ref.total) of the plan “\(ref.goal)”: \(ref.does)")
                .fixedSize(horizontal: false, vertical: true)
        } icon: {
            Image(systemName: "list.bullet.rectangle")
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .padding(.leading, 44)
        .padding(.bottom, 4)
        .help("Deny fails this step, and the steps that depend on it won't run.")
    }
}

enum PlanTool {
    /// `think` is Aura's own work, with no tool call.
    static func label(_ tool: String) -> String { tool == "think" ? "Aura thinks" : tool }
}

/// A review step's card (T7): the results so far and Aura's note, with Continue or Stop. Stop is the
/// default, as Deny is on every card: it ends the plan and skips the steps left.
struct ReviewCard: View {
    static let tool = "review_step"
    let item: ChatStore.Item
    let store: ChatStore

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ReadAloudBadge(item: item, store: store)
                .padding(.bottom, 4)  // gap to the content = the card's 12-point padding
            Label("\(store.persona.name) asks you to review the plan so far:", systemImage: "checklist")
                .font(.subheadline.weight(.semibold))
            Text(item.actions.first?.description ?? "")
                .font(.callout)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            if let decisions = item.decisions {
                Label(Self.outcome(decisions, elsewhere: item.answeredElsewhere),
                      systemImage: decisions.isEmpty ? "clock" : decisions.contains(true) ? "checkmark.circle" : "stop.circle")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                HStack(spacing: 8) {
                    Spacer()
                    Button("Continue") { store.decide([true], on: item.id) }
                    Button("Stop Plan") { store.decide([false], on: item.id) }
                        .keyboardShortcut(.defaultAction)
                }
                .controlSize(.regular)
            }
        }
        .padding(12)
        .background(.orange.opacity(0.10), in: .rect(cornerRadius: 12))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 12), color: .orange, intensity: 0.8)
        .padding(.leading, 32)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Review card")
    }

    static func outcome(_ decisions: [Bool], elsewhere: String? = nil) -> String {
        if decisions == [true] { return "Continued" }
        if decisions == [false] { return "Plan stopped" }
        return ApprovalCard.outcome(decisions, elsewhere: elsewhere)
    }
}

/// The running plan, as one line above the chat box: its goal, how many steps are done, and the
/// step being worked on. Each step's status is in the tooltip. Continue (when Aura is idle and no
/// card waits) resumes the plan in a new turn; Stop ends it and skips what's left.
struct PlanProgressLine: View {
    let plan: ActivePlan
    let store: ChatStore

    /// The tooltip: each step with its state and what code made of its check.
    static func details(_ plan: ActivePlan) -> String {
        var lines: [String] = plan.steps.map { step in
            let mark = step.checkMark.isEmpty ? "" : " " + step.checkMark
            return "\(step.id) [\(step.status)\(mark)] \(step.does)"
        }
        if plan.replans > 0 { lines.append("Re-planned \(plan.replans) time(s).") }
        lines.append("✓ proved by code · ✗ check failed · ~ done, not proved")
        return lines.joined(separator: "\n")
    }

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "list.bullet.rectangle").foregroundStyle(.secondary)
            Text(plan.goal).lineLimit(1).truncationMode(.tail)
            Spacer(minLength: 8)
            if let current = plan.current {
                Text("\(current.id): \(current.does)")
                    .lineLimit(1).truncationMode(.tail)
                    .foregroundStyle(.secondary)
                    .layoutPriority(-1)
            }
            if plan.total > 0 {
                PlanStepProgressBar(steps: plan.steps)
                    .frame(width: 72)
                    .help(PlanStepProgressBar.summary(plan.steps))
            }
            Text("\(plan.done) of \(plan.total) done").monospacedDigit().foregroundStyle(.secondary)
            if plan.criteriaTotal > 0 {
                Text("\(plan.criteriaPassed) of \(plan.criteriaTotal) criteria pass")
                    .monospacedDigit().foregroundStyle(.secondary)
            }
            if store.canSend {
                Button("Continue") { store.continuePlan() }
                    .help("Ask Aura to go on with the plan")
            }
            if store.phase != .awaitingApproval {  // a card waits: its own Deny or Stop Plan answers it
                Button("Stop") { Task { await store.stopPlan() } }
                    .help("Stop the plan: the steps not finished are skipped")
            }
        }
        .buttonStyle(.bordered)  // the same buttons as the cards, at the line's size
        .controlSize(.small)
        .font(.caption)
        .padding(.horizontal, 14)
        .padding(.vertical, 6)
        .background(.ultraThinMaterial.opacity(0.6))
        .help(Self.details(plan))
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Plan running: \(plan.goal), \(plan.done) of \(plan.total) steps done, "
                            + "\(plan.criteriaPassed) of \(plan.criteriaTotal) criteria pass")
    }
}

/// Something the running plan needs that none of Aura's tools covers (the Creative Process T7). The
/// plan waits for the user's choice. Python and the Workshop each ask again on their own card.
struct PlanGapLine: View {
    let gap: ActivePlan.Gap
    let store: ChatStore

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "puzzlepiece.extension").foregroundStyle(.orange)
            Text("Not covered: \(gap.name)").fontWeight(.semibold)
            Text(gap.why).lineLimit(1).truncationMode(.tail).foregroundStyle(.secondary).layoutPriority(-1)
            Spacer(minLength: 8)
            Button("Use Python") { Task { await store.answerGap(gap, choice: "python") } }
                .help("Add a step that covers it with code in the sandbox. The code is shown on its own card first.")
            Button("Draft a skill") { Task { await store.answerGap(gap, choice: "workshop") } }
                .help("Add a step that drafts a skill in the Workshop. Its build and audit ask you as usual.")
            Button("Skip") { Task { await store.answerGap(gap, choice: "skip") } }
                .help("Leave it out of this plan.")
        }
        .buttonStyle(.bordered)
        .controlSize(.small)
        .font(.caption)
        .padding(.horizontal, 14)
        .padding(.vertical, 6)
        .background(.ultraThinMaterial.opacity(0.6))
        .accessibilityElement(children: .contain)
        .accessibilityLabel("The plan needs \(gap.name), which no tool covers: \(gap.why). Choose Python, a skill, or skip.")
    }
}

/// A plan that stopped itself and asks what to do (the Creative Process T4): its automatic retry and
/// re-plans ran out, or a card was denied. Re-plan proposes a new plan on the ordinary plan card.
struct PlanEscalatedLine: View {
    let plan: ActivePlan
    let store: ChatStore

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "exclamationmark.triangle").foregroundStyle(.orange)
            Text("Plan stopped: \(plan.goal)").lineLimit(1).truncationMode(.tail)
            Text(plan.escalated).lineLimit(1).truncationMode(.tail).foregroundStyle(.secondary).layoutPriority(-1)
            Spacer(minLength: 8)
            Text("\(plan.done) of \(plan.total) done").monospacedDigit().foregroundStyle(.secondary)
            if store.canSend {
                Button("Re-plan") { store.replanEscalated() }
                    .help("Ask Aura for a new plan toward the same goal. You approve it on the plan card first.")
            }
            Button("Dismiss") { store.dismissEscalated() }
                .help("Put this away. To change the request, type it in the chat box.")
        }
        .buttonStyle(.bordered)
        .controlSize(.small)
        .font(.caption)
        .padding(.horizontal, 14)
        .padding(.vertical, 6)
        .background(.ultraThinMaterial.opacity(0.6))
        .help(plan.escalated)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("The plan \(plan.goal) stopped itself: \(plan.escalated)")
    }
}

/// A truthful plan bar: each segment reflects the server-reported state of one step. A running
/// step is indeterminate because the protocol reports its state, not a fractional completion.
/// This keeps the UI from implying precision the server does not provide.
struct PlanStepProgressBar: View {
    let steps: [ActivePlan.Step]
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        HStack(spacing: 2) {
            ForEach(Array(steps.enumerated()), id: \.offset) { _, step in
                ZStack {
                    Capsule().fill(Self.color(for: step.status).opacity(0.28))
                    if step.status == "running" && !reduceMotion {
                        ProgressView()
                            .progressViewStyle(.linear)
                            .controlSize(.mini)
                            .tint(Self.color(for: step.status))
                            .padding(.horizontal, 1)
                    } else {
                        Capsule().fill(Self.color(for: step.status))
                            .opacity(step.status == "pending" ? 0.22 : 0.9)
                    }
                }
                .frame(maxWidth: .infinity)
                .help("\(step.id): \(Self.label(for: step.status)) — \(step.does)")
            }
        }
        .frame(height: 4)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Plan steps: \(Self.summary(steps))")
    }

    static func summary(_ steps: [ActivePlan.Step]) -> String {
        steps.map { "\($0.id) \(label(for: $0.status))" }.joined(separator: "; ")
    }

    static func label(for status: String) -> String {
        switch status {
        case "done": "done"
        case "running": "running"
        case "waiting": "waiting for approval"
        case "failed": "failed"
        case "blocked": "blocked"
        case "skipped": "skipped"
        case "pending": "pending"
        default: status.isEmpty ? "unknown" : status
        }
    }

    private static func color(for status: String) -> Color {
        switch status {
        case "done": .green
        case "running": .accentColor
        case "waiting": .orange
        case "failed": .red
        case "blocked": .purple
        case "skipped": .secondary
        case "pending": .secondary
        default: .secondary
        }
    }
}

/// What finished plans taught, in the Observer's Changes view: the user approves, changes or drops each
/// proposal, and can edit, retire or replace an entry later. Nothing is used before Approve.
struct ResolutionSection: View {
    let store: ResolutionStore
    @State private var open = true
    @State private var editing: Edit?

    struct Edit: Identifiable {
        let entry: ResolutionEntry
        let action: ResolutionAction
        var id: String { entry.id + action.rawValue }
    }

    var body: some View {
        DisclosureGroup(store.title, isExpanded: $open) {
            if let error = store.error {
                Text(DisplayNames.text(error)).font(.caption).foregroundStyle(.red)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            ForEach(store.list.pending) { row($0) }
            ForEach(store.list.entries) { row($0) }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .sheet(item: $editing) { ResolutionSheet(entry: $0.entry, action: $0.action, store: store) }
    }

    private func row(_ entry: ResolutionEntry) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: "\(entry.label): \(entry.text)")
                    .font(.callout)
                    .strikethrough(entry.state == "retired" || entry.state == "replaced")
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                Text(verbatim: note(entry)).font(.caption).foregroundStyle(entry.rests == true ? .orange : .secondary)
            }
            Spacer()
            buttons(entry)
        }
        .padding(.vertical, 3)
    }

    private func note(_ entry: ResolutionEntry) -> String {
        switch entry.state {
        case "proposed": "Waiting for you · \(entry.source)"
        case "approved" where entry.rests == true: "Not in use: its tool or model changed. Does it still hold? · \(entry.source)"
        case "approved" where entry.stopped == true: "Not in use: the session it came from was stopped · \(entry.source)"
        case "replaced": "Replaced by \(entry.replacedBy ?? "a newer entry") · \(entry.source)"
        case "retired": "Retired · \(entry.source)"
        default: entry.source
        }
    }

    @ViewBuilder private func buttons(_ entry: ResolutionEntry) -> some View {
        Group {
            if entry.state == "proposed" {
                Button("Approve") { decide(entry, .approve) }
                Button("Edit…") { editing = Edit(entry: entry, action: .approve) }
                Button("Drop") { decide(entry, .reject) }
            } else if entry.state == "approved" {
                if entry.rests == true { Button("Still True") { decide(entry, .keep) } }
                Button("Edit…") { editing = Edit(entry: entry, action: .edit) }
                Button("Replace…") { editing = Edit(entry: entry, action: .replace) }
                Button("Retire") { decide(entry, .retire) }
            }
        }
        .controlSize(.small)
    }

    private func decide(_ entry: ResolutionEntry, _ action: ResolutionAction) {
        Task { await store.decide(entry.id, action) }
    }
}

struct ResolutionSheet: View {
    let entry: ResolutionEntry
    let action: ResolutionAction
    let store: ResolutionStore
    @State private var text = ""
    @Environment(\.dismiss) private var dismiss

    private var title: String {
        switch action {
        case .approve where entry.isFinding: "The reviewer's reasons are filled in. Change or add to them, then approve"
        case .approve: "Change the entry, then approve it"
        case .replace: "Write the entry that replaces this one"
        default: "Edit the entry"
        }
    }

    /// One line; a finding has room for a reviewer's reasons (the server's own limits).
    static func prompt(_ entry: ResolutionEntry) -> String {
        entry.isFinding ? "The finding, at most 1,000 characters" : "One sentence, at most 300 characters"
    }

    static func fits(_ text: String, _ entry: ResolutionEntry) -> Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && text.count <= entry.limit
    }

    var body: some View {
        Form {
            Text(title).font(.headline)
            TextField(Self.prompt(entry), text: $text, axis: .vertical).lineLimit(entry.isFinding ? 4...14 : 2...6)
            if entry.isFinding {
                Text(verbatim: "\(text.count) of \(entry.limit) characters")
                    .font(.caption).foregroundStyle(text.count > entry.limit ? .red : .secondary)
            }
            if let error = store.error { Text(DisplayNames.text(error)).font(.caption).foregroundStyle(.red) }
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { dismiss() }
                Button(action == .approve ? "Approve" : "Save") {
                    Task { if await store.decide(entry.id, action, text: text) { dismiss() } }
                }
                .disabled(!Self.fits(text, entry))
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding()
        .frame(width: entry.isFinding ? 560 : 480)
        .onAppear { if action != .replace { text = entry.text } }
    }
}
