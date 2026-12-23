import AuraKit
import SwiftUI

/// The Workshop: where the user, as Chief Auditor, reviews and decides on new skills.
public struct WorkshopView: View {
    let store: WorkshopStore
    let openWorkstation: () -> Void
    @State private var sheet: BuildSheetRequest?
    @State private var uninstalling: UninstallRequest?  // waits for the user's yes

    public init(store: WorkshopStore, openWorkstation: @escaping () -> Void = {}) {
        self.store = store
        self.openWorkstation = openWorkstation
    }

    public var body: some View {
        AuraThemedPage {
        NavigationSplitView {
            WorkshopSidebar(store: store, onBuild: { sheet = BuildSheetRequest(improve: $0) },
                            onUninstall: { uninstalling = UninstallRequest(skill: $0) })
                .navigationSplitViewColumnWidth(min: 240, ideal: 280)
        } detail: {
            VStack(spacing: 0) {
                if let unrecorded = Self.detailNotice(for: store) {
                    // Where the closed card was, never below the sidebar's fold (Aura, 2026-12-13)
                    Label(unrecorded, systemImage: "exclamationmark.triangle").foregroundStyle(.orange).font(.caption)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(10)
                }
                if let build = store.selectedBuild {
                    BuildView(build: build,
                              onStop: { Task { await store.stopBuild(build.id) } },
                              onReview: { store.review(build) })
                } else if let task = store.selected {
                    AuditCardView(task: task,
                                  onDecide: { approve in Task { await store.decide(approve: approve) } },
                                  onCancel: { Task { await store.cancelAudit(task.id) } },
                                  onClean: { Task { await store.cleanCopy(task.id) } }, isCleaning: store.isCleaning,
                                  onRequest: { finding in Task { await store.requestModule(finding) } })
                } else if let cleaned = store.cleaned {
                    CleanCopyCard(cleaned: cleaned, onClose: { store.closeCleaned() })
                } else {
                    ContentUnavailableView(
                        "Nothing selected",
                        systemImage: "checkmark.shield",
                        description: Text("Have a Developer build a skill, audit a Workstation agent candidate, or ask Aura."))
                }
            }
            .toolbar {
                ToolbarItem {
                    Button { sheet = BuildSheetRequest(improve: nil) } label: { Label("New Skill", systemImage: "plus") }
                        .help("Have Claude Code or Codex build a new skill")
                }
                ToolbarItem {
                    Button("Open Workstation…", action: openWorkstation)
                        .help("Manage Workstation agent records and candidate imports")
                }
            }
            .safeAreaInset(edge: .top, spacing: 0) {
                let pending = SkillAlert.pending(store.alerts)
                if !pending.isEmpty {
                    VStack(spacing: 8) {
                        ForEach(pending) { alert in
                            AlertBanner(alert: alert,
                                        onKeep: { Task { await store.keep(alert.skill) } },
                                        onUninstall: alert.skill == SkillInfo.builtinSession ? nil
                                            : { uninstalling = UninstallRequest(skill: alert.skill) })
                        }
                    }
                    .padding(12)
                    .background(.bar)
                }
            }
        }
        .sheet(item: $sheet) { request in NewBuildSheet(store: store, improve: request.improve, draft: request.draft) }
        .sheet(item: $uninstalling) { request in
            UninstallSheet(skill: request.skill) { Task { await store.uninstall(request.skill) } }
        }
        .onChange(of: store.draft) { _, draft in  // a HOL blueprint's gap asked for this skill
            guard let draft else { return }
            sheet = BuildSheetRequest(improve: nil, draft: draft)
            store.draft = nil
        }
        .onAppear {
            if let draft = store.draft { sheet = BuildSheetRequest(improve: nil, draft: draft); store.draft = nil }
        }
        .task { await store.refresh() }
        }
    }
}

