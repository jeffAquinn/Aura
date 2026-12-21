import AuraKit
import SwiftUI

enum ChatSkillCommand {
    /// Aura's own command, listed above the Workshop's skills. The server reads it (path_triage.py).
    static let plan = "/plan "

    static func offersPlan(_ query: String) -> Bool { "plan".hasPrefix(query) }

    static func query(_ draft: String) -> String? {
        guard draft.first == "/", draft.dropFirst().allSatisfy({
            $0.isLetter || $0.isNumber || $0 == "_" || $0 == "-"
        }) else { return nil }
        return draft.dropFirst().lowercased().replacingOccurrences(of: "-", with: "_")
    }

    static func matches(_ skills: [SkillInfo], query: String) -> [SkillInfo] {
        skills.filter {
            $0.loaded == true && $0.enabled && $0.status == "approved" && $0.flag == nil &&
            $0.name != SkillInfo.builtinSession &&
            (query.isEmpty || $0.name.contains(query) || $0.purpose.localizedCaseInsensitiveContains(query))
        }.sorted { a, b in
            let first = a.name.hasPrefix(query), second = b.name.hasPrefix(query)
            return first == second ? a.name < b.name : first
        }
    }
}

struct ChatSkillPicker: View {
    let transport: any AuraTransport
    let query: String
    let select: (String) -> Void
    @State private var skills: [SkillInfo]?
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if ChatSkillCommand.offersPlan(query) {
                row("/plan", "Plan first: Aura shows you the steps to approve before she starts.") {
                    select(ChatSkillCommand.plan)
                }
            }
            Text("Workshop skills").font(.caption.bold()).foregroundStyle(.secondary)
            if let skills {
                let matches = ChatSkillCommand.matches(skills, query: query)
                if matches.isEmpty {
                    Text("No matching active skills. Check Workshop or clear / to let Aura choose.")
                } else {
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 2) {
                            ForEach(matches) { skill in
                                row("/" + skill.name, skill.purpose) { select("/" + skill.name + " ") }
                            }
                        }
                    }.frame(height: CGFloat(min(matches.count, 3)) * 68)
                }
            } else if failed {
                Text("Couldn’t load Workshop. Clear / and type it again to retry.")
            } else {
                ProgressView().controlSize(.small)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
        .padding(.horizontal, 12)
        .task {
            do { skills = try await transport.skills().installed }
            catch { failed = true }
        }
    }

    private func row(_ command: String, _ purpose: String, choose: @escaping () -> Void) -> some View {
        Button(action: choose) {
            VStack(alignment: .leading, spacing: 2) {
                Text(command).font(.body.monospaced().bold())
                Text(purpose).font(.caption).foregroundStyle(.secondary).lineLimit(2)
            }
            .padding(5).frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(purpose)
    }
}
