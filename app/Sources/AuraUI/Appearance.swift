import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// Shared window appearance.  The value is stored locally in UserDefaults and is read by every
/// native Aura surface; it is never part of the Vault or an agent prompt.
public enum Theme: String, CaseIterable, Sendable {
    case glass, starfield, custom
    public static let key = "auraTheme"
    public static let backgroundTransparencyKey = "auraBackgroundTransparency"
    public static let defaultBackgroundTransparency = 0.1

    /// Converts the user-facing transparency percentage into the opacity used by image-backed
    /// surfaces. Values are clamped so persisted settings cannot make the view invalid.
    public static func backgroundOpacity(forTransparency transparency: Double) -> Double {
        1 - min(max(transparency, 0), 1)
    }

    var label: String {
        switch self {
        case .glass: "Clean Glass"
        case .starfield: "Aura Starfield"
        case .custom: "My Background"
        }
    }
}

public enum UserProfile {
    public static let nameKey = "auraUserDisplayName"
    public static let avatarPathKey = "auraUserAvatarPath"
    public static let backgroundPathKey = "auraUserBackgroundPath"
    private static let limit = 20 * 1_024 * 1_024

    static func image(_ path: String) -> Image? {
        guard !path.isEmpty, let image = NSImage(contentsOfFile: path), image.size.width > 0, image.size.height > 0 else { return nil }
        return Image(nsImage: image)
    }

    static func importImage(_ url: URL, named name: String) throws -> String {
        let bytes = try Data(contentsOf: url, options: [.mappedIfSafe])
        guard bytes.count <= limit else { throw ProfileImageError.tooLarge }
        guard let image = NSImage(data: bytes), image.size.width > 0, image.size.height > 0 else { throw ProfileImageError.invalid }
        let root = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                               appropriateFor: nil, create: true)
            .appending(path: "Aura/Profile", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let ext = ["png", "jpg", "jpeg", "heic", "tiff", "gif"].contains(url.pathExtension.lowercased())
            ? url.pathExtension.lowercased() : "png"
        let destination = root.appending(path: "\(name).\(ext)")
        try bytes.write(to: destination, options: .atomic)
        return destination.path
    }

    enum ProfileImageError: LocalizedError { case tooLarge, invalid
        var errorDescription: String? { self == .tooLarge ? "Choose an image smaller than 20 MB." : "That file is not a supported image." }
    }
}

/// Shared backdrop for the chat panel and all auxiliary Aura windows. A light scrim keeps text
/// readable without hiding the user's chosen image beneath transparent chat bubbles.
public struct AuraThemeBackdrop: View {
    @AppStorage(Theme.key) private var selected = Theme.glass.rawValue
    @AppStorage(Theme.backgroundTransparencyKey) private var backgroundTransparency = Theme.defaultBackgroundTransparency
    @AppStorage(UserProfile.backgroundPathKey) private var backgroundPath = ""
    let starfield: Image?

    public init(starfield: Image? = nil) { self.starfield = starfield }

    public var body: some View {
        let opacity = Theme.backgroundOpacity(forTransparency: backgroundTransparency)
        switch Theme(rawValue: selected) ?? .glass {
        case .glass: Color.clear
        case .starfield:
            if let image = starfield ?? UserProfile.image(Bundle.main.path(forResource: "Starfield", ofType: "png") ?? "") {
                WindowFillingImage(image: image, blur: 18, opacity: 0.38 * opacity)
            } else { Color.clear }
        case .custom:
            if let image = UserProfile.image(backgroundPath) {
                WindowFillingImage(image: image, opacity: opacity,
                                   overlay: Color.black.opacity(0.16 * opacity))
            } else { Color.clear }
        }
    }
}

/// Explicit variant used by visual regression tests, where the chosen theme is injected rather
/// than read from UserDefaults.
struct ThemeBackdrop: View {
    let theme: Theme
    let image: Image?
    var body: some View {
        switch theme {
        case .glass: Color.clear
        case .starfield:
            if let image { WindowFillingImage(image: image, blur: 18, opacity: 0.38) } else { Color.clear }
        case .custom: Color.clear
        }
    }
}

/// Sizes the selected image from the actual window/container proposal, preserving aspect ratio
/// while keeping the original pixels available for high-DPI rendering.
private struct WindowFillingImage: View {
    let image: Image
    var blur: CGFloat = 0
    var opacity = 1.0
    var overlay: Color?

