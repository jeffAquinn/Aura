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
            view.frame = CGRect(x: 0, y: 0, width: 1180, height: 800)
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
                if (\(pivot)) {
                  document.getElementById('stoppedInput').value = 'defending the first draft';
                  document.getElementById('patternSelect').value = 'Anchoring';
                }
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
        #expect(try await page.text("document.getElementById('socraticContainer').innerText").contains("make room for"))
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
        #expect(sop.contains("Core Loop 50 XP") && sop.contains("Inference Filter 0 XP") && sop.contains("AI Architecture (30)"))
        try await page.click("copySopBtn")
        try await page.until("the S.O.P. is copied") { page.copied == [sop] }
        try await page.click("exportAuditBtn")
        try await page.until("the audit is exported") { page.exported.count == 1 }
        let audit = try #require(page.exported.first)
        #expect(audit.name.hasPrefix("uaat_cycle_audit_2") && audit.name.hasSuffix(".md"))
        for part in ["# UAAT v4.1 Cycle Audit", "- Timestamp: 2", "| Core Loop | 50 |", "| Inference Filter | 0 |",
                     "| Value Alignment | 0 |", "first line ## not a heading", sop] {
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
        #expect(try await page.number("state.depth.progression_depth.l1") == 75)  // includes the recovered note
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

    /// A journal whose notes are `days` old, one each.
    private func journal(_ notes: [(days: Double, note: String)], interest: String = "Art", extra: String = "") throws -> String {
        let logs = notes.map { entry in
            ["id": 1, "layer": "l1", "metric": "Reactionary Depth", "interest": interest, "xp": 50, "inhibitory": false,
             "note": entry.note, "ts": ISO8601DateFormatter().string(from: Date(timeIntervalSinceNow: -entry.days * 86400))] as [String: Any]
        }
        let data = try JSONSerialization.data(withJSONObject: logs)
        return "{\"logs\":\(String(data: data, encoding: .utf8)!)\(extra)}"
    }

    private let ideas = "document.getElementById('interestIdeas').innerText"
    private let interests = "state.interests.join('|')"

    @Test func aTopicIsSuggestedOnlyPastTheThreshold() async throws {
        let music = "Practised jazz piano slowly."
        // Enough notes on one day, or enough days with too few notes, or notes too old: nothing yet.
        for days in [[0.0, 0, 0], [0, 3], [0, 100, 120]] {
            let page = try await Page(saved: journal(days.map { (days: $0, note: music) }))
            #expect(try await page.text(ideas).isEmpty, "\(days)")
        }
        let page = try await Page(saved: journal([(0, music), (2, music), (4, "More jazz piano today.")]))
        let idea = try await page.text(ideas)
        #expect(idea.contains("jazz piano") && idea.contains("3 of your notes"))
        #expect(try await !page.text(interests).lowercased().contains("jazz"))  // suggested, never added by itself
        try await page.js("document.querySelector('[data-add]').click(); null")
        #expect(try await page.text(interests).hasSuffix("|Jazz Piano"))
        #expect(try await page.text("state.activeInterest") == "Jazz Piano")
        #expect(try await page.text(ideas).isEmpty)
    }

    @Test func notInterestedStaysSaid() async throws {
        let notes = [(days: 0.0, note: "jazz piano"), (days: 2.0, note: "jazz piano"), (days: 4.0, note: "jazz piano")]
        let first = try await Page(saved: journal(notes))
        try await first.js("document.querySelector('[data-dismiss]').click(); null")
        #expect(try await first.text(ideas).isEmpty)
        try await first.until("the answer is saved") { (try? first.journal.load())?.json?.contains("\"dismissed\":[\"jazz piano\"]") == true }
        let second = try await Page(saved: try #require(try first.journal.load().json))
        #expect(try await second.text(ideas).isEmpty)
        try await second.js("addInterest('Jazz Piano'); null")  // typing it in takes the answer back
        #expect(try await second.number("state.dismissed.length") == 0)
    }

    @Test func theUserAddsAndRemovesInterests() async throws {
        let page = try await Page()
        let add = { (name: String) in
            try await page.js("document.getElementById('interestInput').value = \"\(name)\"; document.getElementById('interestForm').requestSubmit(); null")
        }
        try await add("  Music   theory ")
        #expect(try await page.text("document.getElementById('interestSelect').value") == "Music theory")
        try await add("music THEORY")  // the same one again
        #expect(try await page.number("state.interests.length") == 6)
        try await page.log(50)
        #expect(try await page.number("state.depth.interest_tag_map['Music theory']") == 30)
        try await page.js("document.querySelector('[data-remove=\"Music theory\"]').click(); null")
        #expect(try await page.number("state.interests.length") == 5)
        #expect(try await page.number("state.logs.length") == 1)
        try await add("Music theory")
        #expect(try await page.number("state.depth.interest_tag_map['Music theory']") == 30)  // what it had comes back
        for _ in 0..<5 { try await page.js("document.querySelector('[data-remove]').click(); null") }
        try await page.js("document.querySelector('[data-remove]').click(); null")
        #expect(try await page.number("state.interests.length") == 1)  // never none
    }

    @Test func anInterestsNameIsTextAndMayBeAnything() async throws {
        let page = try await Page()
        try await page.js("addInterest('<b id=planted>\"x'); addInterest('constructor'); addInterest('__proto__'); null")
        #expect(try await page.js("document.getElementById('planted') === null") as? Bool == true)
        try await page.log(50)
        #expect(try await page.number("state.depth.interest_tag_map['__proto__']") == 30)
        try await page.until("it is saved") { (try? page.journal.load())?.json?.contains("\"__proto__\":30") == true }
        let again = try await Page(saved: try #require(try page.journal.load().json))
        #expect(try await again.number("state.depth.interest_tag_map['__proto__']") == 30)
        #expect(try await again.number("state.depth.interest_tag_map['constructor']") == 0)
    }

    @Test func anOlderInterestFadesInRankButKeepsItsXP() async throws {
        let old = try journal([(200, "a"), (201, "b")], interest: "Art",
                              extra: ",\"depth\":{\"progression_depth\":{\"l1\":100},\"interest_tag_map\":{\"Art\":60}}")
        let page = try await Page(saved: old)  // a journal from before interests could change
        #expect(try await page.number("state.interests.length") == 5)
        try await page.log(50)  // AI Architecture, today: 30 against Art's faded 60
        #expect(try await page.text("document.getElementById('interestSelect').options[0].value") == "AI Architecture")
        #expect(try await page.text("document.getElementById('interestMap').innerText").contains("quiet lately"))
        #expect(try await page.text("capturedInterests()") == "AI Architecture (30)")
    }

    @Test func addingAnInterestLeavesGradesAlone() async throws {
        let page = try await Page()
        try await page.log(100)
        let before = try await page.text("JSON.stringify(computeProgressivity('l1'))")
        try await page.js("INTEREST_CATALOG.forEach(addInterest); addInterest('AI Architecture'); null")
        #expect(try await page.text("JSON.stringify(computeProgressivity('l1'))") == before)
    }

    @Test func eachInterestHasItsOwnJourneyAndReview() async throws {
        let page = try await Page()
        try await page.js("""
            $('project').value = '<b id=planted>Prototype</b>';
            $('accomplishment').value = 'Launched';
            $('lesson').value = 'Measure first'; null
            """)
        try await page.log(100, "First release", pivot: true)
        try await page.click("ring-l2")
        #expect(try await !page.text("$('review').innerText").contains("Launched"))
        try await page.js("$('noteInput').value = 'draft'; addInterest('Art'); null")
        #expect(try await page.text("$('noteInput').value").isEmpty)
        #expect(try await page.number("momentum()") == 1.25)
        #expect(try await page.text("computeProgressivity('l1').grade") == "–")
        #expect(try await page.js("!isLayerUnlocked('l2') && !state.socraticPrompt && !state.reflectionRequirement") as? Bool == true)
        #expect(try await page.number("document.querySelectorAll('#densityMap .bar').length") == 0)
        try await page.log(25, "Sketch")
        #expect(try await !page.text("buildCycleAudit(new Date())").contains("First release"))
        try await page.js("addInterest('AI Architecture'); null")
        #expect(try await page.text("$('noteInput').value") == "draft")
        #expect(try await page.text("state.selectedLayer") == "l2")
        #expect(try await page.number("state.depth.progression_depth.l1") == 125)
        let again = try await Page(saved: page.text("JSON.stringify(state)"))
        try await again.click("ring-l1")
        let review = try await again.text("$('review').innerText")
        for word in ["Prototype", "Launched", "Measure first", "First release"] { #expect(review.contains(word)) }
        #expect(!review.contains("Sketch"))
        #expect(try await again.js("$('planted') === null") as? Bool == true)
        #expect(try await !again.text("buildCycleAudit(new Date())").contains("Sketch"))
    }

    @Test func oldMixedHistorySplitsWithoutTruncatingProjects() async throws {
        let page = try await Page(saved: """
            {"activeInterest":"Art","depth":{"progression_depth":{"l1":999}},
             "logs":[{"layer":"l1","interest":"Art","xp":25,"note":"first","project":"Mural"},
                     {"layer":"l1","interest":"Engineering","xp":100,"note":"bridge"}]}
            """)
        #expect(try await page.number("state.depth.progression_depth.l1") == 25)
        for _ in 0..<9 { try await page.log(25) }
        #expect(try await page.text("$('review').innerText").contains("Mural"))
        #expect(try await !page.text("$('review').innerText").contains("bridge"))
        try await page.js("document.querySelector('[data-focus=Engineering]').click(); null")
        #expect(try await page.number("state.depth.progression_depth.l1") == 100)
        #expect(try await page.text("$('review').innerText").contains("bridge"))
    }

    @Test func localFlowOpensGhostLayersAndUpdatesWithoutAwardingXP() async throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        let journal = OnionJournal(file: folder.appending(path: "journal.json"))
        let flow = OnionJournal(file: journal.file.appendingPathExtension("flow"))
        let snapshot = #"{"epoch":"","topics":[{"interest":"AI Architecture","words":["sharding","latency"],"mode":"core","connections":2,"lastResolution":2}]}"#
        try flow.save(snapshot)
        let page = try await Page(journal: journal)
        for _ in 0..<150 where try await page.text("state.selectedLayer") != "core" {
            try await Task.sleep(for: .milliseconds(20))
        }
        #expect(try await page.text("state.selectedLayer") == "core")
        #expect(try await page.text("$('flowTopic').innerText").contains("sharding"))
        #expect(try await page.number("document.querySelectorAll('#journey .ghost').length") == 3)
        #expect(try await page.number("state.depth.progression_depth.l1") == 0)
        try await page.click("ring-l1")
        #expect(try await page.text("state.selectedLayer") == "l1")
        try await page.js("addInterest('Art'); null")
        #expect(try await page.js("$('flowPanel').hidden && !isLayerUnlocked('l2')") as? Bool == true)
        try await page.js("addInterest('AI Architecture'); null")
        try flow.save(snapshot.replacingOccurrences(of: "core", with: "bridge"))
        NotificationCenter.default.post(name: OnionJournal.growthArrived, object: journal.file)
        for _ in 0..<150 where try await page.text("suggested()") != "l1" {
            try await Task.sleep(for: .milliseconds(20))
        }
        #expect(try await page.text("$('flowSummary').innerText").contains("familiar example"))
        #expect(try await page.number("document.querySelectorAll('#journey .ghost').length") == 0)
        try await page.click("resetBtn")
        try await page.click("resetBtn")
        try await page.until("confirmed reset clears the local topic index") {
            !FileManager.default.fileExists(atPath: flow.file.path)
        }
    }

    @Test func aFlowUpdateProtectsTheDraftAndRespectsPauseAndReset() async throws {
        let page = try await Page()
        try await page.js("""
          $('noteInput').value = 'not finished';
          const reviewData = {epoch:'',topics:[{interest:state.activeInterest,words:['<b id=planted>test</b>'],mode:'deep'}]};
          receiveFlow(reviewData); null
          """)
        #expect(try await page.text("state.selectedLayer") == "l1")
        #expect(try await page.text("$('noteInput').value") == "not finished")
        #expect(try await page.js("!$('planted') && isLayerUnlocked('l2')") as? Bool == true)
        try await page.js("$('autoGrowth').click(); null")
        #expect(try await page.js("$('flowPanel').hidden && !isLayerUnlocked('l2')") as? Bool == true)
        try await page.js("$('autoGrowth').click(); null")
        try await page.click("resetBtn")
        try await page.click("resetBtn")
        try await page.js("receiveFlow(reviewData); null")
        #expect(try await page.js("$('flowPanel').hidden && !isLayerUnlocked('l2')") as? Bool == true)
    }

    @Test func closedWindowCatchesUpAndAcknowledgesOnlyAfterSave() async throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        let journal = OnionJournal(file: folder.appending(path: "journal.json"))
        let inbox = OnionJournal(file: journal.file.appendingPathExtension("inbox"))
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let entry = #"{"autoID":"first","interest":"AI Architecture","layer":"l1","note":"I learned timing","lesson":"I learned timing","ts":"2026-12-20T13:45:30Z"}"#
        try inbox.save(#"{"events":["# + entry + "]}")
        let page = try await Page(journal: journal)
        try await page.until("first event acknowledged") { (try? journal.pendingGrowth().isEmpty) == true }
        #expect(try await page.number("state.depth.progression_depth.l1") == 25)
        try inbox.save(#"{"events":["# + entry.replacingOccurrences(of: "first", with: "next") + "]}")
        NotificationCenter.default.post(name: OnionJournal.growthArrived, object: journal.file)
        try await page.until("live event acknowledged") { (try? journal.pendingGrowth().isEmpty) == true }
        #expect(try await page.number("state.depth.progression_depth.l1") == 50)
        let reopened = try await Page(saved: journal.load().json)
        #expect(try await reopened.number("state.depth.progression_depth.l1") == 50)
    }

    @Test func automaticGrowthArrivesOnceAndCanBeUndone() async throws {
        let page = try await Page()
        try await page.js("""
            $('noteInput').value = 'unsent';
            const inbox = [{autoID: 'unique', interest: 'Art', layer: 'l1', note: 'I learned shading',
                            lesson: 'I learned shading', ts: new Date().toISOString()}];
            receiveGrowth(inbox); receiveGrowth(inbox); null
            """)
        #expect(try await page.number("state.logs.length") == 1)
        #expect(try await page.number("state.depth.progression_depth.l1") == 0)
        #expect(try await page.text("$('noteInput').value") == "unsent")
        try await page.js("addInterest('Art'); null")
        #expect(try await page.number("state.depth.progression_depth.l1") == 25)
        #expect(try await page.text("$('review').innerText").contains("I learned shading"))
        try await page.js("document.querySelector('[data-undo]').click(); null")
        #expect(try await page.number("state.depth.progression_depth.l1") == 0)
        #expect(try await page.number("state.logs.length") == 0)
    }

    @Test func journeyReturnsToTheAccessibleMap() async throws {
        let page = try await Page()
        try await page.log(100)
        try await page.js("document.querySelector('[data-go=l2]').click(); null")
        #expect(try await page.text("$('activeLayerTitle').innerText") == "Inference Filter")
        #expect(try await page.js("$('orbWrap').classList.contains('travel') === orb.drawing") as? Bool == true)
        try await page.click("overview")
        #expect(try await page.js("!$('orbWrap').classList.contains('travel')") as? Bool == true)
        #expect(try await page.text("state.selectedLayer") == "l2")
    }

    /// The same note today, two and four days ago: past the threshold.
    private func thrice(_ note: String, extra: String = "") throws -> String {
        try journal([0.0, 2, 4].map { (days: $0, note: note) }, extra: extra)
    }

    @Test func anInterestComesBackWhateverItsCapitals() async throws {
        let page = try await Page()
        try await page.js("addInterest('Music'); null")
        try await page.log(50)
        try await page.js("removeInterest('Music'); addInterest('music'); null")
        #expect(try await page.number("state.depth.interest_tag_map['music']") == 30)
        #expect(try await page.number("strengthOf('music')") > 29)
    }

    @Test func contractionsAndLinksAreNotTopics() async throws {
        let page = try await Page(saved: thrice("I didn’t react, they're calm, can't say. See https://example.com/abcd?q=wxyz or www.sample.org/page"))
        #expect(try await page.text("interestIdeas().map(i => i.term).join()") == "react,calm")
        let owner = try await Page(saved: thrice("Beethoven's sonatas"))
        #expect(try await owner.text("interestIdeas().map(i => i.term).join()") == "beethoven sonatas")
    }

    @Test func anInterestUsedTodayIsNotQuiet() async throws {
        let page = try await Page(saved: journal([(days: 300, note: "a"), (days: 301, note: "b"), (days: 0, note: "c")],
                                                 extra: ",\"depth\":{\"interest_tag_map\":{\"Art\":660}}"))
        #expect(try await !page.text("document.getElementById('interestMap').innerText").contains("quiet"))
    }

    @Test func decliningATopicLeavesOthersAlone() async throws {
        let declined = ",\"dismissed\":[\"morning music\",\"engineering\"]"
        let terms = "interestIdeas().map(i => i.term).join()"
        // Only ever seen inside the declined pair, its words aren't offered one by one.
        let pair = try await Page(saved: thrice("morning music", extra: declined))
        #expect(try await pair.text(terms) == "")
        let wider = try await Page(saved: journal([0.0, 2, 4].map { (days: $0, note: "morning music") }
                                                  + [1.0, 3, 5].map { (days: $0, note: "music") }, extra: declined))
        #expect(try await wider.text(terms) == "music")
        // Two declined pairs that share a word don't add up to it.
        let two = try await Page(saved: journal([0.0, 2, 4].map { (days: $0, note: "morning music") }
                                                + [1.0, 3, 5].map { (days: $0, note: "evening music") },
                                                extra: ",\"dismissed\":[\"morning music\",\"evening music\"]"))
        #expect(try await two.text(terms) == "")
        let narrower = try await Page(saved: thrice("prompt engineering", extra: declined))
        #expect(try await narrower.text(terms) == "prompt engineering")
    }

    @Test func resetErasesNotesButKeepsTheUsersInterests() async throws {
        let page = try await Page()
        try await page.js("addInterest('Music'); dismiss('jazz'); null")
        try await page.log(50)
        try await page.click("resetBtn")
        try await page.click("resetBtn")
        #expect(try await page.number("state.logs.length") == 0)
        #expect(try await page.number("state.depth.interest_tag_map['Music']") == 0)
        #expect(try await page.text(interests).hasSuffix("|Music"))
        #expect(try await page.text("state.dismissed.join()") == "jazz")
    }

    /// A full pivot, through the form: what was stopped, why, and what it became.
    private func pivot(_ page: Page, _ xp: Int = 100, stopped: String = "patching the old parser", why: String = "shipping something that lasts",
                       pattern: String = "Sunk cost") async throws {
        try await page.js("""
            document.getElementById('inhibitoryFlag').click();
            document.getElementById('patternSelect').value = '\(pattern)';
            document.getElementById('stoppedInput').value = '\(stopped)';
            document.getElementById('whyInput').value = '\(why)';
            document.getElementById('xpSelect').value = '\(xp)';
            document.getElementById('noteInput').value = 'a smaller parser with tests';
            document.getElementById('logForm').requestSubmit(); null
            """)
    }

    @Test func aPivotSaysWhatWasStopped() async throws {
        let page = try await Page()
        let shown = "getComputedStyle(document.getElementById('pivotFields')).display"
        #expect(try await page.text(shown) == "none")
        try await page.click("inhibitoryFlag")
        #expect(try await page.text(shown) != "none")
        try await page.js("document.getElementById('noteInput').value = 'x'; document.getElementById('logForm').requestSubmit(); null")
        #expect(try await page.number("state.logs.length") == 0)  // a pivot from nothing isn't one
        #expect(try await page.text("document.getElementById('status').textContent").contains("what you stopped"))
        #expect(try await page.text("document.getElementById('noteInput').value") == "x")
    }

    @Test func thePullIsChosenNeverAssumed() async throws {
        let page = try await Page()
        try await pivot(page, pattern: "Anchoring")
        try await page.click("inhibitoryFlag")
        #expect(try await page.text("document.getElementById('patternSelect').value") == "")  // not the last one again
        try await page.js("""
            document.getElementById('stoppedInput').value = 'x'; document.getElementById('noteInput').value = 'y';
            document.getElementById('logForm').requestSubmit(); null
            """)
        #expect(try await page.number("state.logs.length") == 1)
        #expect(try await page.text("document.getElementById('status').textContent").contains("pull"))
    }

    @Test func enterMovesOnInsteadOfLogging() async throws {
        let page = try await Page()
        let enter = { (id: String) in
            try await page.js("document.getElementById('\(id)').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}))") as? Bool
        }
        try await page.click("inhibitoryFlag")
        #expect(try await enter("stoppedInput") == false)  // false: the form's own submit is prevented
        #expect(try await page.text("document.activeElement.id") == "patternSelect")
        #expect(try await enter("whyInput") == false)
        #expect(try await page.text("document.activeElement.id") == "noteInput")
    }

    @Test func momentumGrowsWithRecentPivotsAndHasALimit() async throws {
        let page = try await Page()
        try await page.log(100)
        let grade = try await page.text("computeProgressivity('l1').grade")
        var depth = 100.0
        for bonus in [25.0, 50, 75, 100, 100] {
            try await pivot(page)
            depth += 100 + bonus
            #expect(try await page.number("state.depth.progression_depth.l1") == depth)
        }
        #expect(try await page.text("computeProgressivity('l1').grade") == grade)  // the bonus adds depth, not grade
        #expect(try await page.number("state.depth.interest_tag_map['AI Architecture']") == 360)
    }

    @Test func oldPivotsNoLongerCarryMomentum() async throws {
        let ts = ISO8601DateFormatter().string(from: Date(timeIntervalSinceNow: -40 * 86400))
        let page = try await Page(saved: """
            {"logs":[{"layer":"l1","xp":50,"note":"n","ts":"\(ts)","pivot":{"pattern":"Anchoring","stopped":"s","why":"w","bonus":12}}]}
            """)
        #expect(try await page.number("momentum()") == 1.25)
        #expect(try await page.text("document.getElementById('patternList').innerText").contains("Anchoring"))
    }

    @Test func aFullPivotIsAnsweredWithASynthesis() async throws {
        let page = try await Page()
        try await pivot(page, stopped: "<b id=planted>patching</b>")
        let words = "I stopped <b id=planted>patching</b> because it conflicted with shipping something that lasts"
        #expect(try await page.text("document.getElementById('socraticContainer').innerText").contains(words))
        #expect(try await page.js("document.getElementById('planted') === null") as? Bool == true)
        #expect(try await page.text("buildOnionAwareSOP()").contains("Inhibitory Momentum: x1.5, 1 pivot in 30 days"))
        let audit = try await page.text("buildCycleAudit(new Date())")
        #expect(audit.contains("## Socratic Synthesis") && audit.contains(words) && audit.contains("a smaller parser with tests"))
        #expect(audit.contains("| Sunk cost | 1 | 0 |"))
        try await page.until("it is saved") { (try? page.journal.load())?.json?.contains("shipping something that lasts") == true }
        let again = try await Page(saved: try #require(try page.journal.load().json))
        #expect(try await again.text("synthesisOf(state.logs[0])").contains(words))
    }

    @Test func aPatternThatKeepsComingBackIsNamed() async throws {
        let page = try await Page()
        for _ in 0..<2 { try await pivot(page) }
        #expect(try await !page.text("document.getElementById('socraticContainer').innerText").contains("third time"))
        try await pivot(page)
        let card = try await page.text("document.getElementById('socraticContainer').innerText")
        #expect(card.contains("Sunk cost") && card.contains("3 times in 30 days"))
    }

    @Test func theGrowthMapShowsWhatWasAddedAndWhatWasLetGo() async throws {
        let page = try await Page()
        #expect(try await page.number("document.querySelectorAll('#densityMap svg').length") == 3)
        #expect(try await page.number("document.querySelectorAll('#densityMap .bar').length") == 0)
        try await page.log(50)
        try await pivot(page)
        #expect(try await page.text("JSON.stringify(weeksOf('l1').at(-1))") == #"{"added":50,"letGo":125}"#)
        #expect(try await page.number("document.querySelectorAll('#densityMap .bar.added').length") == 1)
        #expect(try await page.number("document.querySelectorAll('#densityMap .bar.let-go').length") == 1)
        #expect(try await page.text("document.getElementById('densityTable').textContent").contains("125"))
    }

    /// The orb is drawn from the journal: each shell as present as its ring, L3 clearer with depth, the
    /// Core brighter as it comes within reach.
    @Test func theOrbFollowsTheJournal() async throws {
        let page = try await Page()
        let look = { (key: String) in try await page.text("JSON.stringify(orbLook().\(key))") }
        #expect(try await look("presence") == "[1,0.35,0.35]")
        #expect(try await look("core") == "0.6")
        #expect(try await look("clarity") == "0.3")
        try await page.log(50)
        #expect(try await look("presence") == "[1,0.675,0.35]")
        try await page.log(100)
        try await page.click("ring-l2")
        #expect(try await look("presence") == "[0.24,1,0.35]")  // L1 is peeled, as its ring is
        try await page.js("state.depth.progression_depth = {l1: 100, l2: 100, l3: 250}; render(); null")
        #expect(try await look("clarity") == "0.65")
        #expect(try await look("core") == "2.4")
        try await page.click("ring-core")
        #expect(try await look("core") == "3")
    }

    /// The rings stay the controls; the orb only paints behind them, and the flat rings come back when it
    /// can't (no WebGL2, or the GPU took its context away).
    @Test func theOrbNeverTakesTheRingsPlace() async throws {
        let page = try await Page()
        let fill = { try await page.text("getComputedStyle(document.getElementById('ring-l2')).fill") }
        #expect(try await page.text("getComputedStyle(document.getElementById('onionOrb')).pointerEvents") == "none")
        #expect(try await page.text("document.getElementById('onionOrb').getAttribute('aria-hidden')") == "true")
        let drawn = try await page.js("document.getElementById('orbWrap').classList.contains('gl')") as? Bool == true
        #expect(drawn == (try await page.js("orb.drawing") as? Bool == true))
        if drawn { #expect(try await fill() == "rgba(0, 0, 0, 0)") }
        try await page.js("document.getElementById('onionOrb').dispatchEvent(new Event('webglcontextlost', {cancelable: true})); null")
        #expect(try await page.js("document.getElementById('orbWrap').classList.contains('gl')") as? Bool == false)
        #expect(try await fill() != "rgba(0, 0, 0, 0)")
        try await page.click("ring-l1")  // the page carries on
        #expect(try await page.text("state.selectedLayer") == "l1")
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
