import Foundation

public struct SurfaceQuery: Equatable, Sendable {
    public struct Sort: Equatable, Sendable {
        public let column: Int
        public var descending: Bool
        public init(_ column: Int, descending: Bool = false) {
            self.column = column
            self.descending = descending
        }
    }

    public var search = ""
    public var hidden = Set<Int>()
    public var sort: [Sort] = []
    public var format: GraphFormat?
    public var series: Int?
    public var range: Range<Int>?
    public init() {}

    public mutating func cycle(_ column: Int) {
        if let i = sort.firstIndex(where: { $0.column == column }) {
            if sort[i].descending { sort.remove(at: i) }
            else { sort[i].descending = true }
        } else { sort.append(Sort(column)) }
    }
}

public struct SurfaceData: Equatable, Sendable {
    public let header: [String]
    public let rows: [[String]]
    public let graph: GraphFormat?
    public var isChart: Bool { graph != nil }

    public init(_ header: [String], _ rows: [[String]]) {
        self.header = header
        self.rows = rows.map { row in header.indices.map { row.indices.contains($0) ? row[$0] : "" } }
        graph = nil
    }

    /// Local chart fences only. Keep malformed or oversized payloads as code.
    public init?(chart: String, language: String?) {
        guard chart.utf8.count <= 16384 else { return nil }
        let language = language?.lowercased() ?? ""
        let lines = chart.split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        guard let first = lines.first, (2...120).contains(lines.count) else { return nil }
        let cells: [[String]]
        if let kind = GraphFormat.parse(language) {
            guard lines.count <= 41 else { return nil }
            graph = kind
            let separator: Character = first.contains("\t") ? "\t" : ","
            cells = lines.map { line in
                line.split(separator: separator, omittingEmptySubsequences: false).map { $0.trimmingCharacters(in: .whitespaces) }
            }
        } else if ["", "text", "plaintext"].contains(language), let legacy = TextGraph(lines) {
            graph = legacy.format
            cells = legacy.cells
        } else { return nil }
        let titles = cells[0]
        let body = Array(cells.dropFirst())
        guard (2...7).contains(titles.count), !titles.contains(""), Set(titles.dropFirst()).count == titles.count - 1,
              body.allSatisfy({ row in
                  row.count == titles.count && (1...80).contains(row[0].count)
                      && row.dropFirst().allSatisfy { Double($0)?.isFinite == true }
              }), Set(body.map { $0[0] }).count == body.count else { return nil }
        header = titles
        rows = body
        if graph == .pie && !project(.init()).canShowPie { return nil }
    }

    public func project(_ query: SurfaceQuery) -> SurfaceProjection {
        let columns = header.indices.filter {
            isChart ? ($0 == 0 || query.series == nil || query.series == $0) : !query.hidden.contains($0)
        }
        var ids = rows.indices.filter { i in
            if isChart { return query.range?.contains(i) ?? true }
            return query.search.isEmpty || rows[i].contains { $0.localizedCaseInsensitiveContains(query.search) }
        }
        let keys = query.sort.filter { columns.contains($0.column) }
        if !keys.isEmpty {
            // Use one comparison rule per column to keep mixed-type ordering transitive.
            let numeric = Set(keys.map(\.column).filter { c in ids.allSatisfy { Double(rows[$0][c])?.isFinite == true } })
            ids.sort { a, b in
                for key in keys {
                    let x = rows[a][key.column], y = rows[b][key.column]
                    if numeric.contains(key.column), let l = Double(x), let r = Double(y) {
                        if l != r { return key.descending ? l > r : l < r }
                    } else {
                        let order = x.localizedStandardCompare(y)
                        if order != .orderedSame { return order == (key.descending ? .orderedDescending : .orderedAscending) }
                    }
                }
                return a < b
            }
        }
        var result = SurfaceProjection(data: self, ids: ids, columns: columns, format: query.format ?? graph ?? .bar)
        if result.format == .pie && !result.canShowPie { result.format = .bar }
        return result
    }
}

public struct SurfaceProjection: Sendable {
    public enum Format { case csv, tsv, markdown, json }
    public let data: SurfaceData
    public let ids: [Int]
    public let columns: [Int]
    public fileprivate(set) var format: GraphFormat
    public var header: [String] { columns.map { data.header[$0] } }
    public func row(_ id: Int) -> [String] { columns.map { data.rows[id][$0] } }
    public var rows: [[String]] { ids.map(row) }
    public var countLabel: String { "\(ids.count) rows × \(columns.count) columns" }

    public func export(_ format: Format) -> String {
        switch format {
        case .json:
            var used = Set<String>()
            let names = header.map { name in
                var key = name, n = 1
                while !used.insert(key).inserted { n += 1; key = "\(name) (\(n))" }
                return key
            }
            let objects = rows.map { Dictionary(uniqueKeysWithValues: zip(names, $0)) }
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
            return String(decoding: (try? encoder.encode(objects)) ?? Data(), as: UTF8.self)
        case .markdown:
            func line(_ fields: [String]) -> String {
                let values = fields.map {
                    $0.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "|", with: "\\|")
                        .components(separatedBy: .newlines).joined(separator: "<br>")
                }
                return "| " + values.joined(separator: " | ") + " |"
            }
            return ([line(header), line(header.map { _ in "---" })] + rows.map(line)).joined(separator: "\n")
        case .csv, .tsv:
            let delimiter = format == .csv ? "," : "\t"
            return ([header] + rows).map { fields in
                fields.map { field in
                    guard field.contains(delimiter) || field.contains("\"") || field.contains(where: \.isNewline) else { return field }
                    return "\"" + field.replacingOccurrences(of: "\"", with: "\"\"") + "\""
                }.joined(separator: delimiter)
            }.joined(separator: format == .csv ? "\r\n" : "\n")
        }
    }
}
