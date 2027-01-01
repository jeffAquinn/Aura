import Foundation

/// The record of one thing the user is making with Aura, as the panel beside the chat shows it
/// (stage J; `GET /v1/creations/current`). In the app it is a project. It is the user's own view, so
/// entries that stay on this Mac are in it, marked.
public struct Journey: Codable, Sendable, Equatable, Identifiable {
    /// One thing the user decided, in their terms. A decision keeps its number for good.
    public struct Decision: Codable, Sendable, Equatable, Identifiable {
        public let number: Int
        public let text: String
        public let at: String
        /// Written in a turn that read private data: it never goes to a cloud model.
        public let local: Bool
        /// The decision was reworded since it was first made; the earlier wording is on file.
        public let changed: Bool

        public var id: Int { number }

        public init(number: Int, text: String, at: String = "", local: Bool = false, changed: Bool = false) {
            self.number = number; self.text = text; self.at = at; self.local = local; self.changed = changed
        }
    }

    /// One thing that now exists, with what shows it.
    public struct Working: Codable, Sendable, Equatable {
        public let text: String
        public let at: String
        public let local: Bool
        /// "check": a shipped cycle whose whole-goal check passed. "shipped": a shipped cycle with no
        /// check. "file": a file the conversation wrote. "said": none of these.
        public let evidence: String
        public let ref: String
        /// For a written file, how it stands now: "as written", "changed" or "gone". "" otherwise.
        public let file: String

        public init(text: String, at: String = "", local: Bool = false, evidence: String, ref: String = "", file: String = "") {
            self.text = text; self.at = at; self.local = local; self.evidence = evidence; self.ref = ref; self.file = file
        }

        /// What the panel may call it. Only a passed check is "Works": nothing else is shown as working.
        public var mark: String {
            switch evidence {
            case "check": "Works"
            case "shipped": "Shipped, not checked"
            case "file":
                switch file {
                case "as written": "Written"
                case "changed": "Written, changed since"
                default: "Written, no longer there"
                }
            default: "Aura says"
            }
        }

        /// A check or a file as it was written shows it. The panel draws the rest lighter.
        public var shown: Bool { evidence == "check" || (evidence == "file" && file == "as written") }

        /// The file's name for a written entry, the start of the commit for a shipped one, else "".
        public var detail: String {
            switch evidence {
            case "file": ref
            case "check", "shipped": String(ref.prefix(7))
            default: ""
            }
        }
    }

    public let id: String
    /// A hold reaches it: nothing of it is shown.
    public let held: Bool
    public let name: String
    /// "make", "learn", or none yet.
    public let mode: String?
    public let state: String
    public let decided: [Decision]
    public let works: [Working]
    /// Earlier things that work, kept on file beyond those shown.
    public let worksBefore: Int
    public let next: String

    public init(id: String, held: Bool = false, name: String, mode: String? = nil, state: String = "active",
                decided: [Decision] = [], works: [Working] = [], worksBefore: Int = 0, next: String = "") {
        self.id = id; self.held = held; self.name = name; self.mode = mode; self.state = state
        self.decided = decided; self.works = works; self.worksBefore = worksBefore; self.next = next
    }

    private enum CodingKeys: String, CodingKey { case id, held, name, mode, state, decided, works, worksBefore, next }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        held = try c.decodeIfPresent(Bool.self, forKey: .held) ?? false
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        mode = try c.decodeIfPresent(String.self, forKey: .mode)
        state = try c.decodeIfPresent(String.self, forKey: .state) ?? "active"
        decided = try c.decodeIfPresent([Decision].self, forKey: .decided) ?? []
        works = try c.decodeIfPresent([Working].self, forKey: .works) ?? []
        worksBefore = try c.decodeIfPresent(Int.self, forKey: .worksBefore) ?? 0
        next = try c.decodeIfPresent(String.self, forKey: .next) ?? ""
    }

    /// The answer to the first question, in words.
    public var modeWords: String {
        switch mode {
        case "make": "Just making it"
        case "learn": "Learning as we go"
        default: "Not chosen yet"
        }
    }

    /// The project's name as the panel heads it.
    public var title: String { held ? "This project is on hold" : (name.isEmpty ? "Your project" : name) }
}

/// `GET /v1/creations/current`: the open chat's project, or none.
public struct JourneyReply: Codable, Sendable, Equatable {
    public let creation: Journey?

    public init(creation: Journey?) { self.creation = creation }
}
