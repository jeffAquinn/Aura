import AppKit
import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

@MainActor
struct DataSurfaceIntegrationTests {
    @Test func clipboardFallback() throws {
        let board = NSPasteboard.withUniqueName()
        defer { board.releaseGlobally() }
        #expect(SurfaceClipboard.write(nil, text: "Summary", to: board) == "Text copied")
        #expect(board.string(forType: .string) == "Summary")
        let png = try #require(SurfaceSnapshot(SurfaceData(["A"], [["1"]]).project(.init())).png(scale: 2))
        #expect(SurfaceClipboard.write(png, text: "Caption", to: board) == "Image and text copied")
        #expect(board.data(forType: .png) == png)
        #expect(board.string(forType: .string) == "Caption")
        #expect(SurfaceClipboard.write(nil, text: nil, to: board) == "Copy failed")
    }

    @Test func framing() throws {
        let data = try #require(SurfaceData(chart: "Day,A&B,<C>\nMon,-1,2\nTue,4,5", language: "graph"))
        for aspect in SurfaceSnapshot.Aspect.allCases {
            let snapshot = SurfaceSnapshot(data.project(.init()), aspect: aspect, watermark: true, metadata: true)
            #expect(snapshot.svg.contains("A&amp;B"))
            #expect(snapshot.svg.contains("&lt;C&gt;"))
            #expect(snapshot.svg.contains("Aura"))
            #expect(snapshot.svg.contains("2 rows × 3 columns"))
            for mark in snapshot.marks {
                switch mark {
                case let .path(points, _, _):
                    #expect(points.allSatisfy { CGRect(origin: .zero, size: snapshot.size).contains($0) })
                case let .box(rect, _), let .label(_, rect, _, _):
                    #expect(CGRect(origin: .zero, size: snapshot.size).contains(rect))
                }
            }
            let scale = aspect == .wide ? 3 : 2
            let bytes = try #require(snapshot.png(scale: scale))
            let bitmap = try #require(NSBitmapImageRep(data: bytes))
            #expect(bitmap.pixelsWide == Int(aspect.size.width) * scale)
            #expect(bitmap.pixelsHigh == Int(aspect.size.height) * scale)
            if let dir = ProcessInfo.processInfo.environment["AURA_SNAPSHOT_DIR"] {
                try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
                try bytes.write(to: URL(fileURLWithPath: dir).appendingPathComponent("surface-\(aspect).png"))
            }
        }
    }

