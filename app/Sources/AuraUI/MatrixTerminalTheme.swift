import AppKit
import AuraKit
import SwiftUI

/// Shared visual primitives for the HOL Terminal only. These are presentation components; they
/// do not participate in session authority, approvals, or computer-use capability decisions.
public enum MatrixTerminalTheme {
    public static let green = Color(red: 0.10, green: 0.86, blue: 0.28)
    public static let brightGreen = Color(red: 0.68, green: 1.0, blue: 0.74)
    public static let whiteGreen = Color(red: 0.82, green: 1.0, blue: 0.86)
    public static let amber = Color(red: 1.0, green: 0.72, blue: 0.28)
    /// All terminal cards are 70% transparent: 30% fill opacity keeps the code rain visible
    /// through the surface while preserving the high-contrast 1999 terminal silhouette.
    public static let panel = Color.black.opacity(0.30)
    public static let border = green.opacity(0.55)
    /// User-facing transparency for the mirrored ChatView bubbles in the HOL window.
    public static let chatBubbleTransparency = 0.70
    public static let chatBubbleOpacity = 1 - chatBubbleTransparency
    /// HOL inputs use the terminal green at 90% transparency (10% fill opacity).
    public static let inputFillOpacity = 0.10
}

/// The shared text-input treatment for the HOL Terminal. Keeping this as a style makes
/// multi-line fields and the command bar use the same visible green surface.
public struct MatrixTerminalTextFieldStyle: TextFieldStyle {
    public init() {}

    public func _body(configuration: TextField<Self._Label>) -> some View {
        configuration
            .padding(.horizontal, 8)
            .padding(.vertical, 6)
            .background(MatrixTerminalTheme.green.opacity(MatrixTerminalTheme.inputFillOpacity), in: RoundedRectangle(cornerRadius: 5))
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(MatrixTerminalTheme.green.opacity(0.45), lineWidth: 1))
            .foregroundStyle(MatrixTerminalTheme.whiteGreen)
    }
}

/// The shared green, 90%-transparent button treatment for HOL input actions.
public struct MatrixTerminalButtonStyle: ButtonStyle {
    public init() {}

    public func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .padding(.horizontal, 9)
            .padding(.vertical, 5)
            .foregroundStyle(MatrixTerminalTheme.whiteGreen)
            .background(
                MatrixTerminalTheme.green.opacity(configuration.isPressed ? 0.18 : MatrixTerminalTheme.inputFillOpacity),
                in: RoundedRectangle(cornerRadius: 5)
            )
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(MatrixTerminalTheme.green.opacity(0.52), lineWidth: 1))
            .opacity(configuration.isPressed ? 0.82 : 1)
    }
}

/// A low-contrast, deterministic code rain texture inspired by the 1999 Matrix terminal.
/// Timeline-driven drawing keeps it local to the HOL window and avoids any image or network load.
public struct MatrixCodeBackground: View {
    private static let glyphs = Array("∆ΩΨ◇⟁⌁⊙☍◈◌◬◭◒◓◩◫◰◱◲◳⟟⟐⟡⟢⟣⟤∴∵≋≡⊕⊗☿☾")
    private let symbolScale: CGFloat

    public init(symbolScale: CGFloat = 1.0) {
        self.symbolScale = min(max(symbolScale, 0.4), 1.5)
    }

