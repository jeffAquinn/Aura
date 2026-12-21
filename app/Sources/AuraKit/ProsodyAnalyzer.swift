import Foundation

public struct ProsodyFeatures: Encodable, Sendable {
    let pause, pitch, energy, rate, fillers: Double
}

/// Experimental within-take statistics on 16 kHz mono PCM. No recording is written.
enum ProsodyAnalyzer {
    static func analyze(_ audio: [Float], text: String) -> ProsodyFeatures? {
        let size = 640
        guard (16_000...1_920_000).contains(audio.count), !Task.isCancelled else { return nil }
        let words = text.lowercased().split { !$0.isLetter }
        guard words.count >= 2 else { return nil }
        var levels: [Double] = []
        for start in stride(from: 0, through: audio.count - size, by: size) {
            if Task.isCancelled { return nil }
            let power = audio[start..<(start + size)].reduce(Float.zero) { $0 + $1 * $1 }
            guard power.isFinite else { return nil }
            levels.append(sqrt(Double(power) / Double(size)))
        }
        let sorted = levels.sorted()
        let floor = sorted[sorted.count / 10], peak = sorted[sorted.count * 9 / 10]
        guard peak > 0.008, peak > floor * 2 else { return nil }
        let voiced = levels.indices.filter { levels[$0] > max(0.004, floor * 1.8, peak * 0.1) }
        guard voiced.count >= 12 else { return nil }
        let gap = zip(voiced, voiced.dropFirst()).map { $1 - $0 - 1 }.max() ?? 0
        let amplitudes = voiced.map { levels[$0] }.sorted()
        let energy = 20 * log10(amplitudes[amplitudes.count * 9 / 10] / amplitudes[amplitudes.count / 10])
        var pitches: [Double] = []
        // Sample at most 64 windows. Downsample by two before normalized autocorrelation.
        for i in stride(from: 0, to: voiced.count, by: (voiced.count + 63) / 64) {
            if Task.isCancelled { return nil }
            let start = voiced[i] * size
            var x = stride(from: start, to: start + size, by: 2).map { Double(audio[$0] + audio[$0+1]) / 2 }
            let mean = x.reduce(0,+) / Double(x.count)
            for j in x.indices { x[j] -= mean }
            var best = 0.65, lag = 0
            for shift in 20...100 {
                var ab = 0.0, aa = 0.0, bb = 0.0
                for j in 0..<220 {
                    let a = x[j], b = x[j + shift]
                    ab += a * b
                    aa += a * a
                    bb += b * b
                }
                let score = ab / max(sqrt(aa * bb), 1e-12)
                if score > best + 0.015 { best = score; lag = shift }
            }
            if lag > 0 { pitches.append(8000 / Double(lag)) }
        }
        guard pitches.count >= 6 else { return nil }
        pitches.sort()
        let pitch = pitches[pitches.count * 9 / 10] / pitches[pitches.count / 10] - 1
        let rate = Double(words.count) * 16000 / Double(audio.count)
        guard rate <= 30 else { return nil }
        let fillers = words.filter { ["um", "uh", "erm"].contains($0) }.count
        return ProsodyFeatures(pause: Double(gap) * 0.04, pitch: pitch, energy: energy,
                               rate: rate, fillers: Double(fillers) / Double(words.count))
    }
}