    @Test func chatWidth() throws {
        _ = NSApplication.shared
        let table = SurfaceInput(header: ["City", "Status", "Trend"], rows: [
            ["Denver", "Active", "[1, 3, 2, 6]"], ["London", "Pending", "[6, 2, 3, 1]"]
        ])
        let chart = try #require(SurfaceData(chart: "Day,Visits,Orders\nMon,5,3\nTue,8,4\nWed,9,7", language: "chart"))
        let wide = SurfaceInput(header: ["Project name", "Next action", "Owner", "Due date", "Status"], rows: [
            ["Customer onboarding", "Review the revised welcome email and update the checklist.", "Taylor", "Jan 12", "Pending"],
            ["Billing", "Check totals", "Lee", "Jan 15", "Active"],
            ["Shipping", "Confirm the delivery date", "Sam", "Jan 16", "Done"]
        ])
        let source = "Month,Widgets\nJan,12\nFeb,19\nMar,15\nApr,27\nMay,23\nJun,31"
        let pie = try #require(SurfaceData(chart: source, language: "pie"))
        let line = try #require(SurfaceData(chart: source, language: "line"))
        for input in [table, wide, SurfaceInput(data: chart), SurfaceInput(data: pie), SurfaceInput(data: line)] {
            let session = SurfaceSession(input)
            let root = SurfaceBody(session: session, detached: false).frame(width: 360, height: input.height)
            let host = NSHostingView(rootView: root)
            host.frame = NSRect(x: 0, y: 0, width: 360, height: input.height)
            host.layoutSubtreeIfNeeded()
            #expect(host.fittingSize == host.frame.size)
            if let dir = ProcessInfo.processInfo.environment["AURA_SNAPSHOT_DIR"] {
                try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
                let bitmap = try #require(host.bitmapImageRepForCachingDisplay(in: host.bounds))
                host.cacheDisplay(in: host.bounds, to: bitmap)
                let name = input.data.graph.map { $0.rawValue + ".png" } ?? (input == wide ? "wide-table.png" : "table.png")
                if input.data.isChart {
                    let snapshot = SurfaceSnapshot(session.projection)
                    let png = try #require(snapshot.png(scale: 1))
                    try png.write(to: URL(fileURLWithPath: dir).appendingPathComponent("Export-" + name))
                }
                try bitmap.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: dir).appendingPathComponent(name))
            }
        }
    }

    @Test func horizontalScrollInWindow() async throws {
        let header = ["First", "Second", "Third", "Fourth", "Last"]
        var rows = (0..<80).map { ["A long wrapped instruction with several lines", "42", "A", "B", "Row \($0)"] }
        let session = SurfaceSession(SurfaceInput(data: SurfaceData(header, rows)))
        let host = NSHostingView(rootView: SurfaceBody(session: session, detached: false))
        host.sizingOptions = []
        let window = NSWindow(contentRect: CGRect(x: 0, y: 0, width: 360, height: 320),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.contentView = host
        defer { window.contentView = nil }
        func marker(in view: NSView) -> TableScrollMarker.Marker? {
            if let marker = view as? TableScrollMarker.Marker { return marker }
            for child in view.subviews {
                if let match = marker(in: child) { return match }
            }
            return nil
        }
        host.layoutSubtreeIfNeeded()
        try await Task.sleep(for: .milliseconds(80))
        let markerView = try #require(marker(in: host))
        let scroll = try #require(markerView.enclosingScrollView)
        let clip = scroll.contentView
        let end = try #require(scroll.documentView).bounds.width - clip.bounds.width
        #expect(end > 100)
        clip.setBoundsOrigin(CGPoint(x: 0, y: 60))
        for x in stride(from: 0.0, to: end, by: 4) { markerView.scroller.move(to: x) }
        markerView.scroller.move(to: end + 100)
        markerView.scroller.move(to: .nan)
        markerView.scroller.move(to: .infinity)
        try await Task.sleep(for: .milliseconds(120))
        #expect(abs(clip.bounds.minX - end) < 1)
        #expect(abs(clip.bounds.minY - 60) < 1)
        // Resize partway down the table, then stream a very tall cell beyond the sizing sample.
        let document = try #require(scroll.documentView)
        clip.setBoundsOrigin(CGPoint(x: end, y: floor(document.bounds.height / 2)))
        try await Task.sleep(for: .milliseconds(100))
        let anchor = clip.bounds.minY
        window.setContentSize(NSSize(width: 590, height: 320))
        host.layoutSubtreeIfNeeded()
        rows[44][2] = String(repeating: "Tall cell\n", count: 600)
        session.update(SurfaceInput(data: SurfaceData(header, rows)))
        try await Task.sleep(for: .milliseconds(160))
        #expect(clip.bounds.width > 500)
        #expect(clip.bounds.minX.isFinite && clip.bounds.minX >= 0)
        #expect(clip.bounds.maxX <= document.bounds.maxX + 1)
        #expect(abs(clip.bounds.minY - anchor) < 1)
        markerView.scroller.move(to: -10, resetVertical: true)
        #expect(clip.bounds.origin == .zero)
    }

    @Test func tableNavigation() {
        let layout = SurfaceTableLayout(preferred: [200, 292, 120, 150], columns: [0, 1, 2, 3], viewport: 344)
        #expect(layout.total == 800)
        let next = layout.step(from: 0, right: true, viewport: 344)
        #expect(next == 238)
        let last = layout.step(from: next, right: true, viewport: 344)
        #expect(last == 456)
        #expect(layout.step(from: last, right: false, viewport: 344) == next)
        #expect(layout.step(from: next, right: false, viewport: 344) == 0)
        let compact = SurfaceTableLayout(preferred: [200, 292, 120, 150], columns: [0, 3], viewport: 640)
        #expect(compact.total == 640)
        #expect(compact.step(from: 0, right: true, viewport: 640) == 0)
    }

    @Test func streamingTableUpdate() throws {
        let blocks = Markdown.blocks("| City | Cost |\n|---|---|\n| Denver | 4 |\n| London | 3 |")
        let block = try #require(blocks.first)
        guard case let .table(header, rows) = block.kind else {
            Issue.record("Expected Markdown table")
            return
        }
        let session = SurfaceSession(SurfaceInput(header: header, rows: rows))
        session.query.search = "Denver"
        session.query.cycle(1)
        session.selected.insert(0)
        session.update(SurfaceInput(header: header, rows: rows + [["Denver", "1"]]))
        #expect(session.projection.export(.tsv) == "City\tCost\nDenver\t1\nDenver\t4")
        #expect(session.selected == [0])
        session.update(SurfaceInput(header: ["New"], rows: [["Data"]]))
        #expect(session.query == SurfaceQuery())
        #expect(session.selected.isEmpty)
    }

    @Test func popOut() throws {
        _ = NSApplication.shared
        let key = "Aura.test.\(UUID())"
        defer { NSWindow.removeFrame(usingName: key) }
        let session = SurfaceSession(SurfaceInput(header: ["City"], rows: [["Denver"], ["London"]]))
        session.detach(boundsKey: key)
        let panel = try #require(session.window)
        defer { session.window?.close() }
        session.detach(boundsKey: key)
        #expect(session.window === panel)
        let host = try #require(panel.contentView as? NSHostingView<SurfaceBody>)
        host.rootView.session.query.search = "den"
        #expect(session.projection.ids == [0])
        session.selected.insert(0)
        #expect(host.rootView.session.selected == [0])
        panel.setContentSize(NSSize(width: 643, height: 450))
        panel.close()
        #expect(session.window == nil)
        #expect(panel.contentView == nil)
        session.detach(boundsKey: key)
        #expect(session.window?.frame.width == 643)
        #expect(session.query.search == "den")
    }
}
