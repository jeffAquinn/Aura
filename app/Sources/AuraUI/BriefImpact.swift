import SwiftUI

/// A local reading of the creator's answers. No claims about provider costs or actual storage.
struct ImpactRules: Decodable {
    struct Rule: Decodable {
        let id, label: String
    }

    let unknown: String
    let questions: [BriefField]
    let summary, checks: [Rule]

    static func load(_ url: URL?) -> Self? {
        guard let url, url.isFileURL, let data = try? Data(contentsOf: url),
              let rules = try? JSONDecoder().decode(Self.self, from: data),
              rules.questions.map(\.id) == ["cost", "recovery"],
              rules.questions.allSatisfy({ $0.example.isEmpty }) else { return nil }
        return rules
    }

    static let bundled = load(Bundle.main.url(forResource: "impact_rules", withExtension: "json"))

    func review(_ fields: [BriefField]) -> BriefImpact {
        func project(_ rules: [Rule]) -> [BriefImpact.Row] {
            rules.map { rule in
                let text = fields.first { $0.id == rule.id }?.example
                    .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                return .init(id: rule.id, label: rule.label, value: text.isEmpty ? unknown : text)
            }
        }
        return BriefImpact(summary: project(summary), checks: project(checks))
    }
}

struct BriefImpact: Equatable, Decodable {
    struct Row: Equatable, Decodable, Identifiable {
        let id, label, value: String
    }
    let summary, checks: [Row]
}

struct BriefImpactView: View {
    let impact: BriefImpact

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("Draft only · No approval granted", systemImage: "doc.text")
                .font(.headline)
            Text("These are your goals. Costs, storage and recovery haven’t been verified.")
                .foregroundStyle(.secondary)
            rows(impact.summary)
            Divider()
            Text("What to check once it’s built")
                .font(.title3.bold()).accessibilityAddTraits(.isHeader)
            rows(impact.checks)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func rows(_ values: [BriefImpact.Row]) -> some View {
        ForEach(values) { row in
            VStack(alignment: .leading, spacing: 3) {
                Text(row.label).font(.headline)
                Text(verbatim: row.value).fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityElement(children: .combine)
        }
    }
}
