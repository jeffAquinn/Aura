import Foundation

/// Chat dictation only appends text. The terminal's voice command parser is separate.
public enum Dictation {
    public static func appending(_ words: String, to draft: String) -> String {
        let text = words.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return draft }
        let space = draft.last.map { !$0.isWhitespace } ?? false
        return draft + (space ? " " : "") + text
    }

    /// Whisper writes markers like "[BLANK_AUDIO]" or "[silence]" for audio without words. They are not
    /// dictation: they leave the text, and a take holding nothing else is no speech (trial of 2026-12-14).
    public static func spoken(_ text: String) -> String {
        let markers = #"\[[A-Z_ ]+\]|[\[(](?i:silence|music|inaudible|noise|blank[ _]audio|no speech|laughs?|laughter|applause)[\])]"#
        return text.replacingOccurrences(of: markers, with: " ", options: .regularExpression)
            .split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }
}

extension WhisperStreamingEngine {
    /// One actor turn owns the native buffer, including cleanup after a failed decode.
    func dictate(_ samples: [Float]) throws -> String {
        try Task.checkCancellation()
        reset()
        defer { reset() }
        let result = try push(samples: samples, finalize: true)
        try Task.checkCancellation()
        guard let text = result.map({ Dictation.spoken($0.text) }), !text.isEmpty else {
            throw WhisperInputError.noSpeech
        }
        return text
    }
}
