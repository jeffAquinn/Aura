import SwiftUI
import Testing
@testable import AuraUI

@MainActor
struct BriefImpactTests {
    struct Example: Decodable {
        let input: [String: String]
        let summary, checks: [BriefImpact.Row]
    }

    @Test func sharedExamplesAndEdits() throws {
        let folder = SnapshotTests.repo.appending(path: "contract/creation")
        let rules = try #require(ImpactRules.load(folder.appending(path: "impact_rules.json")))
        let data = try Data(contentsOf: folder.appending(path: "impact_examples.json"))
        let examples = try JSONDecoder().decode([Example].self, from: data)
        #expect(examples.count >= 4)
        for example in examples {
            let fields = example.input.map { BriefField(id: $0.key, label: "", example: $0.value) }
            let result = rules.review(fields)
            #expect(result.summary == example.summary)
            #expect(result.checks == example.checks)
            let image = try #require(ImageRenderer(content: BriefImpactView(impact: result).frame(width: 400)).cgImage)
            #expect(image.height > 100)
        }
        var fields = try #require(BriefField.load(folder.appending(path: "brief_template.json")))
        fields += rules.questions
        let index = try #require(fields.firstIndex { $0.id == "destination" })
        fields[index].example = "  "
        #expect(rules.review(fields).summary.first { $0.id == "destination" }?.value == "Unknown – needs your answer")
        fields[index].example = "My device"
        #expect(rules.review(fields).checks.first { $0.id == "destination" }?.value == "My device")
    }
}
