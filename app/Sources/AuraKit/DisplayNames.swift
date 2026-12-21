import Foundation

/// The on-screen names (display-names.md): one editable table, `names.json` at the project root, read by
/// the server and by the app. Code refers only to stable keys (today's internal ids: `neo`, `agent_smith`,
/// `the_one`, …), so editing a name changes what is shown and nothing else. No decision, permission, path,
/// stored value or wire marker (`Neo: `, `Neo → `) reads a display name.
public struct NameTable: Sendable, Equatable {
    public struct Agent: Sendable, Equatable {
        public var name: String
        public var symbol: String?
        public var image: String?
    }

    public var agents: [String: Agent]
    public var belief: [String: String]
    public var terms: [String: String]

    /// The fallback when `names.json` is missing or broken; the same as `display_names.DEFAULTS`. The user
    /// edits the file, so a test checks the file has these keys, not these names.
    public static let defaults = NameTable(
        agents: [
            "neo": Agent(name: "Create", image: "Neo"),
            "trinity": Agent(name: "Trinity", image: "Trinity"),
            "morpheus": Agent(name: "Guide", symbol: "signpost.right"),
            "tank": Agent(name: "Guardian", symbol: "lock.shield"),
            "apoc": Agent(name: "Filter", symbol: "line.3.horizontal.decrease.circle"),
            "mouse": Agent(name: "Analyst", symbol: "point.3.connected.trianglepath.dotted"),
            "switch": Agent(name: "Dispatcher", symbol: "arrow.triangle.branch"),
            "dozer": Agent(name: "Chronicler", symbol: "book.closed"),
            "agent_smith": Agent(name: "Adversary", symbol: "scope"),
            "agent_jones": Agent(name: "Auditor", symbol: "checkmark.seal"),
            "agent_brown": Agent(name: "Boundary Keeper", symbol: "hand.raised"),
        ],
        belief: ["low": "Low", "medium": "Medium", "high": "High", "the_one": "Full Approval"],
        terms: ["oracle": "architect", "workflow": "Create"])

    /// The table at `url` laid over the defaults: every well-formed entry is used, anything else is ignored.
    /// A missing or broken file gives the defaults. Never throws.
    public static func load(from url: URL) -> NameTable {
        guard let data = try? Data(contentsOf: url),
              let raw = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return defaults }
        var table = defaults
        for (section, path) in [("belief", \NameTable.belief), ("terms", \NameTable.terms)] {
            for (key, value) in raw[section] as? [String: Any] ?? [:] {
                if table[keyPath: path][key] != nil, let name = nonEmpty(value) { table[keyPath: path][key] = name }
            }
        }
        for (key, value) in raw["agents"] as? [String: Any] ?? [:] {
            guard var agent = table.agents[key], let entry = value as? [String: Any] else { continue }
            if let name = nonEmpty(entry["name"]) { agent.name = name }
            if let symbol = nonEmpty(entry["symbol"]) { agent.symbol = symbol }
            if let image = nonEmpty(entry["image"]) { agent.image = image }
            table.agents[key] = agent
        }
        return table
    }

    private static func nonEmpty(_ value: Any?) -> String? {
        guard let text = (value as? String)?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { return nil }
        return text
    }
}

public enum AgentPicture: Equatable, Sendable {
    case image(String)  // a file in the app bundle
    case symbol(String)  // one of Apple's built-in symbols
}

public enum DisplayNames {
    /// The table in use and the backstop's rules built from it, behind a lock; set once at launch.
    private final class Store: @unchecked Sendable {
        private let lock = NSLock()
        private var current = (table: NameTable.defaults, rules: DisplayNames.rules(for: .defaults))
        func get() -> NameTable { lock.withLock { current.table } }
        func rules() -> Rules { lock.withLock { current.rules } }
        func set(_ table: NameTable) {
            let rules = DisplayNames.rules(for: table)  // built outside the lock
            lock.withLock { current = (table, rules) }
        }
    }

    private static let store = Store()

    public static var table: NameTable { store.get() }

    public static func use(_ table: NameTable) { store.set(table) }

    /// Reads `names.json` from the project folder the app launches the server from.
    public static func load(projectDir: URL) { use(.load(from: projectDir.appendingPathComponent("names.json"))) }

