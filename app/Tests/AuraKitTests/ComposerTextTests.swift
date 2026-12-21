import Foundation
import Testing
@testable import AuraKit

/// New lines and lists in the chat box (the user, 2026-12-21). "|" is the caret.
struct ComposerTextTests {
    private func at(_ marked: String) -> (String, NSRange) {
        let caret = (marked as NSString).range(of: "|").location
        return (marked.replacingOccurrences(of: "|", with: ""), NSRange(location: caret, length: 0))
    }

    @Test(arguments: [
        ("One.|", "One.\n"), ("One.| Two.", "One.\n Two."), ("- milk|", "- milk\n- "), ("  * milk|", "  * milk\n  * "),
        ("1. first|", "1. first\n2. "), ("a\n9) nine|", "a\n9) nine\n10) "), ("- milk\n- |", "- milk\n"), ("1. |", ""),
        ("|- milk", "\n- milk"), ("-5 degrees|", "-5 degrees\n"), ("Café 🙂|", "Café 🙂\n"),
    ])
    func aNewLineGoesOnWithAList(_ marked: String, _ after: String) {
        let (text, caret) = at(marked)
        #expect(ComposerText.applying(ComposerText.newLine(in: text, at: caret), to: text) == after)
    }

    @Test(arguments: [("One.|", "One.\n\n"), ("One.\n|", "One.\n\n"), ("One.\n\n|", "One.\n\n"), ("|", "")])
    func aParagraphLeavesOneEmptyLine(_ marked: String, _ after: String) {
        let (text, caret) = at(marked)
        #expect(ComposerText.applying(ComposerText.newParagraph(in: text, at: caret), to: text) == after)
    }

    @Test func aNestedListKeepsItsLevels() {
        let text = "- fruit\n  - apple\n  - pear\n- tea"
        func change(_ kind: ComposerText.ListKind, _ s: String) -> String {
            ComposerText.applying(ComposerText.list(kind, in: s, at: NSRange(location: 0, length: (s as NSString).length)), to: s)
        }
        #expect(change(.numbers, text) == "1. fruit\n  1. apple\n  2. pear\n2. tea")
        #expect(change(.bullets, text) == "fruit\n  apple\n  pear\ntea")
    }

    @Test func listsAreMadeAndUnmade() {
        let text = "milk\neggs\n\ntea"
        let all = NSRange(location: 0, length: (text as NSString).length)
        let bullets = ComposerText.applying(ComposerText.list(.bullets, in: text, at: all), to: text)
        #expect(bullets == "- milk\n- eggs\n\n- tea")
        let whole = NSRange(location: 0, length: (bullets as NSString).length)
        #expect(ComposerText.applying(ComposerText.list(.numbers, in: bullets, at: whole), to: bullets) == "1. milk\n2. eggs\n\n3. tea")
        #expect(ComposerText.applying(ComposerText.list(.bullets, in: bullets, at: whole), to: bullets) == text)
        #expect(ComposerText.applying(ComposerText.list(.bullets, in: "a\nb", at: NSRange(location: 3, length: 0)), to: "a\nb") == "a\n- b")
        #expect(ComposerText.applying(ComposerText.list(.numbers, in: "", at: NSRange(location: 0, length: 0)), to: "") == "1. ")
    }
}