    var body: some View {
        GeometryReader { proxy in
            image
                .resizable()
                .interpolation(.high)
                .scaledToFill()
                .frame(width: max(proxy.size.width, 1), height: max(proxy.size.height, 1))
                .clipped()
                .blur(radius: blur)
                .opacity(opacity)
                .overlay(overlay)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .clipped()
    }
}

/// Applies the selected visual language to any full-window Aura feature.
public struct AuraThemedPage<Content: View>: View {
    let content: Content
    public init(@ViewBuilder content: () -> Content) { self.content = content() }
    public var body: some View {
        // The panel provides the glass boundary; adding a second material here would mute a
        // custom image again. Individual controls keep their own subtle surfaces for contrast.
        content.background { AuraThemeBackdrop() }
    }
}

public struct UserAvatarView: View {
    @AppStorage(UserProfile.avatarPathKey) private var avatarPath = ""
    @AppStorage(ChatAppearance.userAvatarBorderKey) private var borderHex = ""
    @AppStorage(ChatAppearance.userAvatarBorderTransparencyKey) private var borderTransparency = ChatAppearance.defaultUserAvatarBorderTransparency
    let size: CGFloat
    public init(size: CGFloat = 22) { self.size = size }
    public var body: some View {
        Group {
            if let image = UserProfile.image(avatarPath) {
                // The supplied eclipse icon has a black surround. Screen blending removes that
                // surround against every theme while preserving the eclipse's dark surface detail.
                image.resizable().scaledToFill().blendMode(.screen)
            }
            else { Image(systemName: "person.crop.circle.fill").resizable().scaledToFit().padding(size * 0.12).foregroundStyle(.secondary) }
        }
        .frame(width: size, height: size).clipShape(Circle())
        .overlay(Circle().strokeBorder(ChatAppearance.borderColor(hex: borderHex, fallback: .white,
                                                                  transparency: borderTransparency), lineWidth: 0.75))
        .accessibilityLabel("Your avatar")
    }
}

// MARK: - chat appearance (Settings → Appearance): font, size and bubble colors

/// The chat's typeface. The system designs follow macOS; the named families ship with every Mac.
public enum ChatFontStyle: String, CaseIterable, Sendable {
    case system, rounded, serif, monospaced, avenir, georgia, helvetica

    public var label: String {
        switch self {
        case .system: "System"
        case .rounded: "Rounded"
        case .serif: "Serif (New York)"
        case .monospaced: "Monospaced"
        case .avenir: "Avenir Next"
        case .georgia: "Georgia"
        case .helvetica: "Helvetica Neue"
        }
    }

    func font(size: CGFloat, weight: Font.Weight) -> Font {
        switch self {
        case .system: .system(size: size, weight: weight)
        case .rounded: .system(size: size, weight: weight, design: .rounded)
        case .serif: .system(size: size, weight: weight, design: .serif)
        case .monospaced: .system(size: size, weight: weight, design: .monospaced)
        case .avenir: .custom("Avenir Next", size: size).weight(weight)
        case .georgia: .custom("Georgia", size: size).weight(weight)
        case .helvetica: .custom("Helvetica Neue", size: size).weight(weight)
        }
    }

    /// The same typeface as AppKit draws it (for measuring text, e.g. the chat box's line height).
    func nsFont(size: CGFloat) -> NSFont {
        let system = NSFont.systemFont(ofSize: size)
        func designed(_ design: NSFontDescriptor.SystemDesign) -> NSFont {
            system.fontDescriptor.withDesign(design).flatMap { NSFont(descriptor: $0, size: size) } ?? system
        }
        return switch self {
        case .system: system
        case .rounded: designed(.rounded)
        case .serif: designed(.serif)
        case .monospaced: .monospacedSystemFont(ofSize: size, weight: .regular)
        case .avenir: NSFont(name: "Avenir Next", size: size) ?? system
        case .georgia: NSFont(name: "Georgia", size: size) ?? system
        case .helvetica: NSFont(name: "Helvetica Neue", size: size) ?? system
        }
    }
}

/// The chat's text: a base size and a typeface; headings, code and status lines scale from it.
public struct ChatTextStyle: Equatable, Sendable {
    public var size: CGFloat
    public var style: ChatFontStyle

