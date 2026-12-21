import AppKit
import SwiftUI
import Testing
@testable import AuraKit
@testable import AuraUI

/// The HOL Terminal's Belief picker (the user, 2026-12-21): with "Full Approval" a segmented control needed
/// 410 points, wider than the left pane, so the levels ran out of view. Every level must fit the pane's
/// narrowest width, with room for the card around it.
@MainActor struct BeliefPickerTests {
    @Test func everyLevelFitsTheNarrowestPane() {
        let picker = BeliefLevelPicker(selection: .constant("the_one"))
        let size = NSHostingView(rootView: picker).fittingSize
        #expect(size.width <= HOLTerminalLayout.controlsMinWidth - 40, "the picker needs \(size.width) points")
        #expect(NeoBelief.levels.map(\.label).contains("Full Approval"))
    }
}
