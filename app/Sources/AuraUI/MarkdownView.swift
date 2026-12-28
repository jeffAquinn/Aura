import AppKit
import AuraKit
import SwiftUI

/// Renders a (possibly still-streaming) Markdown reply natively: no raw `**`, `#` or ``` left.
struct MarkdownView: View {
    private let blocks: [MarkdownBlock]
    private let localImages: [LocalImageReference]
    private let externalLinks: [ExternalLinkReference]

    init(_ text: String, vaultRoot: String? = nil) {
        blocks = Markdown.blocks(text)
        localImages = RichMedia.localImages(in: text, vaultRoot: vaultRoot)
        externalLinks = RichMedia.externalLinks(in: text)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            ForEach(blocks) { block in
                BlockView(block: block)
                    .padding(.leading, CGFloat(block.quoteDepth) * 12)
                    .overlay(alignment: .leading) {
                        if block.quoteDepth > 0 {
                            Capsule().fill(.tertiary).frame(width: 3)
                        }
                    }
                    .foregroundStyle(block.quoteDepth > 0 ? .secondary : .primary)
            }
            ForEach(localImages) { LocalImageCard(reference: $0) }
            ForEach(externalLinks) { ExternalLinkCard(reference: $0) }
        }
        .textSelection(.enabled)
    }
}

private struct BlockView: View {
    let block: MarkdownBlock
    @Environment(\.chatText) private var chat

    var body: some View {
        content.font(chat.font())
    }

    @ViewBuilder private var content: some View {
        switch block.kind {
        case .paragraph:
            LongText(styledMarkdown(block.text, chat))
        case let .heading(level):
            Text(styledMarkdown(block.text, chat))
                .font(level <= 1 ? chat.font(1.2, weight: .semibold) : level == 2 ? chat.font(1.05, weight: .bold)
                    : chat.font(1, weight: .semibold))
                .padding(.top, 4)
        case let .listItem(marker, depth):
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text(marker)
                    .foregroundStyle(.secondary)
                    .monospacedDigit()
                    .frame(minWidth: 14, alignment: .trailing)
                LongText(styledMarkdown(block.text, chat))
            }
            .padding(.leading, CGFloat(depth) * 18)
        case let .code(language):
            if let chart = SurfaceData(chart: block.plainText, language: language) {
                DataSurface(input: SurfaceInput(data: chart))
            } else {
                CodeBlockView(code: block.plainText, language: language)
            }
        case .rule:
            Divider().padding(.vertical, 2)
        case let .table(header, rows):
            DataSurface(input: SurfaceInput(header: header, rows: rows, chat: chat))
        }
    }
}

/// Inline `code` gets an explicit monospaced face and a subtle background; links are underlined
/// (they keep the bubble's text color, so they stay readable on any bubble).
func styledMarkdown(_ text: AttributedString, _ chat: ChatTextStyle) -> AttributedString {
    var out = text
    for run in text.runs {
        if run.inlinePresentationIntent?.contains(.code) == true {
            out[run.range].font = chat.code()
            out[run.range].backgroundColor = Color.black.opacity(0.14)
        }
        if run.link != nil {
            // Opening external content is an explicit choice in ExternalLinkCard below, never a
            // side effect of selecting/reading a message bubble.
            out[run.range].link = nil
            out[run.range].underlineStyle = .single
        }
    }
    return out
}

private struct CodeBlockView: View {
    let code: String
    let language: String?
    @State private var copied = false
    @Environment(\.chatText) private var chat

    var body: some View {
        RichContentContainer {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text(language ?? "code")
                        .font(.caption2.weight(.medium))
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(code, forType: .string)
                        copied = true
                    } label: {
                        Label(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc")
                            .font(.caption2)
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(.secondary)
                    .help("Copy code")
                }
                FitsOrScrolls {
                    // In pieces of 60 lines: one Text taller than a layer can be draws nothing (TextChunks).
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(TextChunks.splitLines(code).enumerated()), id: \.offset) { _, piece in
                            Text(piece).font(chat.code()).fixedSize().textSelection(.enabled)
                        }
                    }
                }
            }
        }
    }
}

/// A composable rich-content shell. The parent bubble owns the available width while complex
/// children receive an explicit local viewport instead of escaping into the transcript layout.
private struct RichContentContainer<Content: View>: View {
    let axes: Axis.Set
    let maxHeight: CGFloat?
    @ViewBuilder let content: Content

    init(axes: Axis.Set = [], maxHeight: CGFloat? = nil, @ViewBuilder content: () -> Content) {
        self.axes = axes
        self.maxHeight = maxHeight
        self.content = content()
    }