    public static let standard = ChatTextStyle(size: ChatAppearance.defaultSize, style: ChatAppearance.defaultFontStyle)

    public init(size: CGFloat, style: ChatFontStyle) {
        self.size = size
        self.style = style
    }

    public func font(_ scale: CGFloat = 1, weight: Font.Weight = .regular) -> Font {
        style.font(size: (size * scale).rounded(), weight: weight)
    }

    /// The height of one line of body text, in the typeface the chat draws.
    public var lineHeight: CGFloat {
        NSLayoutManager().defaultLineHeight(for: style.nsFont(size: size.rounded()))
    }

    /// Code stays monospaced whatever the chat's typeface.
    public func code(_ scale: CGFloat = 0.92) -> Font {
        .system(size: (size * scale).rounded(), design: .monospaced)
    }
}

public extension EnvironmentValues {
    @Entry var chatText = ChatTextStyle.standard
    @Entry var bubbles = BubbleColors.standard
}

/// The two bubble colors, and a readable text color on each.
public struct BubbleColors: Equatable, Sendable {
    public var user: Color
    public var aura: Color
    public var userTextOverride: Color?
    public var auraTextOverride: Color?
    public var bubbleTransparency: Double
    public var textTransparency: Double
    public var userBorder: Color
    public var auraBorder: Color
    public var userAvatarBorder: Color
    public var auraAvatarBorder: Color

    public static let standard = BubbleColors(user: .accentColor, aura: ChatAppearance.color(hex: ChatAppearance.defaultAura)!)

    public init(user: Color, aura: Color, userTextOverride: Color? = nil, auraTextOverride: Color? = nil,
                bubbleTransparency: Double = 0, textTransparency: Double = 0,
                userBorder: Color = .clear, auraBorder: Color = .clear,
                userAvatarBorder: Color = .white.opacity(0.45), auraAvatarBorder: Color = .white.opacity(0.5)) {
        self.user = user
        self.aura = aura
        self.userTextOverride = userTextOverride
        self.auraTextOverride = auraTextOverride
        self.bubbleTransparency = bubbleTransparency
        self.textTransparency = textTransparency
        self.userBorder = userBorder
        self.auraBorder = auraBorder
        self.userAvatarBorder = userAvatarBorder
        self.auraAvatarBorder = auraAvatarBorder
    }

    public var userText: Color { (userTextOverride ?? ChatAppearance.textColor(on: user)).opacity(1 - textTransparency) }
    public var auraText: Color { (auraTextOverride ?? ChatAppearance.textColor(on: aura)).opacity(1 - textTransparency) }
    public var userBackground: Color { user.opacity(1 - bubbleTransparency) }
    public var auraBackground: Color { aura.opacity(1 - bubbleTransparency) }

    /// Starfield is a dark image surface. Add a restrained light outline only when the user has
    /// not selected a border, so transparent bubbles remain legible without changing explicit
    /// appearance choices in Clean Glass or My Background.
    public func applying(theme: Theme, hasCustomUserBorder: Bool, hasCustomAuraBorder: Bool) -> BubbleColors {
        guard theme == .starfield else { return self }
        var styled = self
        if !hasCustomUserBorder { styled.userBorder = .white.opacity(0.24) }
        if !hasCustomAuraBorder { styled.auraBorder = .white.opacity(0.24) }
        return styled
    }
}

/// Stored preferences (UserDefaults via @AppStorage) and the color arithmetic behind them.
public enum ChatAppearance {
    public static let sizeKey = "chatFontSize"
    public static let styleKey = "chatFontStyle"
    public static let userBubbleKey = "chatUserBubble"  // "" = the system accent color (blue)
    public static let auraBubbleKey = "chatAuraBubble"
    public static let holBubbleKey = "chatHOLBubble"
    /// Empty means Neo agent bubbles follow Aura's normal ChatView bubble color.
    public static let neoBubbleKey = "chatNeoAgentBubble"
    public static let neoBubbleTransparencyKey = "chatNeoAgentBubbleTransparency"
    public static let userTextKey = "chatUserText"
    public static let auraTextKey = "chatAuraText"
    public static let holTextKey = "chatHOLText"
    public static let bubbleTransparencyKey = "chatBubbleTransparency"
    public static let textTransparencyKey = "chatTextTransparency"
    public static let holBubbleTransparencyKey = "chatHOLBubbleTransparency"
    public static let holTextTransparencyKey = "chatHOLTextTransparency"
    public static let textPaddingKey = "chatTextPadding"
    public static let avatarSizeKey = "chatAvatarSize"
    public static let userBubbleBorderKey = "chatUserBubbleBorder"
    public static let auraBubbleBorderKey = "chatAuraBubbleBorder"
    public static let holBubbleBorderKey = "chatHOLBubbleBorder"
    public static let userAvatarBorderKey = "chatUserAvatarBorder"
    public static let auraAvatarBorderKey = "chatAuraAvatarBorder"
    public static let userBubbleBorderTransparencyKey = "chatUserBubbleBorderTransparency"
    public static let auraBubbleBorderTransparencyKey = "chatAuraBubbleBorderTransparency"
    public static let holBubbleBorderTransparencyKey = "chatHOLBubbleBorderTransparency"
    public static let userAvatarBorderTransparencyKey = "chatUserAvatarBorderTransparency"
    public static let auraAvatarBorderTransparencyKey = "chatAuraAvatarBorderTransparency"

