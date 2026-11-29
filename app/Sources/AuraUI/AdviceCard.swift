import AuraKit
import SwiftUI

/// Model advice, shown with a plan card (docs/model-advice.md T6): the bottleneck in plain words and the
/// model, window and settings Aura recommends. Advice grants nothing: the plan card and every step's own
/// card still ask as usual. T7 adds "Use for this task" and "Use from now on".
struct AdviceCard: View {
    let item: ChatStore.Item
    let advice: ModelAdvice
    let store: ChatStore
    @Environment(\.openModels) private var openModels

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("\(store.persona.name) suggests another model setup for this task", systemImage: "gauge.with.dots.needle.67percent")
                .font(.subheadline.weight(.semibold))
            Text(advice.problem)
                .font(.callout)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            Text("Recommended: \(advice.recommendation)")
                .font(.callout.weight(.medium))
            Text(Self.effect(advice))
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if advice.leavesMac {
                Label(advice.private.map { "A cloud model: this conversation, which holds private data (\($0)), would be sent to its provider." }
                      ?? "A cloud model: this conversation would be sent to its provider.", systemImage: "icloud")
                    .font(.caption)
                    .foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let answer = item.adviceAnswer {
                Label(Self.answered(answer, advice), systemImage: "checkmark.circle")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                HStack(spacing: 8) {
                    Button("Model settings…") { openModels(.settings, model: advice.model) }
                        .buttonStyle(.link)
                        .font(.caption)
                        .help("Shows \(advice.model.model)'s settings; nothing changes until you save.")
                    Spacer()
                    if store.usingAdvice == advice.id { ProgressView().controlSize(.small) }
                    Button("Keep current") { store.keepCurrent(advice: advice.id) }
                    Button("Use from now on") { Task { await store.useAdvice(advice.id, scope: "role") } }
                        .help("Chat uses this model and these settings from now on (saved).")
                    // A cloud model sends this conversation off the Mac (R2): never the highlighted choice.
                    if advice.leavesMac {
                        useForTask.buttonStyle(.bordered)
                    } else {
                        useForTask.buttonStyle(.borderedProminent)
                    }
                }
                .controlSize(.regular)
                .disabled(store.usingAdvice != nil || !store.canAnswerAdvice)
            }
        }
        .padding(12)
        .background(.blue.opacity(0.08), in: .rect(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.blue.opacity(0.35), lineWidth: 0.75))
        .padding(.leading, 32)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Model advice")
    }

    private var useForTask: some View {
        Button("Use for this task") { Task { await store.useAdvice(advice.id, scope: "task") } }
            .help("Only for this task: Aura goes back to \(advice.current.model) when it's done.")
    }

    static func answered(_ answer: String, _ advice: ModelAdvice) -> String {
        switch answer {
        case "task": "Used for this task"
        case "role": "Chat uses \(advice.model.model) from now on"
        default: "Kept the current model"
        }
    }

    /// What the advice changes, in one line: the summaries saved, and a reload if it needs one.
    static func effect(_ advice: ModelAdvice) -> String {
        let times = { (n: Int) in n == 1 ? "once" : "\(n) times" }
        var line = advice.summariesAfter == 0
            ? "Aura wouldn't need to summarize its memory during this task (now: about \(times(advice.summariesNow)))."
            : "Aura would summarize its memory about \(times(advice.summariesAfter)) instead of \(times(advice.summariesNow))."
        if advice.reload {
            line += " Using it unloads \(advice.current.model) and loads \(advice.model.model): a few seconds."
        }
        return line
    }
}
