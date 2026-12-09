import Foundation

/// Trinity's handoff for Neo, written between fixed markers (aura.persona.NEO_HANDOFF_START/END).
/// Finding one only offers the Forward card: nothing reaches Neo until the user presses Forward.
public enum NeoHandoff {
    public static let start = "<<NEO HANDOFF>>"
    public static let end = "<<END NEO HANDOFF>>"
    public static let maximum = 4_000
    /// A plan for one Create cycle (`persona.NEO_PLAN_START` on the server).
    public static let planStart = "<<NEO PLAN>>"

    /// The first complete handoff in a reply, trimmed and bounded, or nil.
    public static func extract(from text: String) -> String? {
        // A plan's handoffs are approved together on the plan card, never one by one: forwarding ticket 0
        // alone would open it with no goal check and no approved plan (create-full-cycle-design.md, P2).
        guard !text.contains(planStart) else { return nil }
        guard let open = text.range(of: start),
              let close = text.range(of: end, range: open.upperBound..<text.endIndex) else { return nil }
        let body = text[open.upperBound..<close.lowerBound].trimmingCharacters(in: .whitespacesAndNewlines)
        guard !body.isEmpty else { return nil }
        return String(body.prefix(maximum))
    }

    /// `expected failure` is a ticket's own agreed failure (N11); as a field it ends the check, as on the server.
    static let fields: Set<String> = ["goal", "scope", "non-goals", "acceptance", "check", "expected failure", "crew"]

    /// The handoff's `Check:` command, exactly as Aura's server will run it (W4): everything from
    /// the first `Check:` to the next field, without a code fence or code backticks. Nil when there
    /// is none. Read the same way as `hol_agent.handoff_fields`, so the Forward card shows the
    /// command that will run. A check over several lines used to be cut to its first (2026-12-07).
    public static func check(from handoff: String) -> String? {
        var lines: [String]?
        for raw in handoff.components(separatedBy: .newlines) {
            let parts = raw.trimmingCharacters(in: .whitespaces).split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false)
            if parts.count == 2, fields.contains(parts[0].trimmingCharacters(in: .whitespaces).lowercased()) {
                if lines != nil { break }  // the next field ends the check; a second Check: is not read
                if parts[0].trimmingCharacters(in: .whitespaces).lowercased() == "check" {
                    lines = [parts[1].trimmingCharacters(in: .whitespaces)]
                }
            } else if lines != nil {
                var line = raw
                while let last = line.last, last == " " || last == "\t" { line.removeLast() }
                lines?.append(line)
            }
        }
        guard let lines else { return nil }
        var text = lines.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
        if text.hasPrefix("```") {  // a fenced block: its fence lines aren't the command
            var body = Array(text.components(separatedBy: "\n").dropFirst())
            if body.last?.trimmingCharacters(in: .whitespaces) == "```" { body.removeLast() }
            text = body.joined(separator: "\n")
        }
        let command = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "`"))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return command.isEmpty ? nil : command
    }
}