    public static let defaultSize = 20.0
    public static let defaultFontStyle = ChatFontStyle.system
    public static let sizes = 11.0...22.0
    public static let defaultTextPadding = 23.0
    public static let textPaddings = 8.0...28.0
    public static let defaultAura = "#7C4DFF"  // violet; white text on it passes WCAG AA
    public static let defaultUserBubble = "#4F46E5"
    public static let defaultUserText = "#000000"
    public static let defaultAuraText = "#000000"
    public static let defaultNeoBubble = "#0B5D2A"
    /// Neo agent cards are intentionally lighter than ordinary chat cards so the agent icons and
    /// status text remain visually prominent over the ChatView background.
    public static let defaultNeoBubbleTransparency = 0.8
    public static let defaultBubbleTransparency = 0.75
    public static let defaultTextTransparency = 0.0
    public static let defaultAvatarSize = "large"
    public static let defaultUserBubbleBorder = "#000000"
    public static let defaultAuraBubbleBorder = "#000000"
    public static let defaultUserBubbleBorderTransparency = 0.3
    public static let defaultAuraBubbleBorderTransparency = 0.25
    public static let defaultUserAvatarBorderTransparency = 0.85
    public static let defaultAuraAvatarBorderTransparency = 0.85

    /// Quick choices, so a color can be picked without leaving the settings popover.
    public static let swatches: [(name: String, hex: String)] = [
        ("Blue", ""), ("White", "#FFFFFF"), ("Black", "#000000"), ("Violet", defaultAura), ("Indigo", "#4F46E5"), ("Teal", "#0E7C7E"),
        ("Green", "#1F7A3D"), ("Orange", "#B35400"), ("Pink", "#D6336C"), ("Graphite", "#5B6270"),
    ]

    /// Compact choices for Neo agent bubbles. The empty value intentionally preserves the
    /// existing ChatView appearance until the user chooses a separate agent palette.
    public static let neoBubbleSwatches: [(name: String, hex: String)] = [
        ("Match Aura", ""), ("Matrix Green", "#0B5D2A"), ("Emerald", "#087F5B"),
        ("Cyan", "#0E7490"), ("Amber", "#8A5A00"), ("Violet", defaultAura),
    ]

    public static func textStyle(size: Double, style: String) -> ChatTextStyle {
        ChatTextStyle(size: CGFloat(min(max(size, sizes.lowerBound), sizes.upperBound)),
                      style: ChatFontStyle(rawValue: style) ?? .system)
    }

    /// Shared message insets. The setting remains a fine-grained adjustment, while a small
    /// built-in comfort gutter keeps text away from a bubble's border at every setting.
    public static func textPadding(_ value: Double) -> CGFloat {
        CGFloat(min(max(value, textPaddings.lowerBound), textPaddings.upperBound)) + 4
    }

    public static func verticalTextPadding(_ value: Double) -> CGFloat {
        max(10, textPadding(value) - 1)
    }

