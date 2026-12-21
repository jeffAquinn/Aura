import AuraKit
import SwiftUI

struct MomentsView: View {
    let store: ChatStore
    @Environment(\.dismiss) private var dismiss
    @State private var review: MomentReview?
    @State private var kind = "awe-ha"
    @State private var before = ""
    @State private var change = ""
    @State private var busy = false
    @State private var problem: String?
    @State private var deleting: MomentItem?
    @State private var tab = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label("Moments", systemImage: "lightbulb").font(.title2.bold())
                Spacer()
                if busy { ProgressView().controlSize(.small) }
                Button("Refresh", systemImage: "arrow.clockwise") { perform(.init("list")) }
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            if let problem { Text(problem).foregroundStyle(.orange) }
            if let review {
                if review.libraryUnavailable == true {
                    Text("Saved Moments unavailable. Check Vault permissions and local edits. Privacy controls still work.")
                        .foregroundStyle(.orange)
                }
                Picker("Section", selection: $tab) {
                    Text("Review (\(review.pending.count))").tag(0)
                    Text("Saved (\(review.saved.count))").tag(1)
                    Text("New").tag(2)
                    Text("Privacy").tag(3)
                }.pickerStyle(.segmented).labelsHidden()
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        switch tab {
                        case 2: creation
                        case 3: privacy
                        default:
                            let items = tab == 0 ? review.pending : review.saved
                            if items.isEmpty {
                                Text(tab == 0 ? "No suggestions to review. Add a Moment in New or check your Privacy settings." : "No saved Moments to display.")
                                    .foregroundStyle(.secondary)
                            }
                            ForEach(items) { item in row(item) }
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(4)
                }
            } else { Spacer() }
        }
        .padding(20).frame(width: 530, height: 480)
        .disabled(busy)
        .onAppear { perform(.init("list")) }
        .task {
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(30)) } catch { return }
                if tab == 0, !busy, problem == nil { perform(.init("list")) }
            }
        }
        .alert(item: $deleting) { item in
            Alert(title: Text("Delete this Moment and its Vault copy?"), primaryButton: .destructive(Text("Delete")) {
                perform(.init("delete", item: item))
            }, secondaryButton: .cancel())
        }
    }

    private var creation: some View {
        VStack(alignment: .leading, spacing: 14) {
            Picker("Kind", selection: $kind) {
                Text("Awe-ha").tag("awe-ha")
                Text("Breakthrough").tag("breakthrough")
            }
            TextField("Earlier understanding or obstacle", text: $before)
            TextField("What changed?", text: $change)
            Text("You’ll review this before saving. A reported breakthrough stays unverified.")
                .foregroundStyle(.secondary)
            Button("Review draft") { perform(.init("create", kind: kind, before: before, change: change)) }
                .disabled(before.isEmpty || change.isEmpty || max(before.count, change.count) > 1000)
        }.textFieldStyle(.roundedBorder)
    }

    private func option(_ key: WritableKeyPath<MomentOptions, Bool>) -> Binding<Bool> {
        Binding(get: { store.momentOptions[keyPath: key] }, set: { enabled in
            var options = store.momentOptions
            options[keyPath: key] = enabled
            if !options.recognition {
                options.personalized = false
                options.acoustic = false
            }
            perform(.init("configure", options: options))
        })
    }

    private var privacy: some View {
        VStack(alignment: .leading, spacing: 12) {
            Toggle("Permanent retention", isOn: option(\.permanent))
            Text("Automatically save new verified breakthroughs and Awe-ha Moments you acknowledge, including compressed Vault copies. When off, save individually. Turning this off keeps existing records.")
                .foregroundStyle(.secondary)
            Divider()
            Toggle("Suggest Moments from completed Mac turns and plan checks", isOn: option(\.recognition))
            Toggle("Compare with my recent expression patterns", isOn: option(\.personalized))
                .disabled(!store.momentOptions.recognition)
            Toggle("Analyze unedited dictation locally", isOn: option(\.acoustic))
                .disabled(!store.momentOptions.recognition)
            Text("Voice analysis measures pauses, pitch variation, energy, pace and fillers. Moments never saves audio. Personalization uses up to 24 samples per context.")
            Text("Changing recognition settings clears suggestions and baselines. Drafts expire after 15 minutes.")
            Button("Clear baselines and suggestions") { perform(.init("reset")) }
            Text("Open saved notes in Saved. Vault copies use lossless gzip compression. Saving does not change future prompts.")
        }.fixedSize(horizontal: false, vertical: true)
    }

    private func row(_ item: MomentItem) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("\(item.kind.capitalized) · \(item.validation) · \(item.observedAt.prefix(10))").font(.headline)
            Text(verbatim: item.previousState).foregroundStyle(.secondary)
            Text(verbatim: item.proposedChange)
            if !item.evidenceRefs.isEmpty {
                DisclosureGroup("Evidence") {
                    Text(verbatim: item.evidenceRefs.joined(separator: "\n")).font(.caption)
                }
            }
            HStack {
                if tab == 1 {
                    Button("Delete…", role: .destructive) { deleting = item }
                } else {
                    Button("Dismiss") { perform(.init("dismiss", item: item)) }
                    Spacer()
                    if item.validation == "unconfirmed" {
                        Button(store.momentOptions.permanent ? "Acknowledge and save" : "Yes, I understood something new") { perform(.init("acknowledge", item: item)) }
                    } else {
                        Button("Save and publish to Vault") { perform(.init("approve", item: item)) }
                    }
                }
            }
            Divider()
        }.textSelection(.enabled)
    }

    private func perform(_ decision: MomentDecision) {
        guard !busy else { return }
        busy = true
        problem = nil
        Task { @MainActor in
            defer { busy = false }
            do {
                guard let transport = store.transport else { throw AuraClientError.badResponse }
                let result = try await transport.moments(decision)
                review = result
                store.momentOptions = result.options
                if decision.action == "create" { tab = 0; before = ""; change = "" }
            } catch {
                problem = "Couldn’t update Moments. Refresh to check the current review."
            }
        }
    }
}
