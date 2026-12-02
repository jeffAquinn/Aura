import Foundation

/// Trinity's handoff for Neo, written between fixed markers (aura.persona.NEO_HANDOFF_START/END).
/// Finding one only offers the Forward card: nothing reaches Neo until the user presses Forward.
public enum NeoHandoff {
    public static let start = "<<NEO HANDOFF>>"
    public static let end = "<<END NEO HANDOFF>>"
    public static let maximum = 4_000

    /// The first complete handoff in a reply, trimmed and bounded, or nil.
    public static func extract(from text: String) -> String? {
        guard let open = text.range(of: start),
              let close = text.range(of: end, range: open.upperBound..<text.endIndex) else { return nil }
        let body = text[open.upperBound..<close.lowerBound].trimmingCharacters(in: .whitespacesAndNewlines)
        guard !body.isEmpty else { return nil }
        return String(body.prefix(maximum))
    }

    /// The handoff's `Check:` command, exactly as Aura's server will run it (W4): the first
    /// `Check:` line, trimmed, without code backticks. Nil when there is none. Parsed the same way
    /// as `hol_agent._open_handoff_ticket`, so the Forward card shows the command that will run.
    public static func check(from handoff: String) -> String? {
        for line in handoff.split(separator: "\n", omittingEmptySubsequences: false) {
            let parts = line.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false)
            guard parts.count == 2,
                  parts[0].trimmingCharacters(in: .whitespaces).lowercased() == "check" else { continue }
            let command = parts[1].trimmingCharacters(in: .whitespaces)
                .trimmingCharacters(in: CharacterSet(charactersIn: "`"))
                .trimmingCharacters(in: .whitespaces)
            return command.isEmpty ? nil : command
        }
        return nil
    }
}
