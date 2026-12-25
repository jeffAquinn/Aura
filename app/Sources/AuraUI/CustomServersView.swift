import AuraKit
import SwiftUI

/// Settings → Connections → Custom servers: the servers the user added by address, the form to add one,
/// and the Connection Card on which its tools are approved. Deny is the default answer on the card.
struct CustomServersPane: View {
    let store: CustomServersStore
    @State private var new = NewCustomServer()
    @State private var idEdited = false
    @State private var chosen: Set<String> = []

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                header
                if let review = store.review {
                    ConnectionCardView(store: store, review: review, chosen: $chosen)
                }
                servers
                if store.review == nil { addForm }
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .task { await store.load() }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Custom servers").font(.title3.weight(.semibold))
            Text("A server you add by its address. Aura reads the server's own list of tools and shows it to you before "
                 + "anything is loaded. Every call of such a tool asks first and shows exactly what is sent.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if store.list.state == "unreadable" {
                Label("The saved list couldn't be read, so no custom server is loaded. Adding a server starts a new list.",
                      systemImage: "exclamationmark.triangle.fill")
                    .font(.callout).foregroundStyle(.orange)
            }
            if let error = store.error {
                Label(error, systemImage: "exclamationmark.circle").font(.callout).foregroundStyle(.red)
            }
        }
    }

    @ViewBuilder private var servers: some View {
        if store.list.servers.isEmpty {
            Text(store.isOffline ? "Aura is offline." : store.loaded ? "No custom server yet." : "Loading the custom servers.")
                .font(.callout).foregroundStyle(.secondary)
        } else {
            VStack(alignment: .leading, spacing: 10) {
                ForEach(store.list.servers) { server in
                    ServerRow(server: server, busy: store.busy || store.review != nil,
                              review: { Task { await review(server) } }, remove: { Task { await store.remove(server.id) } })
                }
            }
        }
    }

    private var addForm: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Add a server").font(.headline)
            TextField("Name", text: $new.name)
                .onChange(of: new.name) { _, name in if !idEdited { new.id = NewCustomServer.suggestedID(from: name) } }
            TextField("Id (a short lower-case word; its tools are named id__tool)", text: $new.id)
                .onChange(of: new.id) { _, id in idEdited = id != NewCustomServer.suggestedID(from: new.name) }
            TextField("Address (https://…)", text: $new.url)
            SecureField("Token (only if the server needs one; kept in your Keychain)", text: $new.token)
            HStack {
                if let problem = new.problem, !new.name.isEmpty || !new.url.isEmpty {
                    Text(problem).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button("Check Server") {
                    Task {
                        chosen = []
                        if await store.add(new) { new = NewCustomServer(); idEdited = false }
                    }
                }
                .disabled(new.problem != nil || store.busy)
            }
        }
        .textFieldStyle(.roundedBorder)
    }

    /// A paused server is looked at again through the same audit, with the token it already has.
    private func review(_ server: CustomServer) async {
        chosen = []
        await store.add(NewCustomServer(name: server.name, id: server.id, url: server.url))
    }
}

private struct ServerRow: View {
    let server: CustomServer
    let busy: Bool
    let review: () -> Void
    let remove: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Image(systemName: server.isPaused ? "pause.circle.fill" : "checkmark.circle.fill")
                    .foregroundStyle(server.isPaused ? .orange : .green)
                VStack(alignment: .leading, spacing: 2) {
                    Text(server.name).font(.body.weight(.medium))
                    Text(server.url).font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                    Text(server.summary).font(.caption).foregroundStyle(server.isPaused ? .orange : .secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer()
                if server.isPaused { Button("Review Changes", action: review).controlSize(.small).disabled(busy) }
                Button("Remove", role: .destructive, action: remove).controlSize(.small).disabled(busy)
            }
            ForEach(server.changes) { change in ChangeLines(change: change) }
        }
        .padding(10)
        .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 8))
    }
}

/// One tool that differs from what was approved: its words before and after, as the server sent them.
private struct ChangeLines: View {
    let change: DefinitionChange

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(change.summary).font(.caption.weight(.semibold))
            if let before = change.before?.description, !before.isEmpty {
                Text("Approved: \(before)").font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
            }
            if let after = change.after?.description, !after.isEmpty {
                Text("Now: \(after)").font(.caption).textSelection(.enabled)
            }
        }
        .padding(.leading, 26)
        .fixedSize(horizontal: false, vertical: true)
    }
}

/// The Connection Card: what the audit found, every tool with the server's own words, and the answer.
private struct ConnectionCardView: View {
    let store: CustomServersStore
    let review: ConnectionReview
    @Binding var chosen: Set<String>

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if review.isRunning {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text(review.message.isEmpty ? "Checking the server." : review.message).font(.callout)
                }
            } else if review.isWaiting, let card = review.connection {
                waiting(card)
            } else {
                HStack {
                    Text(review.message).font(.callout).fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    Button("Done") { store.dismissReview() }
                }
            }
        }
        .padding(12)
        .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 10))
    }

    @ViewBuilder private func waiting(_ card: ConnectionCard) -> some View {
        Text(card.name).font(.headline)
        Text("It reaches one host only: \(card.host). Credential: \(card.credential).")
            .font(.callout).foregroundStyle(.secondary)
        if let report = review.report {
            ForEach(report.findings.filter { $0.severity != "pass" && $0.severity != "info" }, id: \.self) { finding in
                Label(finding.message, systemImage: finding.severity == "yellow" ? "exclamationmark.triangle" : "xmark.octagon.fill")
                    .font(.callout).foregroundStyle(finding.severity == "yellow" ? .orange : .red)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let scan = report.tests.first {
                Text("\(scan.name.prefix(1).uppercased() + scan.name.dropFirst()): \(scan.detail).")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        if !card.changes.isEmpty {
            Text("What differs from what you approved").font(.subheadline.weight(.semibold))
            ForEach(card.changes) { change in ChangeLines(change: change) }
        }
        Text("Pick the tools Aura may load (\(chosen.count) of \(card.limit) at most). The words are the server's own.")
            .font(.subheadline.weight(.semibold)).fixedSize(horizontal: false, vertical: true)
        ForEach(card.tools) { tool in
            Toggle(isOn: Binding(get: { chosen.contains(tool.name) },
                                 set: { on in if on { chosen.insert(tool.name) } else { chosen.remove(tool.name) } })) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(tool.prefixed).font(.system(.callout, design: .monospaced))
                    if !tool.description.isEmpty {
                        Text(tool.description).font(.caption).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    }
                    // Each argument as Aura's model will read it: nothing of the schema reaches the model unseen.
                    ForEach(tool.arguments) { argument in
                        Text(argument.line).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if !tool.claimsLine.isEmpty {
                        Text(tool.claimsLine + ". Aura doesn't rely on that: every call asks.").font(.caption).foregroundStyle(.secondary)
                    }
                    if !tool.available { Text("Can't be used: \(tool.why).").font(.caption).foregroundStyle(.orange) }
                }
            }
            .toggleStyle(.checkbox)
            .disabled(!tool.available || review.isBlocked)
        }
        let refusal = card.refusal(of: chosen, blocked: review.isBlocked)
        HStack {
            if let refusal { Text(refusal).font(.caption).foregroundStyle(.secondary) }
            Spacer()
            Button("Approve") { Task { await store.decide(approve: true, tools: chosen) } }
                .disabled(refusal != nil || store.busy)
            Button("Deny") { Task { await store.decide(approve: false) } }
                .keyboardShortcut(.defaultAction)  // Deny is the default answer
                .disabled(store.busy)
        }
    }
}