    /// An agent's code label ("Agent Smith") as its table key ("agent_smith").
    public static func key(_ label: String) -> String {
        label.trimmingCharacters(in: .whitespaces).lowercased().replacingOccurrences(of: " ", with: "_")
    }

    /// The on-screen name for an agent's key or code label; an unknown one is shown as given.
    public static func agent(_ label: String) -> String { table.agents[key(label)]?.name ?? label }
    public static func agent(_ id: NeoAgentID) -> String { agent(id.rawValue) }
    public static func symbol(_ label: String) -> String? { table.agents[key(label)]?.symbol }
    public static func image(_ label: String) -> String? { table.agents[key(label)]?.image }
    /// What an agent shows beside its name (N4): the table's image (the user's own art), else its symbol.
    public static func picture(_ agent: NeoAgentID) -> AgentPicture {
        if let image = image(agent.rawValue) { return .image(image) }
        return .symbol(symbol(agent.rawValue) ?? "person.fill")
    }

    public static func belief(_ level: String) -> String { table.belief[level] ?? level }
    public static func term(_ name: String) -> String { table.terms[name] ?? name }

    /// The backstop for model prose (Aura, Trinity, Create write with the internal names): film names in
    /// plain text become the table's names. Only whole words change: a path or file name (Knowledge/Neo,
    /// Neo_Logs, Neo Protocol.md) and a longer word (Neovim) stay as written. Switch, Mouse and Tank are
    /// also ordinary words, so they change only in the bracketed form the task list uses ("[Switch] T1").
    public static func text(_ text: String) -> String { apply(store.rules(), to: text) }

    /// The same, with a given table instead of the one in use (tests; nothing shared changes).
    public static func text(_ text: String, using table: NameTable) -> String { apply(rules(for: table), to: text) }

    /// Every film form in one pattern, one capture group each, and the name each one shows. One pass, so a
    /// shown name is never renamed again by a later rule ("Morpheus Prime" stays as the user named Neo).
    struct Rules: @unchecked Sendable {
        let pattern: NSRegularExpression
        let names: [String]
    }

    private static func apply(_ rules: Rules, to text: String) -> String {
        var shown = text
        for (range, name) in matches(of: rules, in: text, protected: urls(in: text)).reversed() {
            shown.replaceSubrange(range, with: name)
        }
        return shown
    }

    /// Each film name in `text` with the name it shows, leaving out any match that touches a protected
    /// range (code, a link's own address, a web address). One pass over the whole text, so a name next to
    /// emphasis or punctuation is judged by the text around it, not by its run alone.
    private static func matches(of rules: Rules, in text: String, protected: [Range<String.Index>])
        -> [(Range<String.Index>, String)] {
        rules.pattern.matches(in: text, range: NSRange(text.startIndex..., in: text)).compactMap { match in
            guard let range = Range(match.range, in: text),
                  isBoundary(range.lowerBound, in: text), isBoundary(range.upperBound, in: text),
                  let group = (1...rules.names.count).first(where: { match.range(at: $0).location != NSNotFound }),
                  !protected.contains(where: { $0.overlaps(range) }) else { return nil }
            return (range, rules.names[group - 1])
        }
    }

    /// Whether `index` falls between two Characters (not inside one, as after a skin-tone modifier).
    private static func isBoundary(_ index: String.Index, in text: String) -> Bool {
        index == text.endIndex || text.index(text.startIndex, offsetBy: text.distance(from: text.startIndex, to: index)) == index
    }

    /// Addresses in plain text, shown as written: a web address up to the next space (brackets and
    /// parentheses inside it included), a mailto: or tel: address, and an email address.
    private static let address = try! NSRegularExpression(
        pattern: #"[a-z][a-z0-9+.-]*://[^\s<>]*|(?:mailto|tel):[^\s<>]+|[^\s<>@()\[\]]+@[^\s<>@()\[\]]+"#,
        options: [.caseInsensitive])

    private static func urls(in text: String) -> [Range<String.Index>] {
        address.matches(in: text, range: NSRange(text.startIndex..., in: text)).compactMap { Range($0.range, in: text) }
    }