struct WorkshopSidebar: View {
    let store: WorkshopStore
    let onBuild: (String?) -> Void  // nil: a new skill; a name: improve that installed skill
    let onUninstall: (String) -> Void  // asks the user first (UninstallSheet)

    private var selection: Binding<String?> {
        Binding(get: { store.selectedBuildID ?? store.selectedTaskID },
                set: { id in
                    if let id { store.select(id) } else { store.selectedBuildID = nil; store.selectedTaskID = nil }
                })
    }

    private var installedSkills: [SkillInfo] {
        store.skills.filter { $0.status == "approved" }
    }

    var body: some View {
        List(selection: selection) {
            if !store.recovery.isEmpty {
                Section("Interrupted by a restart") {
                    ForEach(store.recovery) { item in RecoveryRow(item: item, store: store) }
                }
            }
            Section {
                if store.builds.isEmpty { Text("None yet").foregroundStyle(.secondary) }
                ForEach(store.builds) { build in BuildRow(build: build).tag(Optional(build.id)) }
            } header: {
                HStack {
                    Text("Builds")
                    Spacer()
                    Button("New Skill…") { onBuild(nil) }.buttonStyle(.link).font(.caption)
                }
            }
            Section("Audits") {
                if store.visibleTasks.isEmpty { Text("None yet").foregroundStyle(.secondary) }
                ForEach(store.visibleTasks) { task in
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(WorkshopWording.title(task))
                                .font(.body.weight(.medium))
                            Text(task.isRunning ? (task.phase ?? task.message) : stageLabel(task))
                                .font(.caption).foregroundStyle(.secondary)
                            if task.kind == "skill_edit" {
                                Text("Installed copy changed; candidate is in the Governor audit")
                                    .font(.caption2).foregroundStyle(.orange).lineLimit(2)
                            }
                            if task.isRunning, let progress = task.progress {
                                ProgressView(value: Double(progress), total: 100).controlSize(.small)
                            }
                        }
                        Spacer()
                        if task.isRunning { ProgressView().controlSize(.small) }
                        else if let risk = task.report?.risk { RiskBadge(risk: risk, compact: true) }
                    }
                    .tag(Optional(task.id))
                }
            }
            Section("Skills Inbox") {
                if store.inbox.isEmpty { Text("Empty").foregroundStyle(.secondary) }
                ForEach(store.inbox) { item in
                    HStack {
                        if store.requestedSkill == item.name {
                            Image(systemName: "arrow.right.circle.fill").foregroundStyle(.orange)
                                .help("A HOL blueprint asked for this skill. Audit it, then approve it to use it.")
                        }
                        VStack(alignment: .leading, spacing: 2) {
                            Text(item.name)
                            Text(item.error ?? item.purpose).font(.caption).foregroundStyle(item.error == nil ? Color.secondary : Color.orange).lineLimit(2)
                            if let note = item.note { Text(note).font(.caption).foregroundStyle(.orange) }
                        }
                        Spacer()
                        Button("Audit") { Task { await store.propose(item.name) } }
                            .controlSize(.small)  // an invalid one too: its card says what is wrong
                    }
                }
            }
            Section("Installed skills") {
                if installedSkills.isEmpty { Text("None").foregroundStyle(.secondary) }
                ForEach(installedSkills) { skill in
                    if store.requestedSkill == skill.name {
                        Label("A HOL blueprint asked for \(skill.name). Enable it, or clear its flag, to use it.",
                              systemImage: "arrow.right.circle.fill")
                            .font(.caption).foregroundStyle(.orange)
                    }
                    if let flag = skill.flag {
                        HStack {
                            Image(systemName: "exclamationmark.shield.fill").foregroundStyle(.red)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("\(skill.name) \(skill.version)")
                                Text("Switched off: \(flag.findings.first?.message ?? "flagged by the Continuous Audit")")
                                    .font(.caption).foregroundStyle(.red).lineLimit(2)
                            }
                            Spacer()
                            if skill.canUninstall {
                                Button("Uninstall…", role: .destructive) { onUninstall(skill.name) }
                                    .controlSize(.small)
                            }
                        }
                    } else {
                        VStack(alignment: .leading, spacing: 5) {
                            HStack {
                                Toggle(isOn: Binding(get: { skill.enabled }, set: { on in Task { await store.setEnabled(skill.name, on) } })) {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text("\(skill.name) \(skill.version)")
                                        Text(skill.status == "approved" ? skill.purpose : "Not loaded: \(skill.status)")
                                            .font(.caption).foregroundStyle(.secondary).lineLimit(2)
                                    }
                                }
                                .disabled(skill.status != "approved")
                                if skill.hol == true {
                                    Label("HOL declared", systemImage: "checkmark.shield")
                                        .font(.caption2).foregroundStyle(.secondary)
                                } else {
                                    Button("Prepare HOL…") { Task { await store.prepareHOLSession(skill.name) } }
                                        .controlSize(.small)
                                        .disabled(skill.status != "approved" || skill.loaded != true)
                                        .help("Stage this installed skill in Skills Inbox for the normal audit and human approval flow")
                                }
                                Button("Audit again") { Task { await store.auditAgain(skill.name) } }
                                    .controlSize(.small)
                                    .disabled(skill.status != "approved" || skill.loaded != true)
                                    .help("Run the audit on this installed skill as it is. Approving its card makes the approval anew and installs nothing.")
                                if skill.canUninstall {
                                    Button("Uninstall…", role: .destructive) { onUninstall(skill.name) }
                                        .controlSize(.small)
                                        .help("Remove this skill from Aura's live skills")
                                }
                            }
                            if skill.hol == true {
                                Text("This live version declares a governed HOL session and will appear in HOL when it is approved, enabled, and unchanged.")
                                    .font(.caption2).foregroundStyle(.secondary).lineLimit(3)
                            } else if skill.loaded != true {
                                Text("Enable this approved skill before preparing it as an HOL session.")
                                    .font(.caption2).foregroundStyle(.secondary).lineLimit(2)
                            }
                        }
                        .contextMenu {
                            Button("Improve with a Developer…") { onBuild(skill.name) }
                                .disabled(skill.status != "approved")
                        }
                    }
                }
            }
            if let s = store.status {
                Section("System") {
                    LabeledContent("Model", value: "\(s.model) · \(s.modelLoaded == true ? "loaded" : "idle")")
                    LabeledContent("Server memory", value: "\(s.serverMemoryMb) MB")
                    LabeledContent("Sandbox (Docker)", value: s.docker ? "running" : "not running")
                    LabeledContent("Skills", value: "\(s.skills.enabled) of \(s.skills.installed) on")
                    if let clock = s.continuousAudit {
                        SecurityCheckRow(clock: clock) { Task { await store.checkNow() } }
                    }
                }
                .font(.callout)
            }
            if let report = store.scout {
                Section("Improvement Scout") { ScoutSection(report: report, store: store) }
                    .font(.callout)
            }
            if let error = store.lastError {
                Label(error, systemImage: "exclamationmark.triangle").foregroundStyle(.orange).font(.caption)
            }
            if let notice = store.lastNotice {
                Label(notice, systemImage: "checkmark.circle").foregroundStyle(.green).font(.caption)
            }
        }
        .listStyle(.sidebar)
    }

    private func stageLabel(_ task: TaskInfo) -> String {
        switch task.stage {
        case "staging": "Creating a shadow project…"
        case "auditing": "Running the Governor's checks…"
        case "awaiting": task.report?.blocked == true ? "Blocked" : "Awaiting your decision"
        case "deployed": "Deployed"
        case "approved": "Approved: run the command on its card"
        case "rejected": "Rejected"
        default: "Couldn't finish"
        }
    }
}

