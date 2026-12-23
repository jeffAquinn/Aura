import Foundation

public enum GraphFormat: String, CaseIterable, Sendable {
    case bar = "Bar", line = "Line", pie = "Pie"

    static func parse(_ language: String) -> Self? {
        switch language {
        case "chart", "graph", "bar", "barchart": .bar
        case "line", "linechart": .line
        case "pie", "piechart": .pie
        default: nil
        }
    }
}

/// Recognize the two text graph formats in older ChatView replies. Only printed
/// values are data. Never estimate values from bar lengths, letters or angles.
struct TextGraph {
    let format: GraphFormat
    let cells: [[String]]

    init?(_ lines: [String]) {
        guard lines.count >= 3, let first = lines.first else { return nil }
        let title = first.contains("█") ? "Value" : String(first.prefix(120))
        var rows: [[String]] = []
        if lines.contains(where: { $0.contains("█") }) {
            format = .bar
            for (i, line) in lines.enumerated() {
                if i == 0 && !line.contains("█") && !line.contains("│") { continue }
                if line.hasPrefix("└") || (i == lines.count - 1 && lines[i-1].hasPrefix("└")) { continue }
                guard let divider = line.firstIndex(where: { $0 == "│" || $0 == "|" }) else { return nil }
                let name = line[..<divider].trimmingCharacters(in: .whitespaces)
                let parts = line[line.index(after: divider)...].split(whereSeparator: \.isWhitespace)
                guard let value = parts.last, parts.count <= 2,
                      parts.dropLast().allSatisfy({ $0.allSatisfy { "█▉▊▋▌▍▎▏".contains($0) } }),
                      parts.count == 2 || Double(value) == 0 else { return nil }
                rows.append([name, String(value)])
            }
        } else {
            format = .pie
            var symbols = Set<Character>(), keys = Set<Character>()
            var percentages: [Double] = []
            for line in lines.dropFirst() {
                let fields = line.split(whereSeparator: \.isWhitespace)
                if line.hasSuffix("%") {
                    guard fields.count >= 4, fields[0].count == 1, let key = fields[0].first,
                          keys.insert(key).inserted, let percent = Double(fields[fields.count-1].dropLast()) else { return nil }
                    percentages.append(percent)
                    rows.append([fields.dropFirst().dropLast(2).joined(separator: " "), String(fields[fields.count-2])])
                } else {
                    guard rows.isEmpty, line.count >= 3, line.allSatisfy(\.isLetter) else { return nil }
                    symbols.formUnion(line)
                }
            }
            let values = rows.compactMap { Double($0[1]) }
            let total = values.reduce(0, +)
            guard symbols == keys, values.count == rows.count, total > 0, total.isFinite,
                  zip(values, percentages).allSatisfy({ abs($0 / total * 100 - $1) <= 0.51 }) else { return nil }
        }
        guard (2...40).contains(rows.count) else { return nil }
        cells = [["Category", title]] + rows
    }
}

extension SurfaceProjection {
    public var canShowPie: Bool {
        guard data.isChart, columns.count == 2, (1...12).contains(ids.count) else { return false }
        let values = ids.map { Double(data.rows[$0][columns[1]]) ?? -1 }
        let sum = values.reduce(0, +)
        return values.allSatisfy { $0 >= 0 } && sum.isFinite && sum > 0
    }

    public var pieTotal: Double {
        guard canShowPie else { return 0 }
        return ids.reduce(0) { $0 + (Double(data.rows[$1][columns[1]]) ?? 0) }
    }
}
