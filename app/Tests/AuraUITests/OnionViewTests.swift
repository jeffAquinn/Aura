@testable import AuraKit
import Foundation
import Testing
@testable import AuraUI
import WebKit

/// The real page (assets/onion.html) in the web view the app uses.
@MainActor
struct OnionViewTests {
    private static let page = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .appending(path: "../../../assets/onion.html").standardizedFileURL

    private final class Page {
        let journal: OnionJournal
        let bridge: OnionBridge
        let view: WKWebView
        var copied: [String] = []
        var exported: [(name: String, text: String)] = []

        @MainActor init(saved: String? = nil, journal given: OnionJournal? = nil) async throws {
            journal = given ?? OnionJournal(file: FileManager.default.temporaryDirectory
                .appending(path: "onion-\(UUID().uuidString)/journal.json"))
            if let saved { try journal.save(saved) }
            bridge = OnionBridge(page: OnionViewTests.page, journal: journal)
            view = bridge.makeWebView()
            bridge.copy = { [unowned self] in copied.append($0); return true }
            bridge.export = { [unowned self] name, text, _ in exported.append((name, text)); return true }
            for _ in 0..<500 {
                if await (try? js("document.readyState === 'complete' && typeof render === 'function'")) as? Bool == true { return }
                try await Task.sleep(for: .milliseconds(20))
            }
            Issue.record("the page never loaded")
        }

        deinit { try? FileManager.default.removeItem(at: journal.file.deletingLastPathComponent()) }

        @MainActor @discardableResult func js(_ source: String) async throws -> Any? {
            try await withCheckedThrowingContinuation { (done: CheckedContinuation<String?, Error>) in
                // As JSON, so the value can cross back; the page's own policy forbids eval.
                view.evaluateJavaScript(source) { value, error in
                    if let error { return done.resume(throwing: error) }
                    let data = value.flatMap { try? JSONSerialization.data(withJSONObject: [$0]) }
                    done.resume(returning: data.flatMap { String(data: $0, encoding: .utf8) })
                }
            }.flatMap { try (JSONSerialization.jsonObject(with: Data($0.utf8)) as? [Any])?.first }
        }

        @MainActor func text(_ source: String) async throws -> String { try await js(source) as? String ?? "" }
        @MainActor func number(_ source: String) async throws -> Double { (try await js(source) as? NSNumber)?.doubleValue ?? .nan }

        /// Logs through the form, as a person does.
        @MainActor func log(_ xp: Int, _ note: String = "a note", pivot: Bool = false) async throws {
            try await js("""
                document.getElementById('xpSelect').value = '\(xp)';
                document.getElementById('noteInput').value = \(String(data: JSONEncoder().encode(note), encoding: .utf8)!);
                document.getElementById('inhibitoryFlag').checked = \(pivot);
                document.getElementById('logForm').requestSubmit(); null
                """)
        }

        @MainActor func click(_ id: String) async throws {
            try await js("document.getElementById('\(id)').dispatchEvent(new MouseEvent('click', {bubbles: true})); null")
        }

        @MainActor func until(_ what: String, _ met: () -> Bool) async throws {
            for _ in 0..<250 where !met() { try await Task.sleep(for: .milliseconds(20)) }
            #expect(met(), "\(what)")
        }
    }

    @Test func aNewJournalStartsEmpty() async throws {
        let page = try await Page()
        #expect(try await page.number("state.logs.length") == 0)
        #expect(try await page.text("JSON.stringify(state.depth.progression_depth)") == #"{"l1":0,"l2":0,"l3":0}"#)
    }

    @Test func eachRingGainsColourFromTheLayerBeforeIt() async throws {
        let page = try await Page()
        let pull = { (id: String) in try await page.number("Number(document.getElementById('ring-\(id)').style.getPropertyValue('--pull') || NaN)") }
        #expect(try await pull("l1") == 1)
        #expect(try await pull("l2") == 0)
        try await page.log(50)
        #expect(try await pull("l2") == 0.5)
        #expect(try await pull("l3") == 0)
        try await page.log(100)
        #expect(try await pull("l2") == 1)
        #expect(try await page.text("document.getElementById('ring-l2').style.filter") == "")  // the style sheet decides
        try await page.click("ring-l2")
        #expect(try await page.js("document.getElementById('ring-l1').classList.contains('peeled')") as? Bool == true)
        try await page.click("ring-l1")
        #expect(try await page.js("document.getElementById('ring-l1').classList.contains('peeled')") as? Bool == false)
    }

