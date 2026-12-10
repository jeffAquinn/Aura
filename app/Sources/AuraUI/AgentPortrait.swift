import AppKit

/// Loads a bundled Neo Protocol portrait by name. A PNG wins over a JPEG: Neo and Trinity ship
/// as transparent PNG icons (the user's art, 2026-12-09); the other roles are still JPEG photos.
enum AgentPortrait {
    static func image(named name: String) -> NSImage? {
        for ext in ["png", "jpeg"] {
            if let url = Bundle.main.url(forResource: name, withExtension: ext),
               let image = NSImage(contentsOf: url) { return image }
        }
        return nil
    }
}
