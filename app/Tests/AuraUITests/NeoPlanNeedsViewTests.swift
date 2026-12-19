import AppKit
@testable import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

/// N3: the package list as the plan card draws it. The pictures go to $AURA_SNAPSHOT_DIR.
@MainActor
struct NeoPlanNeedsViewTests {
    private func needs(_ count: Int) throws -> NeoPlanNeeds {
        let rows = (1...count).map { n in
            """
            {"name": "package-\(n)", "version": "1.\(n)", "direct": \(n == 1), "file": "f", "sha256": "abcdef0123456789", "licence": "MIT",
             "risk": "\(n == 1 ? "yellow" : "green")", "findings": \(n == 1 ? #"""
             [{"check": "modules", "severity": "yellow", "message": "holds compiled code, which can't be read here", "detail": "**a**/Neo.so",
               "why": "Nobody can read what compiled code does.", "fix": ""}]
             """# : "[]")}
            """
        }
        return try JSONDecoder().decode(NeoPlanNeeds.self, from: Data(
            "{\"state\": \"ready\", \"ack\": \"x\", \"present\": [], \"packages\": [\(rows.joined(separator: ","))]}".utf8))
    }

    private func draw(_ name: String, _ view: some View) throws -> CGSize {
        let host = NSHostingView(rootView: view.frame(width: 620).padding(12).background(Color(white: 0.15)).environment(\.colorScheme, .dark))
        host.frame = CGRect(origin: .zero, size: host.fittingSize)
        host.layoutSubtreeIfNeeded()
        let rep = try #require(host.bitmapImageRepForCachingDisplay(in: host.bounds))
        host.cacheDisplay(in: host.bounds, to: rep)
        try rep.representation(using: .png, properties: [:])?.write(to: SnapshotTests.outDir.appending(path: "\(name).png"))
        return host.fittingSize
    }

    @Test func everyPackageHasARowAndAWarningIsDrawn() throws {
        let one = try draw("neo-plan-needs-1", NeoPlanNeedsList(needs: try needs(1)))
        let forty = try draw("neo-plan-needs-40", NeoPlanNeedsList(needs: try needs(40)))
        #expect(forty.height > one.height + 39 * 25)  // no package is folded away
        let calm = try draw("neo-plan-needs-summary", NeoPlanNeedsSummary(needs: try needs(3)))
        #expect(calm.height > 40)
    }

    /// Seen in the app on 2026-12-18: the chat and the cards shared the window in halves, so the list of packages
    /// and warnings had two lines. The plan waits for an answer, so its card takes its room before the chat does.
    @Test(arguments: [(1042.0, 1148.0, 250.0, true), (1042.0, 1148.0, 250.0, false), (600.0, 800.0, 250.0, true),
                      (420.0, 620.0, 200.0, true), (420.0, 620.0, 200.0, false), (360.0, 440.0, 100.0, true)])
    func theListHasRoomInTheChatWindow(width: Double, height: Double, room: Double, forward: Bool) throws {
        try expectRoom(try chatWindow(width, height, forward: forward), height, room)
    }

    /// The same with all the card can hold beside its list: the intent, and Trinity's reply on the Forward card.
    @Test(arguments: [(1042.0, 1148.0), (1042.0, 1100.0), (1042.0, 920.0), (600.0, 1100.0), (420.0, 1200.0), (420.0, 900.0)])
    func theFullestCardStillHasRoom(width: Double, height: Double) throws {
        try expectRoom(try chatWindow(width, height, forward: true, full: true), height, 150)
    }

