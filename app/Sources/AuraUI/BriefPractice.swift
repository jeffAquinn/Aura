import SwiftUI

struct BriefPractice: Decodable {
    let title, scenario, question, local, remote, hint, followUp, correction, finish: String

    static func load(_ url: URL?) -> Self? {
        guard let url, url.isFileURL, let data = try? Data(contentsOf: url),
              let example = try? JSONDecoder().decode(Self.self, from: data),
              example.title.hasPrefix("Practice only"),
              [example.scenario, example.question, example.local, example.remote, example.hint,
               example.followUp, example.correction, example.finish].allSatisfy({
                !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
              }) else { return nil }
        return example
    }

    static let bundled = load(Bundle.main.url(forResource: "brief_practice", withExtension: "json"))
}

/// Each step is a knowledge question. There is no action, recipient ID or decision to return.
enum PracticeStep: CaseIterable {
    case impact, retryImpact, meaning, retryMeaning, finished

    func prompt(_ example: BriefPractice) -> String {
        switch self {
        case .impact, .retryImpact: example.question
        case .meaning, .retryMeaning: example.followUp
        case .finished: example.finish
        }
    }

    func options(_ example: BriefPractice) -> [(label: String, next: Self)] {
        switch self {
        case .impact, .retryImpact: [(example.local, .retryImpact), (example.remote, .meaning)]
        case .meaning, .retryMeaning: [("No, the choice is still open", .finished),
                                      ("Yes, understanding was enough", .retryMeaning)]
        case .finished: []
        }
    }
}

struct BriefPracticeView: View {
    let example: BriefPractice
    @State private var step = PracticeStep.impact

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(example.title).font(.headline).accessibilityAddTraits(.isHeader)
            Text("Nothing is sent, charged or approved.").bold()
            Text(example.scenario)
            if step == .retryImpact { Text(example.hint).foregroundStyle(.secondary) }
            if step == .retryMeaning { Text(example.correction).foregroundStyle(.secondary) }
            Text(step.prompt(example)).bold()
            ForEach(step.options(example), id: \.label) { option in
                Button { step = option.next } label: {
                    Text(option.label).multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(4)
                }
            }
            if step == .finished { Button("Try again") { step = .impact } }
        }
        .padding(4)
    }
}
