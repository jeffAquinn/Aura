import AppKit
@testable import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

/// The refused Allow's box says that shipping with a reason runs no check. The picture goes to $AURA_SNAPSHOT_DIR.
@MainActor
struct ShipRefusalBoxTests {
    @Test(arguments: [320.0, 620.0]) func theBoxSaysNoCheckRuns(width: Double) throws {
        #expect(HOLShipRefusal.noCheck.hasPrefix("No check runs"))
        let refusal = HOLShipRefusal(reason: "Not shipped: T-1 hasn't passed. Deny the files, or give a reason to ship them unreviewed.",
                                     target: .live, allowed: [true])
        let box = ShipRefusalBox(refusal: refusal, reason: .constant(""), busy: false, ship: {}, cancel: {})
        let host = NSHostingView(rootView: box.frame(width: width).padding(12).background(Color(white: 0.1)).environment(\.colorScheme, .dark))
        host.frame = CGRect(origin: .zero, size: host.fittingSize)
        host.layoutSubtreeIfNeeded()
        let rep = try #require(host.bitmapImageRepForCachingDisplay(in: host.bounds))
        host.cacheDisplay(in: host.bounds, to: rep)
        try rep.representation(using: .png, properties: [:])?.write(to: SnapshotTests.outDir.appending(path: "ship-refusal-\(Int(width)).png"))
        #expect(host.fittingSize.height > 90)
    }

    @Test func aRefusalThatTakesNoReasonOnlySaysWhy() throws {
        let refusal = HOLShipRefusal(reason: "Not shipped: the Final Integrity Check couldn't run for T-1 (interrupted). Docker isn't running. Nothing changed; try again.",
                                     target: .live, allowed: [true], takesReason: false)
        let box = ShipRefusalBox(refusal: refusal, reason: .constant(""), busy: false, ship: {}, cancel: {})
        let host = NSHostingView(rootView: box.frame(width: 620).padding(12).background(Color(white: 0.1)).environment(\.colorScheme, .dark))
        host.frame = CGRect(origin: .zero, size: host.fittingSize)
        host.layoutSubtreeIfNeeded()
        let rep = try #require(host.bitmapImageRepForCachingDisplay(in: host.bounds))
        host.cacheDisplay(in: host.bounds, to: rep)
        try rep.representation(using: .png, properties: [:])?.write(to: SnapshotTests.outDir.appending(path: "ship-refusal-no-reason.png"))
        #expect(host.fittingSize.height < 90)  // no field, no warning, no Ship button
    }
}
