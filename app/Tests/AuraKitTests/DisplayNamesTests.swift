import Foundation
import Testing
@testable import AuraKit

/// The on-screen names (the user, 2026-12-12): Neo shows as Create, Trinity keeps her name, and the
/// other film names are hidden behind each agent's role. Only what the app shows changes.
struct DisplayNamesTests {
    static let hidden = ["Neo", "Morpheus", "Tank", "Apoc", "Mouse", "Switch", "Dozer", "Smith", "Jones",
                         "Brown", "The ONE", "Oracle", "Matrix"]

    static func leaks(_ text: String) -> [String] {
        hidden.filter { name in
            text.range(of: #"(?<![\w/.-])"# + name + #"(?![\w/-]|\.\w)"#, options: .regularExpression) != nil
        }
    }

    @Test func everyAgentHasAnOnScreenNameAndOnlyTrinityKeepsHers() {
        for agent in NeoAgentID.allCases {
            let shown = DisplayNames.agent(agent.rawValue)
            #expect(Self.leaks(shown).isEmpty, "\(agent.rawValue) shows as \(shown)")
            if agent == .trinity { #expect(shown == "Trinity") } else { #expect(shown != agent.rawValue) }
        }
        #expect(DisplayNames.agent("Neo") == "Create")
        #expect(DisplayNames.agent("Agent Smith") == "Adversary")
        #expect(DisplayNames.agent("Someone new") == "Someone new")
    }

    @Test func serverTextShowsTheOnScreenNames() {
        let cases: [(String, String)] = [
            ("Neo Protocol: Neo's turn.", "Create: Create's turn."),
            ("Morpheus is assigned the review task.", "Guide is assigned the review task."),
            ("[Switch] T1 · ready · Break the plan into tickets", "[Dispatcher] T1 · ready · Break the plan into tickets"),
            ("[Mouse] T2 · blocked", "[Analyst] T2 · blocked"),
            ("[Tank] T3 · done", "[Guardian] T3 · done"),
            ("Apoc and Dozer log it.", "Filter and Chronicler log it."),
            ("Agent Smith rejects scope creep; Agent Jones audits; Agent Brown keeps ChatView apart.",
             "Adversary rejects scope creep; Auditor audits; Boundary Keeper keeps ChatView apart."),
            ("At The ONE, your goal goes to Codex.", "At Full Approval, your goal goes to Codex."),
            ("Trinity in ChatView, Aura as Oracle, and one runtime.",
             "Trinity in ChatView, Aura as architect, and one runtime."),
        ]
        for (server, shown) in cases {
            #expect(DisplayNames.text(server) == shown)
            #expect(Self.leaks(DisplayNames.text(server)).isEmpty, "\(server)")
        }
    }

    /// Ordinary words, real paths and names inside longer words are left as written.
    @Test func ordinaryWordsAndPathsAreKept() {
        for kept in ["Switch to Codex for this turn.", "Mouse and keyboard access is on.",
                     "The tank is full.", "See Knowledge/Neo/notes.md and Neo_Logs/outcomes.log.",
                     "Open it in Neovim.", "Pick the one you want.", "Trinity plans.",
                     "Open Neo Protocol.md for the steps."] {
            #expect(DisplayNames.text(kept) == kept)
        }
    }


    // ── N1 (display-names.md): one editable table, read by the server and the app ──

    static let shipped = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().appendingPathComponent("names.json")

    /// The user edits names.json, so the check is only that it parses to an object and loads: any edit the
    /// loader accepts passes (extra keys, comments, a bad value it ignores). The names are the user's.
    @Test func theShippedTableLoads() throws {
        let raw = try JSONSerialization.jsonObject(with: Data(contentsOf: Self.shipped))
        #expect(raw is [String: Any])
        let table = NameTable.load(from: Self.shipped)
        #expect(Set(table.agents.keys) == Set(NameTable.defaults.agents.keys))
        #expect(table.agents.values.allSatisfy { !$0.name.isEmpty })
    }

    @Test func everyAgentTheAppKnowsHasATableEntry() {
        for agent in NeoAgentID.allCases {
            #expect(NameTable.defaults.agents[DisplayNames.key(agent.rawValue)] != nil, "\(agent.rawValue)")
        }
        #expect(DisplayNames.agent(NeoAgentID.agentSmith) == "Adversary")
    }

    @Test func anEditedNameIsShownAndOnlyWhatWasEditedChanges() throws {
        let file = Self.scratchFile()
        defer { try? FileManager.default.removeItem(at: file) }
        try #"{"agents": {"neo": {"name": "Builder"}, "tank": {"symbol": "shield"}, "nobody": {"name": "X"}},"#
            .appending(#" "belief": {"the_one": "Everything", "low": 7}}"#).write(to: file, atomically: true, encoding: .utf8)
        let table = NameTable.load(from: file)
        #expect(table.agents["neo"]?.name == "Builder" && table.belief["the_one"] == "Everything")
        #expect(table.agents["tank"]?.name == "Guardian" && table.agents["tank"]?.symbol == "shield")
        #expect(table.belief["low"] == "Low" && table.agents["nobody"] == nil)
        #expect(DisplayNames.text("Neo asks; At The ONE it decides.", using: table)
                == "Builder asks; At Everything it decides.")
        var workflow = NameTable.defaults
        workflow.terms["workflow"] = "Pipeline"  // the workflow and its lead can be named apart
        #expect(DisplayNames.text("Neo Protocol: Neo's turn.", using: workflow) == "Pipeline: Create's turn.")
    }

    static func scratchFile() -> URL {
        FileManager.default.temporaryDirectory.appendingPathComponent("names-\(UUID().uuidString).json")
    }

    @Test func aMissingOrBrokenTableGivesTheDefaults() throws {
        let file = Self.scratchFile()
        defer { try? FileManager.default.removeItem(at: file) }
        #expect(NameTable.load(from: file) == .defaults)
        for text in ["{not json", "[1, 2]", #"{"agents": {"neo": {"name": 7}}}"#] {
            try text.write(to: file, atomically: true, encoding: .utf8)
            #expect(NameTable.load(from: file) == .defaults)
        }
    }

    @Test func anAgentsCodeLabelFindsItsKey() {
        #expect(DisplayNames.key("Agent Smith") == "agent_smith")
        #expect(DisplayNames.belief("the_one") == "Full Approval" && DisplayNames.term("oracle") == "architect")
        #expect(DisplayNames.symbol("Agent Jones") == "checkmark.seal" && DisplayNames.image("Trinity") == "Trinity")
    }

    @Test func mixedCaseTheOne() {
        #expect(DisplayNames.text("The One reviews it.") == "Full Approval reviews it.")
    }

    /// N1's code review: one pass, so a new name is never renamed again by a later rule.
    @Test func aNewNameIsNeverRenamedAgain() {
        var table = NameTable.defaults
        table.agents["neo"]?.name = "Morpheus Prime"
        table.terms["workflow"] = "Neo Flow"
        #expect(DisplayNames.text("Neo asks; Neo Protocol runs.", using: table) == "Morpheus Prime asks; Neo Flow runs.")
    }

    /// N1's second review: replies are renamed after parsing, in text runs only. Code (every kind the parser
    /// knows) and link targets are never touched, because they are block kinds and attributes, not prose.
    @Test func aParsedReplyRenamesItsProseOnly() throws {
        let reply = "Ask Neo. Run `grep Neo logs`, see [Neo's notes](Neo%20Protocol.md) and [ref][neo].\n\n"
            + "[neo]: https://x.test/Neo\n\n~~~\nneo --check Neo\n~~~\n\n1. Plan\n\n    Neo reviews it.\n\nDon`t worry.\n\nNeo runs it."
        let blocks = DisplayNames.blocks(reply)
        func isCode(_ block: MarkdownBlock) -> Bool { if case .code = block.kind { true } else { false } }
        let prose = blocks.filter { !isCode($0) }.map(\.plainText).joined(separator: "\n")
        let code = blocks.filter(isCode).map(\.plainText).joined(separator: "\n")
        #expect(prose.contains("Ask Create.") && prose.contains("grep Neo logs") && prose.contains("Create's notes"))
        #expect(prose.contains("Create reviews it.") && prose.contains("Create runs it."))
        #expect(code.contains("neo --check Neo"))
        let links = blocks.flatMap { $0.text.runs.compactMap(\.link) }.map(\.absoluteString)
        #expect(links.contains("Neo%20Protocol.md") && links.contains("https://x.test/Neo"))
    }

    /// N1's second review: a renamed Trinity is renamed in prose too.
    @Test func aRenamedTrinityIsRenamedInProse() {
        var table = NameTable.defaults
        table.agents["trinity"]?.name = "Planner"
        #expect(DisplayNames.text("Trinity plans.", using: table) == "Planner plans.")
        #expect(DisplayNames.text("Trinity plans.") == "Trinity plans.")
    }

    /// N1's third review: a web address keeps its names, in plain text and in a parsed reply.
    @Test func webAddressesKeepTheirNames() {
        for kept in ["Open https://x.test/search?q=Neo now.", "See <https://x.test/#Neo>.", "Go to x://a:Neo"] {
            #expect(DisplayNames.text(kept) == kept, "\(kept)")
        }
        let prose = DisplayNames.blocks("Neo says open https://x.test/search?q=Neo or <https://x.test/#Neo>.")
            .map(\.plainText).joined()
        #expect(prose == "Create says open https://x.test/search?q=Neo or https://x.test/#Neo.")
    }

    /// N1's third review: a name split by emphasis is still found, and a path split by it is still a path.
    @Test func emphasisDoesntHideANameOrBreakAPath() {
        func shown(_ reply: String) -> String { DisplayNames.blocks(reply).map(\.plainText).joined() }
        #expect(shown("At The **ONE**, **Agent** Smith reviews.") == "At Full Approval, Adversary reviews.")
        #expect(shown("See Knowledge/**Neo**/notes.md.") == "See Knowledge/Neo/notes.md.")
        #expect(shown("Ask *Neo*.") == "Ask Create.")
    }

    /// N1's fourth review: addresses with brackets, email and mailto addresses keep their names.
    @Test func everyKindOfAddressKeepsItsNames() {
        for kept in ["Open https://x.test/search?q=(Neo) now.", "Try https://x.io/list?filter[agent]=Neo here.",
                     "Write to Neo@aura.local or mailto:Oracle@example.com."] {
            #expect(DisplayNames.text(kept) == kept, "\(kept)")
        }
    }

    /// N1's fourth review: a name across a link's edge is left as written (the rename never makes plain
    /// text into a link), and a combining mark next to emphasis can't shift or trap the rename.
    @Test func linkEdgesAndCombiningMarks() {
        func shown(_ reply: String) -> String { DisplayNames.blocks(reply).map(\.plainText).joined() }
        #expect(shown("[Agent](https://a.example) Smith reviews.") == "Agent Smith reviews.")
        #expect(shown("*e*\u{301} Neo and *é*\u{301}\u{301} Neo.") == "e\u{301} Create and é\u{301}\u{301} Create.")
        #expect(shown("👩‍💻 *Neo* 👩‍💻 Neo") == "👩‍💻 Create 👩‍💻 Create")
    }

    /// N1's fifth review: a match that ends inside a character (a skin-tone modifier after the name) is
    /// left as written rather than cut through the character.
    @Test func aMatchInsideACharacterIsLeftAsWritten() {
        #expect(DisplayNames.text("Ask Neo\u{1F3FB} now") == "Ask Neo\u{1F3FB} now")
        #expect(DisplayNames.blocks("Ask Neo\u{1F3FB} now, then Neo.").map(\.plainText).joined()
                == "Ask Neo\u{1F3FB} now, then Create.")
    }

    /// N3 (display-names.md): no text written in the app's code shows a film name. Wire markers the app parses
    /// (`hasPrefix("Neo: ")`), an enum's raw value (the server's role label), the table's own code, comments
    /// and logs are code, not text on screen; a path (`Knowledge/Neo`) is a folder's name and stays.
    @Test func theAppsOwnTextShowsNoFilmName() throws {
        let sources = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("../../Sources").standardizedFileURL
        let files = try #require(FileManager.default.enumerator(at: sources, includingPropertiesForKeys: nil))
            .compactMap { $0 as? URL }.filter { $0.pathExtension == "swift" && $0.lastPathComponent != "DisplayNames.swift" }
        #expect(files.count > 20)
        let code = [#"hasPrefix\("#, #"^\s*case\s+`?\w+`?\s*=\s*""#, #"\b(?:log|logger|Logger|os_log|print|NSLog)\b"#,
                    #"forResource:"#, #"named: ""#]
        // Ordinary words, and two values that are code: the role label the server checks, and the names Whisper
        // is told to expect when the user says them aloud.
        let allowed = ["Mouse and keyboard", "Switch…", "Aura, Trinity, Neo, Synthesis.", "Neo"]
        var found: [String] = []
        for file in files {
            var inBlock = false  // inside a """ literal: every line is text
            for (n, line) in try String(contentsOf: file, encoding: .utf8).components(separatedBy: "\n").enumerated() {
                if line.contains("\"\"\"") { inBlock.toggle(); continue }
                if inBlock {
                    let leaked = Self.leaks(line.replacingOccurrences(of: #"\\\([^)]*\)"#, with: " ", options: .regularExpression))
                    if !leaked.isEmpty { found.append("\(file.lastPathComponent):\(n + 1) \(leaked): \(line)") }
                    continue
                }
                let text = line.replacingOccurrences(of: #"^\s*//.*|\s//(?![^"]*"[^"]*$).*$"#, with: "", options: .regularExpression)
                guard !code.contains(where: { text.range(of: $0, options: .regularExpression) != nil }) else { continue }
                for literal in text.matches(of: /"((?:[^"\\]|\\.)*)"/) {
                    if allowed.contains(String(literal.1)) && (literal.1 != "Neo" || text.contains("requiredHOLDiver")) { continue }
                    let leaked = Self.leaks(String(literal.1).replacingOccurrences(of: #"\\\([^)]*\)"#, with: " ", options: .regularExpression))
                    if !leaked.isEmpty { found.append("\(file.lastPathComponent):\(n + 1) \(leaked): \(literal.1)") }
                }
            }
        }
        #expect(found.isEmpty, "film names on screen:\n\(found.joined(separator: "\n"))")
    }

    /// N4 (display-names.md): the crew show their table symbol; Create and Trinity keep the user's own art. No picture
    /// carries a film name except those two files, and every image the table names is in assets/agents to be bundled.
    @Test func everyAgentHasAnIcon() throws {
        let assets = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("../../../assets/agents")
        for agent in NeoAgentID.allCases {
            switch DisplayNames.picture(agent) {
            case let .image(name):
                #expect([.neo, .trinity].contains(agent), "\(agent) shows the picture \(name)")
                #expect(FileManager.default.fileExists(atPath: assets.appendingPathComponent(name + ".png").path))
            case let .symbol(name):
                #expect(![.neo, .trinity].contains(agent))
                #expect(name == DisplayNames.symbol(agent.rawValue) && !name.isEmpty)
            }
        }
        // The build bundles only what the table names: the eleven named badges stay out of the app.
        let script = try String(contentsOf: assets.appendingPathComponent("../../scripts/build-assets.sh"), encoding: .utf8)
        // Views load agent pictures through the table, never by a fixed file name (code review, 2026-12-21).
        let views = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("../../Sources/AuraUI")
        for name in try FileManager.default.contentsOfDirectory(atPath: views.path) where name.hasSuffix(".swift") {
            let code = try String(contentsOf: views.appendingPathComponent(name), encoding: .utf8)
            #expect(!code.contains(#"AgentPortrait.image(named: ""#), "\(name) loads an agent picture by a fixed name")
        }
        #expect(script.contains("names.json") && !script.contains(#"assets/agents"/*.jpeg"#))
    }
}
