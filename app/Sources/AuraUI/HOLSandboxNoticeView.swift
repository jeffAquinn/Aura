import AuraKit
import SwiftUI

/// The sandbox notice above the HOL Terminal's output (ticket S6): a journal S2 kept, with Check
/// again; a session whose sandbox was cleaned up; a missing keychain link. It draws what
/// `HOLSandboxNotice` says and holds no logic of its own.
struct HOLSandboxNoticeView: View {
    let notice: HOLSandboxNotice
    let checkAgain: (String) -> Void
    let close: (String) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(notice.rows) { row in
                HStack(alignment: .top, spacing: 10) {
                    Image(systemName: cleaned(row) ? "checkmark.circle" : "exclamationmark.triangle")
                        .foregroundStyle(cleaned(row) ? MatrixTerminalTheme.brightGreen : .orange)
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(row.text)
                            .foregroundStyle(MatrixTerminalTheme.whiteGreen)
                        if let report = row.report {
                            Text("Last check: \(report)")
                                .font(.caption.monospaced())
                                .foregroundStyle(MatrixTerminalTheme.whiteGreen.opacity(0.72))
                                .textSelection(.enabled)
                        }
                        if let status = row.status {
                            Text(status).font(.caption).foregroundStyle(.orange)
                        }
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    control(row.control)
                }
            }
        }
        .font(.callout)
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.black.opacity(0.55))
        .overlay(alignment: .bottom) { Divider().overlay(MatrixTerminalTheme.green.opacity(0.55)) }
    }

    @ViewBuilder private func control(_ control: HOLSandboxNotice.Control) -> some View {
        switch control {
        case let .checkAgain(session, enabled):
            Button("Check again") { checkAgain(session) }
                .buttonStyle(MatrixTerminalButtonStyle())  // the HOL Terminal's own button
                .disabled(!enabled)
                .opacity(enabled ? 1 : 0.45)
                .help(enabled ? "Checks once more that session \(session)'s sandbox is gone, and opens the tool when it is."
                      : "Checking now.")
        case let .close(session):
            Button { close(session) } label: {
                Image(systemName: "xmark").foregroundStyle(MatrixTerminalTheme.whiteGreen.opacity(0.8)).padding(4).contentShape(.rect)
            }
                .buttonStyle(.plain)
                .help("Close this line.")
                .accessibilityLabel("Close")
        case .none:
            EmptyView()
        }
    }

    private func cleaned(_ row: HOLSandboxNotice.Row) -> Bool {
        if case .close = row.control { return true }
        return false
    }
}

extension HOLTerminalView {
    /// The terminal's sandbox notice, or nothing for a clean state. The body draws what this returns,
    /// and its actions go to the store.
    @MainActor static func sandboxNotice(for store: HOLStore) -> HOLSandboxNoticeView? {
        let notice = store.sandboxNotice
        guard !notice.rows.isEmpty else { return nil }
        return HOLSandboxNoticeView(notice: notice,
                                    checkAgain: { session in Task { await store.checkSandboxAgain(session) } },
                                    close: { session in store.closeSandboxCheck(session) })
    }
}