    public static func bubbles(user: String, aura: String, userText: String = "", auraText: String = "",
                               bubbleTransparency: Double = 0, textTransparency: Double = 0,
                               userBorder: String = "", auraBorder: String = "",
                               userAvatarBorder: String = "", auraAvatarBorder: String = "",
                               userBubbleBorderTransparency: Double = 1, auraBubbleBorderTransparency: Double = 1,
                               userAvatarBorderTransparency: Double = 0.55, auraAvatarBorderTransparency: Double = 0.5) -> BubbleColors {
        let resolvedUser = color(hex: user) ?? .accentColor
        let resolvedAura = color(hex: aura) ?? color(hex: defaultAura)!
        return BubbleColors(user: resolvedUser,
                     aura: resolvedAura,
                     userTextOverride: color(hex: userText), auraTextOverride: color(hex: auraText),
                     bubbleTransparency: min(max(bubbleTransparency, 0), 1), textTransparency: min(max(textTransparency, 0), 1),
                     userBorder: borderColor(hex: userBorder, fallback: resolvedUser, transparency: userBubbleBorderTransparency),
                     auraBorder: borderColor(hex: auraBorder, fallback: resolvedAura, transparency: auraBubbleBorderTransparency),
                     userAvatarBorder: borderColor(hex: userAvatarBorder, fallback: .white, transparency: userAvatarBorderTransparency),
                     auraAvatarBorder: borderColor(hex: auraAvatarBorder, fallback: .white, transparency: auraAvatarBorderTransparency))
    }

    public static func borderColor(hex: String, fallback: Color, transparency: Double) -> Color {
        (color(hex: hex) ?? fallback).opacity(1 - min(max(transparency, 0), 1))
    }

    public static func avatarSize(_ value: String) -> CGFloat {
        switch value { case "large": 46; case "medium": 38; default: 30 }
    }

    /// "#RRGGBB" → Color (sRGB); nil for "" or anything malformed.
    public static func color(hex: String) -> Color? {
        rgb(hex).map { Color(.sRGB, red: $0.r, green: $0.g, blue: $0.b) }
    }

    /// Color → "#RRGGBB" (sRGB), for storing what the color picker chose.
    public static func hex(_ color: Color) -> String {
        let c = NSColor(color).usingColorSpace(.sRGB) ?? .systemBlue
        let v = [c.redComponent, c.greenComponent, c.blueComponent].map { Int((min(max($0, 0), 1) * 255).rounded()) }
        return String(format: "#%02X%02X%02X", v[0], v[1], v[2])
    }

    /// White text unless white would be hard to read on the bubble (below WCAG's 3:1), then black.
    /// (Pure "whichever contrasts more" picks black on the system blue, unlike every Mac chat app.)
    public static func textColor(on bubble: Color) -> Color {
        let c = NSColor(bubble).usingColorSpace(.sRGB) ?? .systemBlue
        return prefersWhiteText(r: c.redComponent, g: c.greenComponent, b: c.blueComponent) ? .white : .black
    }

    static func prefersWhiteText(r: CGFloat, g: CGFloat, b: CGFloat) -> Bool {
        contrastWithWhite(r: r, g: g, b: b) >= 3
    }

    /// WCAG contrast ratio of white text on this color (1...21).
    static func contrastWithWhite(r: CGFloat, g: CGFloat, b: CGFloat) -> CGFloat {
        func linear(_ v: CGFloat) -> CGFloat { v <= 0.04045 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4) }
        let luminance = 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)
        return 1.05 / (luminance + 0.05)
    }

    static func rgb(_ hex: String) -> (r: CGFloat, g: CGFloat, b: CGFloat)? {
        let s = hex.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: "#", with: "")
        guard s.count == 6, let v = UInt32(s, radix: 16) else { return nil }
        return (CGFloat((v >> 16) & 0xFF) / 255, CGFloat((v >> 8) & 0xFF) / 255, CGFloat(v & 0xFF) / 255)
    }
}

// MARK: - copying

enum Clipboard {
    static func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}

// MARK: - moving the panel

/// A transparent strip that drags the window. The panel moves by its header only, so dragging
/// anywhere over the conversation selects text instead of moving the panel. (SwiftUI's
/// selectable text tells AppKit a drag on it "can move the window".)
struct WindowDragArea: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView { DragView() }
    func updateNSView(_ nsView: NSView, context: Context) {}

    private final class DragView: NSView {
        override var mouseDownCanMoveWindow: Bool { true }
        override func mouseDown(with event: NSEvent) { window?.performDrag(with: event) }
    }
}
