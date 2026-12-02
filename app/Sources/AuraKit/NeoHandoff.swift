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
}