/// The Continuous Audit's question, when an installed skill turns red.
/// Work a restart cut short: what it was, what happened, and the user's choices.
struct RecoveryRow: View {
    let item: RecoveryItem
    let store: WorkshopStore

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Label(item.title, systemImage: "arrow.clockwise.circle")
                .font(.body.weight(.medium))
                .foregroundStyle(.orange)
            Text(item.message).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if item.scratchKept {
                Text("Its working files are kept for a day, for diagnosis.").font(.caption2).foregroundStyle(.tertiary)
            }
            HStack {
                if item.actions.contains("retry") {
                    Button("Retry") { Task { await store.retry(item.id) } }
                }
                Button("Dismiss") { Task { await store.dismissRecovery(item.id) } }
            }
            .buttonStyle(.link)
            .font(.caption)
        }
        .padding(.vertical, 2)
    }
}

struct UninstallRequest: Identifiable {
    let skill: String
    var id: String { skill }
}

/// The user's yes before a skill is removed. Cancel is the default button, like an approval card's
/// Deny: Return and Escape both keep the skill.
struct UninstallSheet: View {
    let skill: String
    let onUninstall: () -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Uninstall \(skill)?").font(.headline)
            Text("This deletes \(skill) from Aura's live skills and forgets its approval. Aura can't use it afterwards. "
                 + "It can't be undone here: to have it back, it goes through the Skills Inbox and an audit again.")
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Uninstall", role: .destructive) { onUninstall(); dismiss() }
                Button("Cancel", role: .cancel) { dismiss() }
                    .keyboardShortcut(.defaultAction)
            }
        }
        .padding(20)
        .frame(width: 420)
    }
}

