import AppKit
import AuraKit
import SwiftUI

/// Loads a bundled agent picture by name. A PNG wins over a JPEG: Neo and Trinity ship as transparent PNG icons
/// (the user's art, 2026-12-09).
enum AgentPortrait {
    static func image(named name: String) -> NSImage? {
        for ext in ["png", "jpeg"] {
            if let url = Bundle.main.url(forResource: name, withExtension: ext),
               let image = NSImage(contentsOf: url) { return image }
        }
        return nil
    }

    /// The agent's table image, when it has one and it is bundled (N4: only Create and Trinity do).
    static func image(for agent: NeoAgentID) -> NSImage? {
        guard case let .image(name) = DisplayNames.picture(agent) else { return nil }
        return image(named: name)
    }
}

/// An agent's round picture: its image, or its role's symbol from names.json (display-names.md, N4).
struct AgentSymbolAvatar: View {
    let agent: NeoAgentID
    let size: CGFloat

    var body: some View {
        let symbol = if case let .symbol(name) = DisplayNames.picture(agent) { name } else { "person.fill" }
        Circle()
            .fill(Color.secondary.opacity(0.14))
            .frame(width: size, height: size)
            .overlay(Image(systemName: symbol).font(.system(size: size * 0.42)).foregroundStyle(.secondary))
            .accessibilityLabel(DisplayNames.agent(agent))
    }
}