    var body: some View {
        Group {
            if axes.isEmpty {
                content
                    .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                ScrollView(axes, showsIndicators: true) {
                    content
                        .frame(maxWidth: axes.contains(.horizontal) ? nil : .infinity,
                               alignment: .topLeading)
                }
                .frame(maxWidth: .infinity, maxHeight: maxHeight, alignment: .topLeading)
            }
        }
        .padding(10)
        .background(Color.black.opacity(0.12), in: .rect(cornerRadius: 10))
        .auraDepthBorder(RoundedRectangle(cornerRadius: 10), color: .primary, intensity: 0.65)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct LocalImageReference: Identifiable {
    let url: URL
    let alt: String
    var id: String { url.path }
}

struct ExternalLinkReference: Identifiable {
    let url: URL
    let label: String
    var id: String { url.absoluteString }

    var isVideo: Bool {
        let videoHosts = ["youtube.com", "www.youtube.com", "youtu.be", "vimeo.com"]
        let videoExtensions = ["mp4", "mov", "m4v", "webm"]
        return videoHosts.contains(url.host?.lowercased() ?? "") || videoExtensions.contains(url.pathExtension.lowercased())
    }

    var isSecure: Bool { url.scheme?.lowercased() == "https" }
}

/// References are parsed from Markdown source only to decide how it is presented. Local images
/// must resolve inside the current Vault; HTTP(S) URLs are shown as non-loading approval cards.
enum RichMedia {
    private static let markdownLink = try! NSRegularExpression(pattern: #"!?\[([^\]]*)\]\((https?://[^\s)]+)\)"#)
    private static let markdownImage = try! NSRegularExpression(pattern: #"!\[([^\]]*)\]\(([^\s)]+)\)"#)
    private static let rawURL = try! NSRegularExpression(pattern: #"https?://[^\s<>\]\[()]+"#)
    /// What ends a sentence or an emphasis around an address, and never an address as people write one.
    private static let trailing = CharacterSet(charactersIn: ".,;:!?*'\"`\u{2019}\u{201D}")
    /// What an address can be written inside, and what closes each.
    private static let closes: [Character: Character] = ["`": "`", "\"": "\"", "\u{201C}": "\u{201D}"]
    private static let imageExtensions = Set(["png", "jpg", "jpeg", "gif", "heic", "tiff", "webp"])

    fileprivate static func localImages(in source: String, vaultRoot: String?) -> [LocalImageReference] {
        guard let vaultRoot, !vaultRoot.isEmpty else { return [] }
        let root = URL(fileURLWithPath: vaultRoot).resolvingSymlinksInPath().standardizedFileURL
        let range = NSRange(source.startIndex..., in: source)
        var seen = Set<String>()
        return markdownImage.matches(in: source, range: range).compactMap { match in
            guard let altRange = Range(match.range(at: 1), in: source), let sourceRange = Range(match.range(at: 2), in: source),
                  let url = localURL(String(source[sourceRange]), root: root), imageExtensions.contains(url.pathExtension.lowercased()),
                  seen.insert(url.path).inserted else { return nil }
            return LocalImageReference(url: url, alt: String(source[altRange]))
        }
    }

    static func externalLinks(in source: String) -> [ExternalLinkReference] {
        let range = NSRange(source.startIndex..., in: source)
        var labels: [String: String] = [:]
        for match in markdownLink.matches(in: source, range: range) {
            guard let labelRange = Range(match.range(at: 1), in: source), let urlRange = Range(match.range(at: 2), in: source) else { continue }
            let raw = String(source[urlRange])
            labels[raw] = String(source[labelRange])
        }
        var seen = Set<String>()
        return rawURL.matches(in: source, range: range).compactMap { match in
            guard let range = Range(match.range, in: source), let url = URL(string: written(source, range)),
                  ["http", "https"].contains(url.scheme?.lowercased() ?? ""), url.host != nil,
                  seen.insert(url.absoluteString).inserted else { return nil }
            return ExternalLinkReference(url: url, label: labels[url.absoluteString] ?? url.host ?? url.absoluteString)
        }
    }

    /// The address as it was written, without what was written around it (the user, 2026-12-28: a card sent
    /// the closing backtick and the full stop to the browser with the address, and the site answered that
    /// no such page exists). What stands before the address says where it ends:
    /// - a Markdown link's `](`: the address is whole, up to the closing parenthesis the match stopped at;
    /// - a backtick or a double quote: it ends at the one that closes it, and is whole up to there;
    /// - anything else: the punctuation that ends its sentence or closes an emphasis is not part of it.
    /// So an address that really ends in "!" or holds a quote is kept where it is marked off (the code review).
    private static func written(_ source: String, _ range: Range<String.Index>) -> String {
        let matched = source[range]
        let before = source[..<range.lowerBound]
        if before.hasSuffix("](") { return String(matched) }
        if let opener = before.last, let closer = closes[opener], let end = matched.firstIndex(of: closer) {
            return String(matched[..<end])
        }
        var address = matched
        while let last = address.unicodeScalars.last, trailing.contains(last) { address = address.dropLast() }
        return String(address)
    }

    private static func localURL(_ raw: String, root: URL) -> URL? {
        let candidate: URL
        if raw.hasPrefix("file://") {
            guard let url = URL(string: raw), url.isFileURL else { return nil }
            candidate = url
        } else if raw.hasPrefix("/") {
            candidate = URL(fileURLWithPath: raw)
        } else if !raw.contains("://") {
            candidate = root.appending(path: raw)
        } else {
            return nil
        }
        let resolved = candidate.resolvingSymlinksInPath().standardizedFileURL
        guard resolved.path.hasPrefix(root.path + "/") else { return nil }
        return resolved
    }
}

private struct LocalImageCard: View {
    let reference: LocalImageReference

    var body: some View {
        if let image = NSImage(contentsOf: reference.url) {
            RichContentContainer {
                VStack(alignment: .leading, spacing: 6) {
                    Image(nsImage: image)
                        .resizable()
                        .interpolation(.high)
                        .scaledToFit()
                        .frame(maxWidth: 560, maxHeight: 420, alignment: .leading)
                        .clipShape(.rect(cornerRadius: 9))
                    Label(reference.alt.isEmpty ? reference.url.lastPathComponent : reference.alt, systemImage: "photo")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityLabel("Local Vault image: \(reference.alt.isEmpty ? reference.url.lastPathComponent : reference.alt)")
        }
    }
}

private struct ExternalLinkCard: View {
    enum Decision { case pending, allowed, denied }

    let reference: ExternalLinkReference
    @State private var decision: Decision = .pending

    var body: some View {
        RichContentContainer {
            HStack(alignment: .top, spacing: 9) {
                Image(systemName: reference.isVideo ? "play.rectangle.fill" : "link")
                    .foregroundStyle(.secondary)
                    .frame(width: 18)
                VStack(alignment: .leading, spacing: 4) {
                    Text(reference.isVideo ? "External video link" : reference.isSecure ? "External link" : "Unsecured external link")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(.secondary)
                    Text(reference.label)
                        .font(.callout.weight(.medium))
                        .fixedSize(horizontal: false, vertical: true)
                    Text(reference.url.host ?? reference.url.absoluteString)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    if !reference.isSecure {
                        Label("This link does not use HTTPS.", systemImage: "exclamationmark.triangle")
                            .font(.caption)
                            .foregroundStyle(.orange)
                    }
                    controls
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("External \(reference.isVideo ? "video " : "")link to \(reference.url.host ?? "unknown host")")
    }

    @ViewBuilder private var controls: some View {
        switch decision {
        case .pending:
            HStack(spacing: 8) {
                Button("Deny") { decision = .denied }.buttonStyle(.borderless)
                Button("Allow") { decision = .allowed }.buttonStyle(.borderedProminent)
            }
            .controlSize(.small)
        case .allowed:
            Link("Open approved link", destination: reference.url)
                .buttonStyle(.borderedProminent)
                .controlSize(.small)
        case .denied:
            Label("Link denied", systemImage: "xmark.shield")
                .font(.caption.weight(.medium))
                .foregroundStyle(.secondary)
        }
    }
}

/// Lays content out at full width; scrolls horizontally only when a line is too wide.
/// Wrapped text that may be very long, drawn in pieces (TextChunks): macOS draws a whole `Text` as
/// one layer, and a message taller than a layer can be showed nothing but the panel's background.
struct LongText: View {
    let pieces: [AttributedString]
    init(_ text: AttributedString) { pieces = TextChunks.split(text) }
    init(_ text: String) { pieces = TextChunks.split(text).map { AttributedString($0) } }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {  // 4: the line spacing, so pieces read as one text
            ForEach(Array(pieces.enumerated()), id: \.offset) { _, piece in
                Text(piece).lineSpacing(4).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

private struct FitsOrScrolls<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        ViewThatFits(in: .horizontal) {
            content
            ScrollView(.horizontal, showsIndicators: false) { content }
        }
    }
}