struct AlertBanner: View {
    let alert: SkillAlert
    let onKeep: () -> Void
    let onUninstall: (() -> Void)?  // nil for the built-in session, which is never uninstalled

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: "exclamationmark.shield.fill").font(.title2).foregroundStyle(.red)
            VStack(alignment: .leading, spacing: 4) {
                Text(alert.message).font(.callout.weight(.semibold)).fixedSize(horizontal: false, vertical: true)
                ForEach(alert.findings, id: \.self) { FlagRow(finding: $0) }
                Text("It's switched off until you decide.").font(.caption).foregroundStyle(.secondary)
            }
            Spacer(minLength: 12)
            Button("Keep Disabled", action: onKeep)
            if let onUninstall { Button("Uninstall…", role: .destructive, action: onUninstall) }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.red.opacity(0.10), in: .rect(cornerRadius: 10))
    }
}

/// When installed skills were last re-checked against PyPI and OSV, and a way to check now.
/// What the Improvement Scout suggests improving next (improvement-scout-design.md). It proposes and never
/// applies: "Copy as a Goal" hands the user a goal for Trinity or the HOL Terminal, and nothing is started here.
struct ScoutSection: View {
    let report: ScoutReport
    let store: WorkshopStore
    @State private var open = false
    @State private var copied: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(verbatim: report.summary)
                Spacer()
                Menu("Sources") {
                    ForEach(report.sources ?? [], id: \.self) { source in
                        Toggle(report.record(of: source),
                               isOn: Binding(get: { report.isOn(source) },
                                             set: { on in Task { await store.switchScoutSource(source, on: on) } }))
                    }
                }
                .controlSize(.small).fixedSize()
                .help("What you did with each source's suggestions so far. Untick one that keeps producing noise.")
            }
            Text("The Scout reads Aura's own code and records and proposes. It never changes anything.")
                .font(.caption).foregroundStyle(.secondary)
            if !report.items.isEmpty {
                DisclosureGroup("Suggestions, the most worthwhile first", isExpanded: $open) {
                    ForEach(report.items.prefix(12)) { item in row(item) }
                    if report.items.count > 12 {
                        Text(verbatim: "and \(report.items.count - 12) more, in Resolution/Improvement_Report.md in your Vault")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            if let left = report.leftOut, !left.isEmpty {
                Text(verbatim: "Couldn't be read this time: \(left.keys.sorted().joined(separator: ", "))")
                    .font(.caption).foregroundStyle(.orange)
            }
        }
    }

    private func row(_ item: ScoutReport.Item) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: item.title).font(.callout).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                Text(verbatim: Self.note(item)).font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                if !item.check.isEmpty {
                    Text(verbatim: item.check).font(.caption.monospaced()).foregroundStyle(.secondary)
                        .lineLimit(2).textSelection(.enabled)
                }
            }
            Spacer()
            Button(copied == item.key ? "Copied" : "Copy as a Goal") {
                Task {
                    guard let goal = await store.pickScoutItem(item.key) else { return }
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(goal, forType: .string)
                    copied = item.key
                }
            }
            .help("Copies a goal for this item, with its evidence and draft check. Give it to Aura or the HOL Terminal to plan: nothing starts here.")
            Button("Dismiss") { Task { await store.dismissScoutItem(item.key) } }
                .help("Leaves the report and is not suggested again. Counted for its source.")
        }
        .controlSize(.small)
        .padding(.vertical, 2)
    }

    static func note(_ item: ScoutReport.Item) -> String {
        let picked = item.adopted == true ? " · you picked it" : ""
        return "\(item.source) · rank \(item.rank.formatted())\(picked) · \(item.evidence.joined(separator: "; "))"
    }
}

