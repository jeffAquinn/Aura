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
    /// A bracket goes when it holds one of these non-speech words, in any case, with or without other
    /// words around it ("[MUSIC PLAYING]", "(speaking in foreign language)"). Other bracketed words the
    /// user says ("[API]", "[TODO]") stay (Aura's round-2 review, 2026-12-15).
    static let nonSpeechWords = [
        "blank[ _]audio", "silen(?:ce|t)", "music(?:al)?", "inaudible", "unintelligible", "indistinct",
        "noises?", "sounds?", "no speech", "pause", "laugh(?:s|ing|ter)?", "chuckl(?:es?|ing)", "applause",
        "clapping", "typing", "cough(?:s|ing)?", "sigh(?:s|ing)?", "breath(?:s|ing)?", "clicking",
        "ringing", "beeping", "buzzing", "static", "crosstalk", "whispering", "humming", "footsteps",
        "foreign language",
    ]

    public static func spoken(_ text: String) -> String {
        let word = "(?:" + nonSpeechWords.joined(separator: "|") + ")"
        let markers = #"(?i)[\[(][^\[\]()\n]*?\b"# + word + #"\b[^\[\]()\n]*[\])]"#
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
