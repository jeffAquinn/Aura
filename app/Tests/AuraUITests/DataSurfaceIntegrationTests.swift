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
        for input in [table, SurfaceInput(data: chart)] {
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
                let name = input.data.isChart ? "chart.png" : "table.png"
                try bitmap.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: dir).appendingPathComponent(name))
            }
        }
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