struct SecurityCheckRow: View {
    let clock: AuditClock
    let onCheck: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Text("Security check")
                Spacer()
                if clock.running {
                    ProgressView().controlSize(.small)
                } else {
                    Button("Check now", action: onCheck).controlSize(.small)
                }
            }
            Group {
                if let date = clock.lastChecked {
                    Text("Last checked \(date, format: .relative(presentation: .named))")
                } else {
                    Text("Not checked yet")
                }
            }
            .font(.caption).foregroundStyle(.secondary)
            if let error = clock.lastError {
                Text("Couldn't check: \(error)").font(.caption).foregroundStyle(.orange).lineLimit(2)
            }
            if let own = clock.own {
                // Aura's own packages run on this Mac outside any sandbox. A finding here switches nothing off:
                // upgrading a package is the user's decision.
                Text(verbatim: own.summary).font(.caption)
                    .foregroundStyle(own.hasFindings ? .orange : .secondary)
                ForEach((own.vulnerable ?? []).prefix(8)) { package in
                    Text(verbatim: package.line).font(.caption.monospaced()).foregroundStyle(.orange)
                        .lineLimit(2).textSelection(.enabled)
                }
                if (own.vulnerable ?? []).count > 8 {
                    Text(verbatim: "and \((own.vulnerable ?? []).count - 8) more, in the audit log")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }
}

/// Green / yellow / red, from the rules only.
struct RiskBadge: View {
    let risk: String
    var compact = false

    var body: some View {
        Label(compact ? label.components(separatedBy: " ").first ?? label : label, systemImage: icon)
            .font(compact ? .caption2.weight(.semibold) : .callout.weight(.semibold))
            .padding(.horizontal, compact ? 6 : 10)
            .padding(.vertical, compact ? 2 : 5)
            .foregroundStyle(.white)
            .background(color, in: .capsule)
    }

    private var color: Color { risk == "red" ? .red : risk == "yellow" ? .orange : .green }
    private var icon: String { risk == "red" ? "xmark.shield.fill" : risk == "yellow" ? "exclamationmark.shield.fill" : "checkmark.shield.fill" }
    private var label: String { risk == "red" ? "High risk" : risk == "yellow" ? "Medium risk" : "Low risk" }
}

/// The Audit Card: what the rules verified, what the candidate merely claims, the tests, the diff.
struct AuditCardView: View {
    let task: TaskInfo
    let onDecide: (Bool) -> Void
    let onCancel: () -> Void
    let onClean: () -> Void
    let isCleaning: Bool
    let onRequest: ((Finding) -> Void)?
    @State private var file = 0

