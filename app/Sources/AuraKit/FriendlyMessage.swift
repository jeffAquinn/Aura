import Foundation

/// Plain-language messages for everything that can go wrong. Technical detail goes to the logs,
/// never to the panel.
public enum FriendlyMessage {
    public static let offline = "Aura is offline. Please check your connection."
    public static let reconnecting = "Aura is offline. Reconnecting…"

    /// The server's own words for a refusal it gave (a floor, a hold, a turn in flight, a rule of the audit),
    /// or `fallback` when it gave none. For pages that send one change and show what came back.
    public static func serverWords(_ error: Error, else fallback: String) -> String {
        if case AuraClientError.http(_, let message) = error, !message.isEmpty { return message }
        return fallback
    }

    /// For a reply that failed mid-turn. Connection status itself is shown by the banner.
    public static func turnFailed(_ error: Error) -> String {
        if describe(error) == offline { return "Aura went offline before answering. Try again once it's back." }
        return describe(error)
    }

    public static func describe(_ error: Error) -> String {
        if let error = error as? AuraClientError {
            switch error {
            case let .http(status, message):
                switch status {
                case 401: return "Aura couldn't confirm this session. Choose Restart Aura from the menu bar icon."
                case 409 where message.localizedCaseInsensitiveContains("approval"):
                    return "Please answer Aura's approval request first."
                case 409 where isPlainReason(message):
                    // A refused turn's own reason ("…need a local model…", "HOL preparation failed
                    // at …"): shown as written, but only a short, single, path-free sentence.
                    return message
                case 409: return "Aura is still working on your last request."
                case 422 where message.hasPrefix("This message is too large for"):
                    return message
                case 422: return "Aura couldn't read that request. Please try again."
                case 507:
                    // A decision that took effect but whose audit entry couldn't be saved: the
                    // server's text says so, so nobody retries a completed action (Aura, 2026-12-13).
                    return message
                default: return "Aura ran into a problem. Please try again."
                }
            case let .filesChanged(message, _), let .shipRefused(message, _, _), let .pushCheck(message, _), let .changeConflict(message, _, _):
                return message  // the server's own reason, written for the user (W8b)
            case .noCardID:
                return AuraClientError.noCardIDWords
            case .unreadableStream:
                return AuraClientError.unreadableWords
            case .noSuchChat:
                return AuraClientError.noSuchChatWords
            case .badResponse, .notSent:
                return "Aura ran into a problem. Please try again."
            }
        }
        if let error = error as? NeoLaunchIncomplete { return error.errorDescription ?? "" }
        if let error = error as? HOLSessionError {
            return error.message  // the HOL session's own reason, written for the user
        }
        if let error = error as? URLError {
            switch error.code {
            case .cannotConnectToHost, .networkConnectionLost, .notConnectedToInternet,
                 .cannotFindHost, .timedOut, .dnsLookupFailed:
                return offline
            default:
                break
            }
        }
        if let error = error as? ServerManager.ServerError {
            switch error {
            case .uvNotFound: return "Aura can't start: a required tool (uv) isn't installed."
            case .exitedEarly, .timedOut: return "Aura couldn't start. Choose Restart Aura from the menu bar icon."
            }
        }
        return "Something went wrong. Please try again."
    }

    /// A refused Create turn (the HOL Terminal's message and Forward). The server writes these
    /// reasons for the user, and they name Vault files ("new file: Aura/notes.md"), which the
    /// user needs to act. Shown as written when bounded, one line, and free of absolute paths;
    /// anything else gets `describe`'s wording. (Live run, 2026-12-06: a refusal that named a Vault
    /// file was shown as "Aura is still working on your last request.")
    public static func holTurn(_ error: Error) -> String {
        if case let .http(409, message)? = error as? AuraClientError, isVaultReason(message) { return message }
        return describe(error)
    }

    static func isVaultReason(_ message: String) -> Bool {
        (20...600).contains(message.count) && message.hasSuffix(".") && !message.contains("\n")
            && !message.contains("\\") && !message.contains("Traceback") && !message.contains("~")
            && !message.localizedCaseInsensitiveContains("busy")
            && message.range(of: #"(^|[^A-Za-z0-9._\-])/"#, options: .regularExpression) == nil
    }

    /// A server refusal written for people: bounded, one line, no paths or tracebacks, and not the
    /// generic busy notice (which keeps its friendlier wording).
    static func isPlainReason(_ message: String) -> Bool {
        (20...240).contains(message.count) && message.hasSuffix(".")
            && !message.contains("\n") && !message.contains("/") && !message.contains("\\")
            && !message.contains("Traceback") && !message.localizedCaseInsensitiveContains("busy")
    }
}