    @Test func theCoreStaysLockedUntilLayerThreeIsReached() async throws {
        let page = try await Page()
        try await page.click("ring-core")
        #expect(try await page.text("state.selectedLayer") == "l1")
        try await page.log(50, "caught a bias", pivot: true)  // the reflection card appears, and the gate holds
        #expect(try await page.text("state.selectedLayer") == "l1")
        #expect(try await page.text("document.getElementById('socraticContainer').innerText").contains("long-term integrity"))
        try await page.js("state.depth.progression_depth = {l1: 100, l2: 100, l3: 100}; render()")
        try await page.click("ring-core")
        #expect(try await page.text("state.selectedLayer") == "core")
        // The Core reflects the three layers; nothing is logged into it.
        #expect(try await page.text("getComputedStyle(document.getElementById('logForm')).display") == "none")
        #expect(try await page.text("Object.keys(state.depth.progression_depth).join()") == "l1,l2,l3")
    }

    @Test func turningTheGateOnLeavesALockedLayer() async throws {
        let page = try await Page()
        try await page.click("strictPeelToggle")
        try await page.click("ring-l3")
        #expect(try await page.text("state.selectedLayer") == "l3")
        try await page.click("strictPeelToggle")
        #expect(try await page.text("state.selectedLayer") == "l1")
    }

    @Test func workInOneLayerDoesNotLowerAnothersGrade() async throws {
        let page = try await Page()
        #expect(try await page.text("computeProgressivity('l1').grade") == "–")
        try await page.log(100)
        let before = try await page.text("JSON.stringify(computeProgressivity('l1'))")
        try await page.click("ring-l2")
        try await page.log(25)
        #expect(try await page.text("JSON.stringify(computeProgressivity('l1'))") == before)
        #expect(try await page.text("computeProgressivity('l1').grade") == "S")
        #expect(try await page.text("computeProgressivity('l2').grade") == "D")
    }

    @Test func aNoteIsShownAsTextNeverAsMarkup() async throws {
        let page = try await Page()
        try await page.log(50, "<img src=x onerror=\"window.ran = 1\"><b id=planted>hi</b>")
        #expect(try await page.js("document.getElementById('planted') === null") as? Bool == true)
        #expect(try await page.text("document.getElementById('logFeed').innerText").contains("<b id=planted>hi</b>"))
    }

    @Test func theSOPAndTheAuditCarryTheDepths() async throws {
        let page = try await Page()
        try await page.log(50, "first line\n## not a heading")
        let sop = try await page.text("document.getElementById('sopOutput').textContent")
        #expect(sop.contains("L1 50 XP") && sop.contains("L2 0 XP") && sop.contains("AI Architecture (30)"))
        try await page.click("copySopBtn")
        try await page.until("the S.O.P. is copied") { page.copied == [sop] }
        try await page.click("exportAuditBtn")
        try await page.until("the audit is exported") { page.exported.count == 1 }
        let audit = try #require(page.exported.first)
        #expect(audit.name.hasPrefix("uaat_cycle_audit_2") && audit.name.hasSuffix(".md"))
        for part in ["# UAAT v4.1 Cycle Audit", "- Timestamp: 2", "| L1 Core Loop | 50 |", "| L2 Inference Filter | 0 |",
                     "| L3 Value Alignment | 0 |", "first line ## not a heading", sop] {
            #expect(audit.text.contains(part), "missing: \(part)")
        }
        #expect(!audit.text.contains("\n## not a heading") && !audit.text.contains("undefined"))
    }

    @Test func theJournalOutlivesTheWindow() async throws {
        let first = try await Page()
        try await first.log(50, "kept")
        try await first.until("the journal is saved") { (try? first.journal.load())?.json?.contains("kept") == true }
        let saved = try #require(try first.journal.load().json)
        let second = try await Page(saved: saved)
        #expect(try await second.text("document.getElementById('logFeed').innerText").contains("kept"))
        #expect(try await second.number("state.depth.progression_depth.l1") == 50)
    }

