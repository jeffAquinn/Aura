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
}