    private func expectRoom(_ frames: [CGRect], _ height: Double, _ room: Double) throws {
        try #require(frames.count >= 3, "\(frames)")  // the chat, (the intent,) the plan's list, the message box
        #expect(frames[frames.count - 2].height >= room, "\(frames)")
        #expect(frames[frames.count - 1].maxY <= height, "\(frames)")  // the buttons are above it, so they are in the window too
        if height >= 600 { #expect(frames[0].height >= 40, "\(frames)") }  // and the chat can still be read
    }

    /// The Forward card steps aside for a plan; the note being written on it must be there when it comes back.
    @Test func aNoteOutlivesTheForwardCard() throws {
        var note = "half a note"
        let card = ReviewerFeedbackCard(store: ChatStore(items: []), annotation: Binding(get: { note }, set: { note = $0 }))
        card.annotation += ", more"
        #expect(note == "half a note, more")
    }

    /// Only a plan with packages that still waits goes before the chat.
    @Test func theChatKeepsItsShareOtherwise() throws {
        let waiting = try #require(try chatWindow(1042, 1148).first).height
        #expect(try #require(try chatWindow(1042, 1148, packages: 0).first).height > waiting + 50)
        #expect(try #require(try chatWindow(1042, 1148, answered: true).first).height > waiting + 50)
    }

    /// The chat window with a plan card, drawn: where its scroll views are, from the top down.
    private func chatWindow(_ width: Double, _ height: Double, forward: Bool = false, packages: Int = 3,
                            answered: Bool = false, full: Bool = false) throws -> [CGRect] {
        let ticket = NeoPlanTicket(number: 0, title: "Write the acceptance test", check: "test -f t.py", handoff: "Goal: x")
        var plan = NeoPlanState(state: "proposed", digest: String(repeating: "a", count: 64), tickets: [ticket, ticket],
                                goalCheck: "cat x", expectedFailure: "No such file or directory", limits: .init(turns: 3, minutes: 20))
        if packages > 0 { plan.needs = try needs(packages) }
        if full {
            plan.intent = CreateIntent(session: "h-1", revision: 1, ack: String(repeating: "b", count: 64),
                                       summary: (1...9).map { "Requirement \($0) of the goal" }.joined(separator: "\n"),
                                       status: "resolved", question: "purpose", changed: [], enforced: true)
        }
        var neo = NeoOrchestrationState(dispatchPolicy: "sequential", humanApprovalRequired: true, mandate: "safe",
                                        budget: nil, threads: nil, agents: [], tasks: [], events: [])
        neo.plan = plan
        let asked = full ? ChatStore.Item(role: .user, text: "Plan it.") : nil
        let reply = ChatStore.Item(role: .aura, text: (1...9).map { "Line \($0) of her plan" }.joined(separator: "\n"))
        let store = ChatStore(items: (1...12).map { ChatStore.Item(role: .aura, text: "Line \($0)\n\nMore of it.") }
                              + (asked.map { [$0, reply] } ?? []))
        if let asked { store.trinityTurns.insert(asked.id) }
        store.mirrorHOLNeo(neo)
        store.setHOLSessionActive(true)
        if forward { store.onForwardHOLFeedback = { _, _ in true } }  // its card is open whenever Trinity has answered
        if answered {
            store.onDecideHOLPlan = { _ in try? await Task.sleep(for: .seconds(30)); return nil }
            store.decideHOLPlan(approve: false, shown: plan)
            #expect(store.decidingHOLPlan)
        }
        let host = NSHostingView(rootView: ChatView(store: store, avatar: nil, onRestart: {}).frame(width: width, height: height))
        host.frame = CGRect(x: 0, y: 0, width: width, height: height)
        let window = NSWindow(contentRect: host.frame, styleMask: [.titled], backing: .buffered, defer: false)
        window.contentView = host
        host.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.4))
        func scrollers(_ v: NSView) -> [NSScrollView] { ((v as? NSScrollView).map { [$0] } ?? []) + v.subviews.flatMap(scrollers) }
        let frames = scrollers(host).map { $0.convert($0.bounds, to: host) }.sorted { $0.minY < $1.minY }
        let rep = try #require(host.bitmapImageRepForCachingDisplay(in: host.bounds))
        host.cacheDisplay(in: host.bounds, to: rep)
        try rep.representation(using: .png, properties: [:])?.write(to: SnapshotTests.outDir.appending(path: "neo-plan-card-\(Int(width))x\(Int(height))\(forward ? "-forward" : "")\(packages == 0 ? "-none" : "")\(answered ? "-answered" : "")\(full ? "-full" : "").png"))
        return frames
    }
}
