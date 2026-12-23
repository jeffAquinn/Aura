import Foundation

/// Immutable drawing instructions in logical points, shared by SVG, preview and PNG.
public struct SurfaceSnapshot: Sendable {
    public enum Aspect: String, CaseIterable, Sendable {
        case wide = "16:9", portrait = "4:5", square = "1:1"
        public var size: CGSize {
            switch self {
            case .wide: CGSize(width: 960, height: 540)
            case .portrait: CGSize(width: 720, height: 900)
            case .square: CGSize(width: 800, height: 800)
            }
        }
    }

    public enum Mark: Sendable {
        case box(CGRect, String)
        case path([CGPoint], String, filled: Bool)
        case label(String, CGRect, Int, String)
    }
    public static let palette = ["1665CC","008074","B55410","8141BD","BA2862","476412","9F3858","167B96","865433","5548B6","5A7525","B12C92"]
    public static let brightPalette = ["68A9FF","4FDBBC","FFB167","BD9DFF","FF84A6","C1DF69",
                                       "E06572","5FCEE9","D99973","8F8BFF","80C675","FD89ED"]
    public let size: CGSize
    public private(set) var marks: [Mark] = []

    public init(_ view: SurfaceProjection, aspect: Aspect = .wide, watermark: Bool = false, metadata: Bool = false) {
        size = aspect.size
        let width = size.width - 72
        let bottom = size.height - (watermark || metadata ? 70 : 34)
        box(0, 0, size.width, size.height, "FFFFFF")
        if watermark { label("Aura", size.width - 100, size.height - 46, 74, 20, "1665CC") }
        if metadata { label(view.countLabel, 36, size.height - 44, width - 90, 15) }
        if view.data.isChart, !view.ids.isEmpty, view.columns.count > 1 {
            if view.format == .pie { pie(view, width, bottom) }
            else { chart(view, width, bottom) }
        } else {
            let count = min(view.columns.count, Int(width / 126))
            let step = width / CGFloat(max(1, count))
            let displayed = view.ids.prefix(Int((bottom - 96) / 36))
            label("Table   ·   \(displayed.count) of \(view.ids.count) rows   ·   \(count) of \(view.columns.count) columns", 36, 26, width, 18)
            box(36, 60, width, 36, "DEEAF9")
            for (i, c) in view.columns.prefix(count).enumerated() {
                label(view.data.header[c], 44 + CGFloat(i) * step, 68, step - 16, 15)
            }
            for (i, id) in displayed.enumerated() {
                let y = 96 + CGFloat(i) * 36
                if i.isMultiple(of: 2) { box(36, y, width, 36, "F3F6FA") }
                for (j, c) in view.columns.prefix(count).enumerated() {
                    label(view.data.rows[id][c], 44 + CGFloat(j) * step, y + 8, step - 16, 15)
                }
            }
        }
    }

    private mutating func chart(_ view: SurfaceProjection, _ width: CGFloat, _ bottom: CGFloat) {
        let series = view.columns.dropFirst()
        let rows = view.rows
        let values = rows.flatMap { $0.dropFirst().compactMap { Double($0) } }
        let magnitude = values.map(abs).max() ?? 0
        let scale = magnitude == 0 ? 1 : magnitude
        let low = min(0, (values.min() ?? 0) / scale)
        let high = magnitude == 0 ? 1 : max(0, (values.max() ?? 0) / scale)
        let top: CGFloat = series.count > 3 ? 124 : 96
        func y(_ normalized: Double) -> CGFloat { top + (bottom - 44 - top) * (high - normalized) / (high - low) }
        label(view.header[0], 36, 18, width, 22)
        for (i, c) in series.enumerated() {
            let x = 36 + CGFloat(i % 3) * width / 3
            let line = CGFloat(54 + i / 3 * 26)
            box(x, line + 4, 12, 12, Self.palette[c - 1])
            label(view.data.header[c], x + 20, line, width / 3 - 24, 15)
        }
        for i in 0...4 {
            let tick = high - (high - low) * Double(i) / 4
            box(122, y(tick), width - 86, 1, "D3DDEA")
            label(String(format: "%.3g", tick * scale), 26, y(tick) - 9, 94, 13)
        }
        box(122, y(0), width - 86, 1, "627289")
        let step = (width - 86) / CGFloat(rows.count)
        let stride = max(1, Int(ceil(68 / step)))
        var lines = Array(repeating: [CGPoint](), count: series.count)
        for (i, row) in rows.enumerated() {
            let x = 122 + CGFloat(i) * step
            if i.isMultiple(of: stride) {
                label(row[0], x, bottom - 32, min(step * CGFloat(stride), size.width - x - 6), 13)
            }
            let bar = step * 0.82 / CGFloat(series.count)
            for (j, c) in series.enumerated() {
                let end = y((Double(row[j+1]) ?? 0) / scale)
                if view.format == .line {
                    lines[j].append(CGPoint(x: x + step / 2, y: end))
                    continue
                }
                box(x + step * 0.09 + CGFloat(j) * bar, min(y(0), end), bar * 0.94, abs(end - y(0)), Self.palette[c - 1])
            }
        }
        for (j, c) in series.enumerated() where !lines[j].isEmpty {
            let color = Self.palette[c - 1]
            marks.append(.path(lines[j], color, filled: false))
            for p in lines[j] { box(p.x - 3, p.y - 3, 6, 6, color) }
        }
    }