    public var body: some View {
        TimelineView(.animation(minimumInterval: 0.12)) { timeline in
            Canvas(opaque: true, colorMode: .linear, rendersAsynchronously: true) { context, size in
                context.fill(Path(CGRect(origin: .zero, size: size)), with: .color(.black))
                let columnWidth: CGFloat = 15 * symbolScale
                let rowHeight: CGFloat = 15 * symbolScale
                let columns = max(Int(size.width / columnWidth) + 1, 1)
                let rows = Int(size.height / rowHeight) + 10
                let cycle = Double(max(size.height + 180, 180))
                let now = timeline.date.timeIntervalSinceReferenceDate
                // Each glyph is resolved once a frame and drawn many times. Building a Text per cell
                // (thousands a frame in a large window) held the main thread at 100% CPU: the Choices
                // pane stopped redrawing on scroll and the window stopped answering accessibility
                // (live run, 2026-12-07).
                let font = Font.system(size: 12 * symbolScale, design: .monospaced)
                let heads = Self.glyphs.map { context.resolve(Text(String($0)).font(font).foregroundStyle(MatrixTerminalTheme.whiteGreen)) }
                let tails = Self.glyphs.map { context.resolve(Text(String($0)).font(font).foregroundStyle(MatrixTerminalTheme.green)) }

                for column in 0..<columns {
                    let speed = 18.0 + Double((column * 13) % 23)
                    let head = CGFloat((now * speed + Double(column * 47)).truncatingRemainder(dividingBy: cycle)) - 90
                    let length = 5 + (column * 7) % 11
                    for row in 0..<rows {
                        let y = head - CGFloat(row) * rowHeight
                        guard y >= -rowHeight, y <= size.height + rowHeight else { continue }
                        let fade = max(0.08, 0.42 - Double(row) * 0.026)
                        let glyph = (column * 17 + row * 11) % Self.glyphs.count
                        context.opacity = row < length ? fade : fade * 0.35
                        context.draw(row == 0 ? heads[glyph] : tails[glyph],
                                     at: CGPoint(x: CGFloat(column) * columnWidth + 7, y: y))
                    }
                }
            }
            .overlay(Color.black.opacity(0.42))
        }
        .background(Color.black)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// A subtle CRT scanline texture. It is decorative only and never covers terminal content.
public struct MatrixScanlines: View {
    public init() {}

    public var body: some View {
        Canvas { context, size in
            for y in stride(from: CGFloat.zero, to: size.height, by: 4) {
                context.fill(Path(CGRect(x: 0, y: y, width: size.width, height: 1)),
                             with: .color(.black.opacity(0.16)))
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// A square-cornered terminal panel used by HOL output and agent cards.
public struct MatrixTerminalCard<Content: View>: View {
    private let content: Content

    public init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }

    public var body: some View {
        content
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(MatrixTerminalTheme.panel)
            .overlay(Rectangle().stroke(MatrixTerminalTheme.border, lineWidth: 1))
    }
}

/// One attributed Neo role card in the terminal's agent graph.
public struct MatrixAgentCard: View {
    public let agent: NeoAgentStatus
    public let avatar: NSImage?
    public let statusColor: Color
    public let displayName: String?
    public let displayPersonality: String?
    public let displayDetail: String?

    public init(agent: NeoAgentStatus, avatar: NSImage?, statusColor: Color,
                displayName: String? = nil, displayPersonality: String? = nil, displayDetail: String? = nil) {
        self.agent = agent
        self.avatar = avatar
        self.statusColor = statusColor
        self.displayName = displayName
        self.displayPersonality = displayPersonality
        self.displayDetail = displayDetail
    }

    public var body: some View {
        MatrixTerminalCard {
            HStack(alignment: .top, spacing: 9) {
                if let avatar {
                    Image(nsImage: avatar)
                        .resizable()
                        .scaledToFill()
                        .frame(width: 34, height: 34)
                        .clipShape(Rectangle())
                        .overlay(Rectangle().stroke(MatrixTerminalTheme.green.opacity(0.8), lineWidth: 1))
                } else {
                    Rectangle()
                        .fill(MatrixTerminalTheme.green.opacity(0.14))
                        .frame(width: 34, height: 34)
                        .overlay(Image(systemName: "person.fill").font(.caption).foregroundStyle(MatrixTerminalTheme.green))
                }
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(displayName ?? agent.name).font(.caption.weight(.bold)).foregroundStyle(MatrixTerminalTheme.brightGreen)
                        Text(displayPersonality ?? agent.personality).font(.caption2).foregroundStyle(MatrixTerminalTheme.green.opacity(0.72))
                        Spacer(minLength: 4)
                        Text(agent.status.rawValue.uppercased())
                            .font(.caption2.weight(.bold))
                            .foregroundStyle(statusColor)
                    }
                    Text(displayDetail ?? agent.detail)
                        .font(.caption2.monospaced())
                        .foregroundStyle(MatrixTerminalTheme.whiteGreen.opacity(0.78))
                        .lineLimit(2)
                }
            }
        }
    }
}
