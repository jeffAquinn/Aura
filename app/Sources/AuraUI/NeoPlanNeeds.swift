import AuraKit
import SwiftUI

/// N3: what a plan adds where its checks run, never to Create's container. The summary stays in view above the plan's scrolling text,
/// so a warning is announced even when its package is further down.
struct NeoPlanNeedsSummary: View {
    let needs: NeoPlanNeeds
    @Environment(\.chatText) private var chat

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Label(needs.heading, systemImage: "shippingbox").font(chat.font(0.8, weight: .semibold))
            if let warning = needs.warning {
                Label { Text(verbatim: warning) } icon: { Image(systemName: "exclamationmark.triangle.fill") }
                    .font(chat.font(0.76)).foregroundStyle(.orange)
            }
            Text(NeoPlanNeeds.onApprove).font(chat.font(0.72)).foregroundStyle(.secondary)
        }
        .fixedSize(horizontal: false, vertical: true)
    }
}

/// Every package, direct and pulled in, as the approval covers it. A package's text is shown as written:
/// no Markdown, and no display names.
struct NeoPlanNeedsList: View {
    let needs: NeoPlanNeeds
    @Environment(\.chatText) private var chat

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(needs.toAdd.enumerated()), id: \.offset) { _, package in
                VStack(alignment: .leading, spacing: 2) {
                    Text(verbatim: package.title).font(chat.font(0.78).monospaced().weight(.semibold))
                    Text(verbatim: package.facts).font(chat.font(0.72)).foregroundStyle(.secondary)
                    ForEach(Array(package.warnings.enumerated()), id: \.offset) { _, finding in warning(finding) }
                    ForEach(Array(package.notes.enumerated()), id: \.offset) { _, finding in
                        Text(verbatim: finding.message).font(chat.font(0.72)).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .textSelection(.enabled)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Packages this plan adds")
    }

    private func warning(_ finding: Finding) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange).accessibilityLabel("Warning")
            VStack(alignment: .leading, spacing: 1) {
                Text(verbatim: finding.message.prefix(1).uppercased() + finding.message.dropFirst()).font(chat.font(0.76, weight: .semibold))
                if !finding.detail.isEmpty {
                    Text(verbatim: finding.detail).font(chat.font(0.7).monospaced()).foregroundStyle(.secondary)
                }
                if let why = finding.why, !why.isEmpty { Text(verbatim: why).font(chat.font(0.74)) }
            }
        }
    }
}