    /// A markdown reply as the app shows it: parsed first (Markdown.blocks), then renamed in its text runs
    /// only. Code blocks of every kind, inline code and link targets are block kinds and attributes, not
    /// prose, so they keep what the user would type or open (N1's second review).
    public static func blocks(_ markdown: String) -> [MarkdownBlock] {
        let rules = store.rules()  // once per reply
        return Markdown.blocks(markdown).map { block in
            var block = block
            switch block.kind {
            case .code, .rule:
                return block
            case let .table(header, rows):
                block.kind = .table(header: header.map { rename($0, rules) }, rows: rows.map { $0.map { rename($0, rules) } })
            default:
                block.text = rename(block.text, rules)
            }
            return block
        }
    }

    /// A parsed paragraph renamed: names are found in its whole text, and a match is replaced only when it
    /// touches no inline code, no autolink (a link whose text is its own address) and no web address.
    /// Links keep their targets (an attribute); a replaced name takes the attributes where it starts.
    public static func rename(_ text: AttributedString) -> AttributedString { rename(text, store.rules()) }

    private static func rename(_ text: AttributedString, _ rules: Rules) -> AttributedString {
        let plain = String(text.characters)
        func offset(_ index: AttributedString.Index) -> Int { text.characters.distance(from: text.startIndex, to: index) }
        func index(_ offset: Int) -> String.Index { plain.index(plain.startIndex, offsetBy: offset) }
        var protected = urls(in: plain)
        for run in text.runs {
            let isCode = run.inlinePresentationIntent?.contains(.code) == true
            let isAutolink = run.link.map { $0.absoluteString == String(text[run.range].characters) } ?? false
            if isCode || isAutolink { protected.append(index(offset(run.range.lowerBound))..<index(offset(run.range.upperBound))) }
        }
        // A name across a link's edge is left as written: the rename never makes plain text into a link.
        let runs = Array(text.runs)
        let edges = zip(runs, runs.dropFirst()).filter { $0.0.link != $0.1.link }.map { index(offset($0.1.range.lowerBound)) }
        var out = text
        for (range, name) in matches(of: rules, in: plain, protected: protected).reversed()
            where !edges.contains(where: { range.lowerBound < $0 && $0 < range.upperBound }) {
            let start = plain.distance(from: plain.startIndex, to: range.lowerBound)
            let end = plain.distance(from: plain.startIndex, to: range.upperBound)
            let lower = out.characters.index(out.startIndex, offsetBy: start)
            let upper = out.characters.index(out.startIndex, offsetBy: end)
            let replacement = AttributedString(name, attributes: out[lower..<upper].runs.first?.attributes ?? AttributeContainer())
            out.replaceSubrange(lower..<upper, with: replacement)
        }
        return out
    }

    private static func word(_ name: String) -> String { #"(?<![\w/.-])"# + name + #"(?![\w/-]|\.\w)"# }

    /// Agent names that are also ordinary words: renamed only in the task list's bracketed form ("[Switch] T1").
    static let bracketOnly: Set<NeoAgentID> = [.switch, .mouse, .tank]

    // NSRegularExpression: Swift's own Regex has no lookbehind. The film forms are the agents' code labels
    // (NeoAgentID), so a new agent gets a rule without one being written; the names come from the table.
    fileprivate static func rules(for table: NameTable) -> Rules {
        var pairs: [(String, String)] = [
            (word("Neo Protocol"), table.terms["workflow"] ?? "workflow"),
            (word("The (?:ONE|One)"), table.belief["the_one"] ?? "the_one"),
            (word("Oracle"), table.terms["oracle"] ?? "oracle"),
        ]
        for agent in NeoAgentID.allCases {
            guard let shown = table.agents[key(agent.rawValue)]?.name else { continue }
            pairs.append(bracketOnly.contains(agent)
                ? (#"\["# + agent.rawValue + #"\]"#, "[\(shown)]")
                : (word(NSRegularExpression.escapedPattern(for: agent.rawValue)
                        + (agent == .neo ? "(?! Protocol)" : "")), shown))  // "Neo Protocol" is the workflow's
        }
        return Rules(pattern: try! NSRegularExpression(pattern: pairs.map { "(" + $0.0 + ")" }.joined(separator: "|")),
                     names: pairs.map(\.1))
    }
}
