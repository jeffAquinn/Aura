import Foundation

/// New lines and lists in the chat box (the user, 2026-12-21). Each edit is given as a range to replace, so the
/// box's own editor makes it: the caret, undo and spell checking go on as with typing.
public enum ComposerText {
    public struct Edit: Equatable, Sendable {
        public let range: NSRange
        public let text: String
    }

    public enum ListKind: Sendable { case bullets, numbers }

    private static let item = try! NSRegularExpression(pattern: #"^([ \t]*)(?:([-*•])|(\d{1,3})([.)]))[ \t]+"#)

    /// A new line at the caret. In a list it starts the next item; on an empty item it ends the list.
    public static func newLine(in text: String, at selection: NSRange) -> Edit {
        let all = text as NSString
        let line = all.lineRange(for: NSRange(location: selection.location, length: 0))
        let content = all.substring(with: line).trimmingCharacters(in: .newlines) as NSString
        guard let mark = item.firstMatch(in: content as String, range: NSRange(location: 0, length: content.length)),
              selection.location >= line.location + mark.range.length else { return Edit(range: selection, text: "\n") }
        if mark.range.length == content.length || content.substring(from: mark.range.length).allSatisfy(\.isWhitespace) {
            return Edit(range: NSRange(location: line.location, length: content.length), text: "")
        }
        let indent = content.substring(with: mark.range(at: 1))
        if mark.range(at: 2).location != NSNotFound {
            return Edit(range: selection, text: "\n\(indent)\(content.substring(with: mark.range(at: 2))) ")
        }
        let next = (Int(content.substring(with: mark.range(at: 3))) ?? 0) + 1
        return Edit(range: selection, text: "\n\(indent)\(next)\(content.substring(with: mark.range(at: 4))) ")
    }

    /// An empty line at the caret, never more than one.
    public static func newParagraph(in text: String, at selection: NSRange) -> Edit {
        let before = (text as NSString).substring(to: selection.location)
        let have = before.isEmpty ? 2 : before.reversed().prefix { $0 == "\n" }.count
        return Edit(range: selection, text: String(repeating: "\n", count: max(0, 2 - have)))
    }

    /// Makes the selected lines (or the caret's line) a list. Lines already in that kind of list leave it.
    public static func list(_ kind: ListKind, in text: String, at selection: NSRange) -> Edit {
        let all = text as NSString
        var range = all.lineRange(for: selection)
        if range.length > 0, all.substring(with: range).hasSuffix("\n") { range.length -= 1 }
        let lines = all.substring(with: range).components(separatedBy: "\n")
        func mark(_ line: String) -> NSTextCheckingResult? {
            item.firstMatch(in: line, range: NSRange(location: 0, length: (line as NSString).length))
        }
        let group = kind == .bullets ? 2 : 3
        let filled = lines.filter { !$0.allSatisfy(\.isWhitespace) }
        let leaving = !filled.isEmpty && filled.allSatisfy { mark($0).map { $0.range(at: group).location != NSNotFound } ?? false }
        var numbers: [(indent: String, last: Int)] = []  // one count for each level of a nested list
        let out = lines.map { line -> String in
            if line.allSatisfy(\.isWhitespace) && lines.count > 1 { return line }
            let found = mark(line)
            let bare = found.map { (line as NSString).substring(from: $0.range.length) } ?? line
            let indent = found.map { (line as NSString).substring(with: $0.range(at: 1)) } ?? ""
            if leaving { return indent + bare }
            if kind == .bullets { return indent + "- " + bare }
            while let level = numbers.last, level.indent.count > indent.count { numbers.removeLast() }
            if numbers.last?.indent.count != indent.count { numbers.append((indent, 0)) }
            numbers[numbers.count - 1].last += 1
            return "\(indent)\(numbers[numbers.count - 1].last). \(bare)"
        }
        return Edit(range: range, text: out.joined(separator: "\n"))
    }

    public static func applying(_ edit: Edit, to text: String) -> String {
        (text as NSString).replacingCharacters(in: edit.range, with: edit.text)
    }
}
