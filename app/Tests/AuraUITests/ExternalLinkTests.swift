import Foundation
import Testing
@testable import AuraUI

/// The address a link card opens is the address as it was written, without what was written around it.
///
/// Aura writes addresses as inline code and at the ends of sentences. The card took everything up to the
/// next space, so the closing backtick and the full stop went to the browser with the address, and the
/// site answered "404 - Page not Found" for a page that exists (the user, 2026-12-28).
@Suite struct ExternalLinkTests {
    private func opened(_ source: String) -> [String] { RichMedia.externalLinks(in: source).map(\.url.absoluteString) }

    @Test func anAddressWrittenAsCodeOpensWithoutItsBacktick() {
        #expect(opened("- `https://stackoverflow.com/questions/tagged/qt`") == ["https://stackoverflow.com/questions/tagged/qt"])
        #expect(opened("I suggest the Qt documentation instead: `https://doc.qt.io/`. It is about") == ["https://doc.qt.io/"])
        #expect(opened("use `https://docs.python.org/3/` with `configure logging handlers`") == ["https://docs.python.org/3/"])
    }

    @Test func anAddressAtTheEndOfASentenceOpensWithoutThePunctuation() {
        #expect(opened("See https://doc.qt.io/qt-6/index.html.") == ["https://doc.qt.io/qt-6/index.html"])
        #expect(opened("Is it https://example.com/a?b=1&c=2? Or \"https://example.com/b\", or **https://example.com/c**;")
                == ["https://example.com/a?b=1&c=2", "https://example.com/b", "https://example.com/c"])
        #expect(opened("Two: https://example.com/x, https://example.com/y: and done!") == ["https://example.com/x", "https://example.com/y"])
    }

    @Test func whatBelongsToAnAddressIsKept() {
        // A full stop, a colon or a question mark inside an address, a trailing slash, an underscore, a fragment.
        let kept = ["https://example.com/v1.2/file.tar.gz", "https://example.com:8443/a/", "https://example.com/a_b_",
                    "https://example.com/search?q=a.b", "https://example.com/page#section-2", "https://en.wikipedia.org/wiki/Qt_"]
        for address in kept { #expect(opened("Read \(address) next") == [address]) }
    }

    @Test func anAddressThatIsMarkedOffIsKeptWhole() {
        // Inside a Markdown link, backticks or quotes the address is whole, whatever it ends in (the code review).
        #expect(opened("[Yahoo!](https://en.wikipedia.org/wiki/Yahoo!) and `https://en.wikipedia.org/wiki/Jeopardy!`.")
                == ["https://en.wikipedia.org/wiki/Yahoo!", "https://en.wikipedia.org/wiki/Jeopardy!"])
        let notes = RichMedia.externalLinks(in: "[Release notes](https://example.com/notes/v2.)")
        #expect(notes.map(\.url.absoluteString) == ["https://example.com/notes/v2."] && notes.first?.label == "Release notes")
    }

    @Test func aQuoteInsideAnAddressDoesNotEndIt() {
        #expect(opened("Try https://example.com/search?q=\"qt\"&page=2 next") == ["https://example.com/search?q=%22qt%22&page=2"])
    }

    @Test func aMarkdownLinkKeepsItsLabelAndIsListedOnce() {
        let links = RichMedia.externalLinks(in: "The [Qt docs](https://doc.qt.io/qt-6/) and `https://doc.qt.io/qt-6/`.")
        #expect(links.map(\.url.absoluteString) == ["https://doc.qt.io/qt-6/"] && links.first?.label == "Qt docs")
    }
}