    private mutating func pie(_ view: SurfaceProjection, _ width: CGFloat, _ bottom: CGFloat) {
        let total = view.pieTotal
        let center = CGPoint(x: 36 + width * 0.235, y: (bottom + 68) / 2)
        let radius = min(width * 0.226, (bottom - 80) / 2)
        let step = min(44, (bottom - 68) / CGFloat(view.ids.count))
        let column = view.columns[1]
        label(view.data.header[column], 36, 22, width, 21)
        var start = -Double.pi / 2
        for (index, id) in view.ids.enumerated() {
            let color = Self.palette[id % Self.palette.count]
            let row = view.data.rows[id]
            let share = (Double(row[column]) ?? 0) / total
            let end = start + share * 2 * .pi
            let steps = max(2, Int(ceil(share * 360)))
            func point(_ i: Int, _ r: CGFloat) -> CGPoint {
                let angle = start + (end - start) * Double(i) / Double(steps)
                return CGPoint(x: center.x + r * cos(angle), y: center.y + r * sin(angle))
            }
            if share > 0 {
                let outer = (0...steps).map { point($0, radius) }
                let inner = (0...steps).reversed().map { point($0, radius * 0.60) }
                marks.append(.path(outer + inner, color, filled: true))
            }
            start = end
            let x = 36 + width * 0.49
            let y = center.y - step * CGFloat(view.ids.count) / 2 + CGFloat(index) * step
            box(x, y + 4, 12, 12, color)
            label(row[0], x + 20, y, width * 0.51 - 174, 15)
            label(row[column], size.width - 182, y, 78, 14)
            label(String(format: "%.1f%%", share * 100), size.width - 102, y, 68, 14)
        }
        label("Total", center.x - 24, center.y - 23, 62, 15)
        let number = total.formatted()
        label(number, center.x - min(radius * 0.48, CGFloat(number.count * 6)), center.y, radius * 0.98, 20)
    }

    private mutating func box(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, _ color: String) {
        marks.append(.box(CGRect(x: x, y: y, width: w, height: h), color))
    }

    private mutating func label(_ text: String, _ x: CGFloat, _ y: CGFloat, _ width: CGFloat, _ font: Int, _ color: String = "182C45") {
        let limit = max(1, Int(width / (CGFloat(font) * 0.62)))
        let clean = text.components(separatedBy: .controlCharacters).joined(separator: " ")
        let display = clean.count > limit ? String(clean.prefix(limit - 1)) + "…" : clean
        marks.append(.label(display, CGRect(x: x, y: y, width: width, height: CGFloat(font + 6)), font, color))
    }

    public var svg: String {
        var xml = "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 \(size.width) \(size.height)\" width=\"\(size.width)\" height=\"\(size.height)\" font-family=\"monospace\" style=\"font-variant-numeric:tabular-nums\">"
        for mark in marks {
            switch mark {
            case let .path(points, color, filled):
                let coords = points.map { "\($0.x),\($0.y)" }.joined(separator: " ")
                if filled { xml += "<polygon points=\"\(coords)\" fill=\"#\(color)\"/>" }
                else { xml += "<polyline points=\"\(coords)\" stroke=\"#\(color)\" stroke-width=\"3\" fill=\"none\"/>" }
            case let .box(r, color):
                xml += "<rect x=\"\(r.minX)\" y=\"\(r.minY)\" width=\"\(r.width)\" height=\"\(r.height)\" fill=\"#\(color)\"/>"
            case let .label(text, r, font, color):
                let safe = text.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;")
                xml += "<svg x=\"\(r.minX)\" y=\"\(r.minY)\" width=\"\(r.width)\" height=\"\(r.height)\"><text y=\"\(font)\" font-size=\"\(font)\" fill=\"#\(color)\">\(safe)</text></svg>"
            }
        }
        return xml + "</svg>"
    }
}
