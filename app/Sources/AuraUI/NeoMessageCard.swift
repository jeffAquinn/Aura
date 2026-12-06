import AuraKit
import SwiftUI

/// Neo's own message card (the user's request, 2026-12-03), in ChatView and the HOL Terminal: his
/// portrait, "Neo · engine · model", and every permission he has this session as the server states
/// them, in his own bubble colors (Settings → Chat appearance → Neo's bubbles).
struct NeoMessageCard: View {
    let text: String
    let lead: NeoLeadCard?
    var steps: [String] = []
    @Environment(\.chatText) private var chat
    @AppStorage(ChatAppearance.avatarSizeKey) private var avatarSize = ChatAppearance.defaultAvatarSize
    @AppStorage(ChatAppearance.textPaddingKey) private var textPadding = ChatAppearance.defaultTextPadding
    @AppStorage(ChatAppearance.neoLeadBubbleKey) private var bubbleHex = ChatAppearance.defaultNeoLeadBubble
    @AppStorage(ChatAppearance.neoLeadTextKey) private var textHex = ChatAppearance.defaultNeoLeadText
    @AppStorage(ChatAppearance.neoLeadBubbleTransparencyKey) private var transparency = ChatAppearance.defaultNeoLeadBubbleTransparency
    @State private var hovering = false
    @State private var copied = false

    static let portrait: Image? = {
        guard let url = Bundle.main.url(forResource: "Neo", withExtension: "jpeg"),
              let image = NSImage(contentsOf: url) else { return nil }
        return Image(nsImage: image)
    }()

    private var base: Color { ChatAppearance.color(hex: bubbleHex) ?? .green }
    private var fill: Color { base.opacity(1 - min(max(transparency, 0), 1)) }
    private var ink: Color { ChatAppearance.color(hex: textHex) ?? ChatAppearance.textColor(on: base) }

    var body: some View {
        HStack(alignment: .bottom, spacing: 6) {
            HStack(alignment: .center, spacing: 10) {
                AvatarView(image: Self.portrait, size: ChatAppearance.avatarSize(avatarSize))
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Text("Create").font(chat.font(0.82, weight: .bold))
                        Text(lead?.runsOn ?? "lead developer").font(chat.font(0.72)).opacity(0.75)
                    }
                    ParsedMarkdown(text: text, vaultRoot: nil).equatable()
                        .tint(ink)
                        .textSelection(.enabled)
                    if let lead, !lead.permissions.isEmpty {
                        Label(lead.permissions.joined(separator: " · "), systemImage: "lock.shield")
                            .font(chat.font(0.66))
                            .opacity(0.8)
                            .fixedSize(horizontal: false, vertical: true)
                            .help("Create's permissions in this session, as Aura's server enforces them")
                    }
                    if !steps.isEmpty {
                        DisclosureGroup("\(steps.count) step\(steps.count == 1 ? "" : "s")") {
                            VStack(alignment: .leading, spacing: 3) {
                                ForEach(Array(steps.enumerated()), id: \.offset) { _, step in
                                    Text(step).font(.caption.monospaced()).textSelection(.enabled)
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .font(chat.font(0.7))
                    }
                }
                .foregroundStyle(ink)
                .padding(.horizontal, ChatAppearance.textPadding(textPadding))
                .padding(.vertical, ChatAppearance.verticalTextPadding(textPadding))
                .background(fill, in: .rect(cornerRadius: 16))
                .bubbleEdge(base.opacity(0.62), radius: 16)
                .contextMenu { Button("Copy Message") { Clipboard.copy(text) } }
            }
            Button {
                Clipboard.copy(text)
                copied = true
            } label: {
                Image(systemName: copied ? "checkmark" : "doc.on.doc").font(.caption)
            }
            .buttonStyle(.plain)
            .foregroundStyle(.secondary)
            .help("Copy Create's message")
            .opacity(hovering || copied ? 1 : 0)
            Spacer(minLength: 8)
        }
        .onHover { hovering = $0; if !$0 { copied = false } }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Create, \(lead?.runsOn ?? "lead developer"): \(text)")
    }
}
