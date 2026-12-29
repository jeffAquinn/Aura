import SwiftUI

enum BriefTopic: String, CaseIterable { case storage, permissions, cost, recovery }

enum LessonDepth: String, CaseIterable {
    case short = "Short"
    case teaching = "Teach me"
    case deeper = "Go deeper"
}

/// Choices belong to this open sheet, separate from the project and the Onion journal.
struct BriefLearning {
    var topic = BriefTopic.storage
    private var preferences: [BriefTopic: LessonDepth] = [:]

    subscript(topic: BriefTopic) -> LessonDepth {
        get { preferences[topic] ?? .teaching }
        set { preferences[topic] = newValue }
    }
}

struct BriefLesson: Decodable {
    let title, what, why, tryIt, reflect: String

    func sections(at depth: LessonDepth) -> [String] {
        switch depth {
        case .short: [what]
        case .teaching: [what, why]
        case .deeper: [what, why, tryIt, reflect]
        }
    }

    static func load(_ url: URL?) -> [BriefTopic: Self]? {
        guard let url, url.isFileURL, let data = try? Data(contentsOf: url),
              let entries = try? JSONDecoder().decode([String: Self].self, from: data),
              Set(entries.keys) == Set(BriefTopic.allCases.map(\.rawValue)) else { return nil }
        var book: [BriefTopic: Self] = [:]
        for topic in BriefTopic.allCases {
            guard let lesson = entries[topic.rawValue],
                  ([lesson.title] + lesson.sections(at: .deeper)).allSatisfy({
                      !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                  }) else { return nil }
            book[topic] = lesson
        }
        return book
    }

    static let bundled = load(Bundle.main.url(forResource: "brief_lessons", withExtension: "json"))
}

struct BriefLessonsView: View {
    @Binding var choices: BriefLearning
    let book: [BriefTopic: BriefLesson]

    var body: some View {
        if let lesson = book[choices.topic] {
            VStack(alignment: .leading, spacing: 12) {
                Text("Learn with the game night example")
                    .font(.title3.bold()).accessibilityAddTraits(.isHeader)
                Picker("Topic", selection: $choices.topic) {
                    ForEach(BriefTopic.allCases, id: \.self) { topic in
                        Text(book[topic]?.title ?? topic.rawValue).tag(topic)
                    }
                }
                Picker("Depth for \(lesson.title)", selection: $choices[choices.topic]) {
                    ForEach(LessonDepth.allCases, id: \.self) { depth in
                        Text(depth.rawValue).tag(depth)
                    }
                }
                .labelsHidden()
                .pickerStyle(.segmented)
                .accessibilityLabel("Depth for \(lesson.title)")
                ForEach(lesson.sections(at: choices[choices.topic]), id: \.self) { section in
                    Text(verbatim: section).fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                    Text("Depth applies to this topic until you close the brief.")
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Reset all topics") { choices = BriefLearning() }
                        .controlSize(.small)
                }
            }
            .padding(14)
            .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 12))
        }
    }
}
