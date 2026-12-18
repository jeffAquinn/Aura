import AppKit
@testable import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

/// S6 release gate, 2026-12-11: with a kept journal the built app's HOL Terminal drew only its
/// background. This hosts the whole terminal view in a window, as the app does, with and without one.
@MainActor
struct HOLTerminalNoticeHostTests {
    private final class Wire: AuraTransport, @unchecked Sendable {
        func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
        func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
        func newConversation() async throws {}
        func warmup() async throws {}
        func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
    }

    private func host(_ store: HOLStore, name: String) throws -> (texts: Int, size: CGSize) {
        let view = NSHostingView(rootView: HOLTerminalView(store: store, openWorkshop: {}))
        let window = NSWindow(contentRect: CGRect(x: 0, y: 0, width: 1280, height: 705),
                              styleMask: [.titled, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
        window.contentView = view
        view.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.5))
        view.layoutSubtreeIfNeeded()
        // Always two pixels to a point: the view's own bitmap follows the screen, and a count of lit pixels
        // that fits a Retina screen fails on an ordinary one (2026-12-17: 9,318 against 1,965).
        let rep = try #require(NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: Int(view.bounds.width) * 2, pixelsHigh: Int(view.bounds.height) * 2,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
        rep.size = view.bounds.size
        view.cacheDisplay(in: view.bounds, to: rep)
        try rep.representation(using: .png, properties: [:])?.write(to: SnapshotTests.outDir.appending(path: "\(name).png"))
        // Lit pixels: text and borders are bright, the background's rain is dim.
        var lit = 0
        for y in stride(from: 0, to: rep.pixelsHigh, by: 2) {
            for x in stride(from: 0, to: rep.pixelsWide, by: 2) {
                if let c = rep.colorAt(x: x, y: y), c.greenComponent > 0.7 { lit += 1 }
            }
        }
        return (lit, view.fittingSize)
    }

    @Test func theTerminalDrawsItsContentWithAndWithoutAKeptJournal() throws {
        let clean = HOLStore(transport: { Wire() })
        let before = try host(clean, name: "hol-terminal-clean")
        let kept = HOLStore(transport: { Wire() })
        kept.absorbSandbox(HOLSandboxState(installed: true, tool: false, keychainLink: true,
                                           journals: [.init(session: "h-5e600001", state: "uncertain",
                                                            reason: "the listing couldn't be read, so the sandbox can't be told from another",
                                                            name: "aura-h-5e600001",
                                                            report: "kept: the listing couldn't be read, so the sandbox can't be told from another",
                                                            job: "recovery-1", jobState: "done")]))
        let after = try host(kept, name: "hol-terminal-kept")
        print("HOST clean:", before, "kept:", after)
        // The notice adds text; it never takes the rest of the terminal away.
        #expect(before.texts > 2_000 && after.texts > before.texts)
    }
}