    init(task: TaskInfo, onDecide: @escaping (Bool) -> Void, onCancel: @escaping () -> Void = {},
         onClean: @escaping () -> Void = {}, isCleaning: Bool = false, onRequest: ((Finding) -> Void)? = nil) {
        self.onRequest = onRequest
        self.onClean = onClean
        self.isCleaning = isCleaning
        self.task = task
        self.onDecide = onDecide
        self.onCancel = onCancel
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if let origin = task.origin { BuiltByCard(origin: origin) }
                    if let report = task.report {
                        AuditFindings(report: report, onRequest: onRequest)
                        if let diff = task.diff, !diff.isEmpty {
                            ChangesView(diff: diff, file: $file)
                        }
                    } else {
                        auditProgress
                    }
                }
                .padding(20)
            }
            if task.awaitsDecision { Divider(); decisionBar }
        }
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 12) {
            Image(systemName: task.kind == "agent" ? "person.crop.circle.badge.checkmark"
                  : task.kind == "field_note" ? "note.text.badge.plus"
                  : task.kind == "module" ? "shippingbox.fill" : "puzzlepiece.extension.fill")
                .font(.title2).foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text("\(task.skill) \(task.report?.version ?? "")").font(.title3.weight(.semibold))
                Text(task.message).font(.callout).foregroundStyle(.secondary)
            }
            Spacer()
            if let risk = task.report?.risk { RiskBadge(risk: risk) }
        }
        .padding(20)
    }

    @ViewBuilder
    private var auditProgress: some View {
        if task.isRunning {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    ProgressView().controlSize(.small)
                    Text(task.phase ?? task.message).foregroundStyle(.secondary)
                    Spacer()
                    if let progress = task.progress { Text("\(progress)%").monospacedDigit().foregroundStyle(.secondary) }
                }
                if let progress = task.progress {
                    ProgressView(value: Double(progress), total: 100)
                } else {
                    ProgressView()
                }
                Button("Cancel Audit", role: .destructive, action: onCancel)
                    .controlSize(.small)
                    .disabled(task.phase == "Cancelling")
            }
        } else if task.stage == "failed", let error = task.error {
            Label(error, systemImage: "exclamationmark.triangle.fill")
                .foregroundStyle(.orange).textSelection(.enabled)
        } else {
            Text(task.message).foregroundStyle(.secondary)
        }
    }

    private var decisionBar: some View {
        HStack {
            if task.report?.blocked == true {
                Label(WorkshopWording.blocked(kind: task.kind), systemImage: "nosign").foregroundStyle(.red)
            } else {
                Text(WorkshopWording.waiting(kind: task.kind)).font(.callout).foregroundStyle(.secondary)
            }
            Spacer()
            if task.report?.blocked == true, task.kind != "field_note", task.kind != "module" {
                Button(isCleaning ? "Cleaning…" : "Make a Clean Copy", action: onClean)
                    .disabled(isCleaning)
                    .help("Remove what can be removed safely, put the copy in the inbox for a new audit, and move the flagged one to the Trash.")
            }
            Button(WorkshopWording.approve(kind: task.kind)) { onDecide(true) }
                .disabled(task.report?.blocked != false)
            Button("Reject", role: .destructive) { onDecide(false) }
                .keyboardShortcut(.defaultAction)  // Return rejects: deploying takes a deliberate click
        }
        .padding(16)
    }
}

