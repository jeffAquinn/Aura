import AuraKit
import SwiftUI

/// Settings → Permissions (Sprint 7, phase 1; permissions-design.md): each of Aura's capabilities with
/// the user's own setting. Off: Aura doesn't have the tool. Ask: a card before each use. Allowed: it
/// runs. A choice the server doesn't offer isn't shown, and the row says why. Changes apply from
/// Aura's next turn. Only the user changes a setting here; Aura has no tool for it.
public struct PermissionsView: View {
    let store: PermissionStore
    @Environment(\.openWorkshop) private var openWorkshop
    @Environment(\.openConnections) private var openConnections

    public init(store: PermissionStore) { self.store = store }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider()
            if store.loaded {
                List {
                    ForEach(store.list.families) { family in
                        Section {
                            ForEach(family.rows) { row in PermissionRow(row: row, store: store) }
                        } header: {
                            familyHeader(family)
                        }
                    }
                }
                .listStyle(.inset)
            } else {
                Text(store.isOffline ? "Aura is offline." : "Loading the permissions.")
                    .foregroundStyle(.secondary).frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            Divider()
            footer
        }
        .frame(minWidth: 620, minHeight: 520)
        .task { await store.load() }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("What Aura may use").font(.title3.weight(.semibold))
            Text("Off: Aura doesn't have the tool. Ask: Aura shows you a card before each use. Allowed: it runs. "
                 + "Anything that writes, sends, creates, deletes or runs code always asks first and can't be set to Allowed.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if store.list.state == "unreadable" || store.list.state == "restored" {
                Label(store.list.state == "restored" ? PermissionList.restoredNote : store.list.summary,
                      systemImage: "exclamationmark.triangle.fill")
                    .font(.callout).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
            if store.list.held {
                Label("A security hold is active. You can tighten a setting now, and loosen it again once the hold is released.",
                      systemImage: "hand.raised.fill")
                    .font(.callout).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
            if let error = store.error {
                Label(error, systemImage: "xmark.octagon").font(.callout).foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(16)
    }

    private func familyHeader(_ family: PermissionList.Family) -> some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text(family.family).font(.headline)
                if !family.summary.isEmpty {
                    Text(family.summary).font(.caption).foregroundStyle(.secondary)
                }
            }
            Spacer()
            if family.family == "Skills" {
                Button("Workshop") { openWorkshop(nil) }.controlSize(.small)
            } else {
                if family.isAccount {  // connecting and disconnecting stays on the Connections page
                    Button("Connections") { openConnections(nil) }.controlSize(.small)
                }
                if family.changedCount > 0 {
                    Button("Reset") { Task { await store.reset(family.family) } }
                        .controlSize(.small).disabled(store.busy)
                }
            }
        }
        .padding(.vertical, 4)
    }

    private var footer: some View {
        HStack {
            Text(store.list.note.isEmpty ? store.list.summary : "\(store.list.summary) \(store.list.note)")
                .font(.caption).foregroundStyle(.secondary)
            Spacer()
            Button("Reset Everything to the Defaults") { Task { await store.reset(nil) } }
                .disabled(store.busy || (store.list.changedCount == 0 && store.list.state == "ok"))
        }
        .padding(12)
    }
}

/// One capability: its name, why a choice is missing if one is, and the choices the server offers.
struct PermissionRow: View {
    let row: PermissionList.Row
    let store: PermissionStore

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(row.capability).font(.system(.body, design: .monospaced))
                if row.isLocked {
                    Label(row.locked, systemImage: "lock.fill").font(.caption).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer()
            if row.isFixed {
                Text(PermissionList.label(row.setting)).foregroundStyle(.secondary)
            } else {
                Picker("Setting for \(row.capability)", selection: Binding(
                    get: { row.setting },
                    set: { chosen in Task { await store.set(row.capability, to: chosen) } })) {
                    ForEach(row.choices, id: \.self) { choice in Text(PermissionList.label(choice)).tag(choice) }
                }
                .pickerStyle(.segmented).labelsHidden().fixedSize().disabled(store.busy)
            }
        }
        .padding(.vertical, 2)
    }
}

// MARK: - opening the window from Settings and the menus

public struct OpenPermissionsAction: Sendable {
    private let handler: @MainActor @Sendable () -> Void

    public init(_ handler: @escaping @MainActor @Sendable () -> Void) {
        self.handler = handler
    }

    @MainActor public func callAsFunction() { handler() }
}

public extension EnvironmentValues {
    /// Provided by the app.
    @Entry var openPermissions = OpenPermissionsAction {}
}

/// Settings → Permissions: one line on what the user changed, and the button to the page.
struct PermissionsSection: View {
    let store: ChatStore
    @State private var summary = ""
    @Environment(\.openPermissions) private var openPermissions

    var body: some View {
        Section("Permissions") {
            HStack {
                Text(summary.isEmpty ? (store.transport == nil ? "Aura is offline." : "What Aura may use, tool by tool.") : summary)
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Spacer()
                Button("Manage…") { openPermissions() }.controlSize(.small)
            }
        }
        .task { summary = (try? await store.transport?.permissions())?.summary ?? "" }
    }
}