    @Test func aDamagedJournalStillOpens() async throws {
        let page = try await Page(saved: #"{"selectedLayer":"zz","activeInterest":7,"logs":[null,{"layer":"l1","note":"ok","xp":25}],"depth":{"progression_depth":{"l1":"x"}}}"#)
        #expect(try await page.text("state.selectedLayer") == "l1")
        #expect(try await page.number("state.logs.length") == 1)
        #expect(try await page.text("document.getElementById('gradesRow').innerText").contains("NaN") == false)
        try await page.log(50)
        #expect(try await page.number("state.depth.progression_depth.l1") == 50)
    }

    @Test func resetAsksFirstAndClearsTheControls() async throws {
        let page = try await Page()
        try await page.js("const s = document.getElementById('interestSelect'); s.value = 'Art'; s.dispatchEvent(new Event('change')); null")
        try await page.log(50)
        try await page.click("resetBtn")
        #expect(try await page.number("state.logs.length") == 1)
        try await page.click("resetBtn")
        #expect(try await page.number("state.logs.length") == 0)
        #expect(try await page.text("document.getElementById('interestSelect').value") == "AI Architecture")
    }

    @Test func aRingOpensFromTheKeyboard() async throws {
        let page = try await Page()
        try await page.js("state.depth.progression_depth.l1 = 100; render()")
        try await page.js("document.getElementById('ring-l2').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true})); null")
        #expect(try await page.text("state.selectedLayer") == "l2")
    }

    @Test func aFailedSaveIsSaid() async throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: "onion-\(UUID().uuidString)")
        try Data().write(to: folder)  // a file where the journal's folder should be
        defer { try? FileManager.default.removeItem(at: folder) }
        let page = try await Page(journal: OnionJournal(file: folder.appending(path: "journal.json")))
        try await page.log(50)
        for _ in 0..<250 where try await page.text("document.getElementById('status').textContent").isEmpty {
            try await Task.sleep(for: .milliseconds(20))
        }
        #expect(try await page.text("document.getElementById('status').textContent").contains("not saved"))
    }

    @Test func theWarningThatNothingIsSavedStays() async throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: "onion-\(UUID().uuidString)")
        let file = folder.appending(path: "journal.json")
        try FileManager.default.createDirectory(at: file, withIntermediateDirectories: true)  // reading it throws
        let page = try await Page(journal: OnionJournal(file: file))
        let notice = "document.getElementById('notice').innerText"
        #expect(try await page.text(notice).contains("nothing you do here will be saved"))
        try await page.log(50)
        try await page.click("ring-l1")
        #expect(try await page.text(notice).contains("nothing you do here will be saved"))
    }

    @Test func aJournalMovedAsideIsNamed() async throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: "onion-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let file = folder.appending(path: "journal.json")
        try Data("{\"logs\":[".utf8).write(to: file)
        let page = try await Page(journal: OnionJournal(file: file))
        let aside = try #require(try FileManager.default.contentsOfDirectory(atPath: folder.path).first)
        #expect(try await page.text("document.getElementById('notice').innerText").contains(aside))
        try await page.log(50)  // the new journal still saves
        try await page.until("the new journal is saved") { (try? page.journal.load())?.json?.contains("a note") == true }
    }

    @Test func messagesStayInViewWhenScrolled() async throws {
        let page = try await Page()
        page.view.frame = NSRect(x: 0, y: 0, width: 800, height: 500)
        try await page.js("window.scrollTo(0, 700); null")
        try await page.log(50, "")
        for _ in 0..<100 where try await page.number("window.scrollY") < 100 { try await Task.sleep(for: .milliseconds(20)) }
        #expect(try await page.number("window.scrollY") > 100)
        let top = try await page.number("document.getElementById('status').getBoundingClientRect().top")
        let height = try await page.number("document.getElementById('status').getBoundingClientRect().height")
        #expect(top >= 0 && top < 300 && height > 0)
    }

    @Test func thePageCannotReachTheNetworkOrLeave() async throws {
        let page = try await Page()
        let fetched = try await page.view.callAsyncJavaScript(
            "try { await fetch('http://127.0.0.1:9/'); return 'sent' } catch (e) { return 'refused' }",
            arguments: [:], contentWorld: .page) as? String
        #expect(fetched != "sent")
        #expect(try await page.text("document.querySelector('meta[http-equiv=Content-Security-Policy]')?.content ?? ''").contains("default-src 'none'"))
        try await page.js("location.href = 'https://example.com/'; null")
        try await Task.sleep(for: .milliseconds(300))
        #expect(page.view.url?.standardizedFileURL == Self.page)
    }
}