struct AuditFindings: View {
    let report: AuditReportInfo
    var onRequest: ((Finding) -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if report.findings.contains(where: \.isFlag) {
                Card {
                    VStack(alignment: .leading, spacing: 14) {
                        ForEach(report.findings.filter(\.isFlag), id: \.self) { FlagRow(finding: $0, onRequest: onRequest) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } title: {
                    Label(report.findings.contains(where: \.blocks) ? "Why this can't be used yet" : "Look at this before you approve",
                          systemImage: "flag.fill").font(.headline)
                }
            }
            if report.findings.contains(where: { !$0.isFlag }) {
                Card {
                    VStack(alignment: .leading, spacing: 6) {
                        ForEach(report.findings.filter { !$0.isFlag }, id: \.self) { f in
                            HStack(alignment: .firstTextBaseline, spacing: 8) {
                                Image(systemName: icon(f.severity)).foregroundStyle(color(f.severity)).frame(width: 16)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(f.message).font(.callout)
                                    if !f.detail.isEmpty {
                                        Text(f.detail).font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                                    }
                                }
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } title: {
                    Label("Verified by rules", systemImage: "checkmark.seal").font(.headline)
                }
            }
            Card {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(report.tests, id: \.self) { t in
                        Label(t.name.replacingOccurrences(of: "_", with: " "), systemImage: t.status == "passed" ? "checkmark.circle.fill" : "xmark.circle.fill")
                            .foregroundStyle(t.status == "passed" ? Color.green : Color.red)
                            .font(.callout)
                    }
                    if let summary = report.suite.summary {
                        Label("Aura's existing suite: \(summary)", systemImage: (report.suite.failed ?? 0) == 0 ? "checkmark.circle" : "xmark.circle")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                    if report.tests.isEmpty { Text("Not run (blocked earlier).").font(.callout).foregroundStyle(.secondary) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } title: {
                Label("Tests (in the sandbox and the shadow project)", systemImage: "testtube.2").font(.headline)
            }
            Card {
                Text(report.purpose.isEmpty ? "No purpose given." : report.purpose)
                    .font(.callout)
                    .frame(maxWidth: .infinity, alignment: .leading)
            } title: {
                Label("Stated purpose (from the manifest; unverified)", systemImage: "quote.bubble").font(.headline)
            }
        }
    }

    private func icon(_ severity: String) -> String {
        switch severity {
        case "pass": "checkmark.circle.fill"
        case "yellow": "exclamationmark.triangle.fill"
        case "red", "reject": "xmark.octagon.fill"
        default: "info.circle"
        }
    }

    private func color(_ severity: String) -> Color {
        severity == "pass" ? .green : severity == "yellow" ? .orange : ["red", "reject"].contains(severity) ? .red : .secondary
    }
}

/// One flag: what was found and where, why it can't be used, and how to fix it.
struct FlagRow: View {
    let finding: Finding
    var onRequest: ((Finding) -> Void)?

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: finding.blocks ? "xmark.octagon.fill" : "exclamationmark.triangle.fill")
                .foregroundStyle(finding.blocks ? Color.red : Color.orange).frame(width: 16)
            VStack(alignment: .leading, spacing: 3) {
                Text(finding.message.prefix(1).uppercased() + finding.message.dropFirst()).font(.callout.weight(.semibold))
                if !finding.detail.isEmpty {
                    Text(finding.detail).font(.caption.monospaced()).foregroundStyle(.secondary)
                }
                if let why = finding.why, !why.isEmpty { Text("**Why:** \(why)").font(.callout) }
                if let fix = finding.fix, !fix.isEmpty { Text("**To fix it:** \(fix)").font(.callout) }
                if let onRequest, let wanted = finding.requested {
                    Button("Request \(wanted.name) \(wanted.version)".trimmingCharacters(in: .whitespaces)) { onRequest(finding) }
                        .controlSize(.small)
                        .help("Audit this module once. You then decide whether every skill may use it.")
                }
            }
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// What a clean copy changed, and what is left for a person or a Developer to repair.
struct CleanCopyCard: View {
    let cleaned: CleanCopyInfo
    let onClose: () -> Void

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Label("Clean copy of \(cleaned.name)", systemImage: "sparkles").font(.title3.weight(.semibold))
                Text(cleaned.remaining.isEmpty
                     ? "It is in the inbox. It isn't approved: start its audit when you're ready. \(cleaned.original ?? "")"
                     : "It is in the inbox, and still needs the repairs below before it can pass. \(cleaned.original ?? "")")
                    .font(.callout).foregroundStyle(.secondary)
                Card {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(cleaned.removed, id: \.self) { Text($0).font(.callout).textSelection(.enabled) }
                        if cleaned.removed.isEmpty { Text("Nothing could be removed by rule.").font(.callout) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } title: {
                    Label("Removed", systemImage: "trash").font(.headline)
                }
                if let installed = cleaned.installed, !installed.isEmpty {
                    Card {
                        Text(installed).font(.callout).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                    } title: {
                        Label("The installed copy", systemImage: "shippingbox").font(.headline)
                    }
                }
                if !cleaned.remaining.isEmpty {
                    Card {
                        VStack(alignment: .leading, spacing: 14) {
                            ForEach(cleaned.remaining, id: \.self) { FlagRow(finding: $0) }
                            Button("Copy Repair Brief") {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(cleaned.brief, forType: .string)
                            }
                            .help("For a skill: paste it into New Skill, and Claude Code or Codex writes it again without what was flagged. "
                                  + "For an agent: it says what to change in its file.")
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    } title: {
                        Label("Still to repair", systemImage: "wrench.and.screwdriver").font(.headline)
                    }
                }
                Button("Done", action: onClose).keyboardShortcut(.defaultAction)
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// A titled section, drawn in SwiftUI (renders everywhere, matches the glass style).
struct Card<Content: View, Title: View>: View {
    @ViewBuilder let content: Content
    @ViewBuilder let title: Title

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            title
            content
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.primary.opacity(0.05), in: .rect(cornerRadius: 10))
    }
}

/// Side-by-side diff: before on the left, after on the right.
struct ChangesView: View {
    let diff: [FileDiff]
    @Binding var file: Int

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Label("Proposed changes", systemImage: "doc.text.magnifyingglass").font(.headline)
                Spacer()
                Picker("File", selection: $file) {
                    ForEach(Array(diff.enumerated()), id: \.offset) { i, d in Text("\(d.file) (\(d.status))").tag(i) }
                }
                .labelsHidden()
                .frame(maxWidth: 260)
            }
            if diff.indices.contains(file) {
                DiffTable(diff: diff[file])
            }
        }
    }
}

struct DiffTable: View {
    let diff: FileDiff

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                Text("Before").frame(maxWidth: .infinity, alignment: .leading)
                Text("After").frame(maxWidth: .infinity, alignment: .leading)
            }
            .font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            .padding(.horizontal, 8).padding(.vertical, 4)
            ForEach(Array(diff.rows.enumerated()), id: \.offset) { _, row in
                HStack(spacing: 1) {
                    cell(row.left, highlight: row.kind == "removed" ? .red : row.kind == "changed" ? .orange : nil)
                    cell(row.right, highlight: row.kind == "added" ? .green : row.kind == "changed" ? .orange : nil)
                }
            }
            if diff.status == "binary" {
                Text("Binary file: not shown").font(.caption).foregroundStyle(.secondary).padding(8)
            }
        }
        .font(.system(.caption, design: .monospaced))
        .background(Color.primary.opacity(0.04), in: .rect(cornerRadius: 8))
        .textSelection(.enabled)
    }

    private func cell(_ text: String?, highlight: Color?) -> some View {
        Text(text ?? " ")
            .lineLimit(1)
            .truncationMode(.tail)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 8)
            .padding(.vertical, 1)
            .background(text == nil ? Color.primary.opacity(0.03) : (highlight?.opacity(0.18) ?? Color.clear))
    }
}

extension WorkshopView {
    /// What the detail pane says at its top: a decision that took effect but whose audit entry couldn't
    /// be saved (Aura, 2026-12-13). The sidebar keeps showing the last error.
    static func detailNotice(for store: WorkshopStore) -> String? { store.unrecordedDecision }
}
