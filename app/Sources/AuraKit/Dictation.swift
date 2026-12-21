import Foundation

/// Chat dictation only appends text. The terminal's voice command parser is separate.
public enum Dictation {
    public static func appending(_ words: String, to draft: String) -> String {
        let text = words.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return draft }
        let space = draft.last.map { !$0.isWhitespace } ?? false
        return draft + (space ? " " : "") + text
    }

    /// How many of the first words of a live text the pass before it already had: up to the last place where three
    /// words in a row match (at the start, all of them). Cut off in a sentence, Whisper guesses its end, and the next
    /// pass corrects it: in noisy samples 5 in 397 agreed words were wrong, and 20 in 162 of the rest (2026-12-21).
    static func agreed(_ now: String, with before: String) -> Int {
        func words(_ s: String) -> [String] {
            s.split(whereSeparator: \.isWhitespace).map { $0.lowercased().filter { $0.isLetter || $0.isNumber } }
        }
        let new = words(now), old = words(before)
        // Matched in order, so a phrase said earlier doesn't vouch for the same words said again.
        var added = Set<Int>(), gone = Set<Int>()
        for change in new.difference(from: old) {
            switch change {
            case let .insert(offset, _, _): added.insert(offset)
            case let .remove(offset, _, _): gone.insert(offset)
            }
        }
        let kept = Array(zip(new.indices.filter { !added.contains($0) }, old.indices.filter { !gone.contains($0) }))
        for last in stride(from: kept.count - 1, through: 2, by: -1)
        where kept[last].0 - kept[last - 2].0 == 2 && kept[last].1 - kept[last - 2].1 == 2 { return kept[last].0 + 1 }
        return zip(new, old).prefix { $0 == $1 }.count
    }

    /// Where a long stretch of 16 kHz audio can be cut between words: the quietest fifth of a second in its last
    /// eight. Nil while it is short enough (25 s; Whisper hears 30 s at once) to transcribe whole: a cut costs words.
    static func quietCut(_ audio: [Float], longest: Int = 25 * 16_000) -> Int? {
        guard audio.count >= longest else { return nil }
        let step = 3_200
        let starts = stride(from: max(0, audio.count - 8 * 16_000), to: audio.count - step, by: step)
        let quietest = starts.min { a, b in
            audio[a..<a + step].reduce(0) { $0 + abs($1) } < audio[b..<b + step].reduce(0) { $0 + abs($1) }
        }
        return quietest.map { $0 + step / 2 }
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
