import AuraKit
import Charts
import SwiftUI

struct SurfaceChart: View {
    @Bindable var session: SurfaceSession
    @State private var hover: Int?
    @State private var pinned: Int?
    @Environment(\.colorScheme) private var scheme

    private var view: SurfaceProjection { session.projection }
    private var data: SurfaceData { view.data }
    private var range: Range<Int> { session.query.range ?? data.rows.indices }
    private var focus: Int? { (hover ?? pinned).flatMap { range.contains($0) ? $0 : nil } }

    private func color(_ index: Int) -> Color {
        let colors = scheme == .dark ? SurfaceSnapshot.brightPalette : SurfaceSnapshot.palette
        return Color(surfaceHex: colors[index % colors.count])
    }

    var body: some View {
        VStack(spacing: 10) {
            HStack {
                Picker("Graph style", selection: Binding(get: { view.format }, set: { session.query.format = $0 })) {
                    Text("Bar").tag(GraphFormat.bar)
                    Text("Line").tag(GraphFormat.line)
                    if view.canShowPie { Text("Pie").tag(GraphFormat.pie) }
                }.labelsHidden().pickerStyle(.segmented).fixedSize()
                Spacer(minLength: 4)
                if view.format != .pie {
                    Button("Zoom out", systemImage: "minus.magnifyingglass") { zoom(inward: false) }
                        .disabled(range.count == data.rows.count).help("Zoom out")
                    Button("Zoom in", systemImage: "plus.magnifyingglass") { zoom(inward: true) }
                        .disabled(range.count <= 1).help("Zoom in on the selected category")
                }
                Button("Reset", systemImage: "arrow.counterclockwise") {
                    session.query = .init()
                    pinned = nil
                    hover = nil
                }.help("Show the original chart and all values")
            }
            .labelStyle(.iconOnly).controlSize(.small)
            Divider()
            if view.format == .pie {
                pie
            } else {
                if data.header.count > 2 {
                    legend
                } else {
                    Label("Hover for values  ·  Click to pin", systemImage: "cursorarrow")
                        .foregroundStyle(.secondary).font(.callout)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                plot
                readout
            }
            navigation
        }
        .padding(.horizontal, 6).padding(.vertical, 4)
        .onChange(of: view.format) { hover = nil }
        .onChange(of: range) { hover = nil; pinned = nil }
    }

    private func zoom(inward: Bool) {
        let count = inward ? (range.count + 1) / 2 : min(data.rows.count, range.count * 2)
        let center = focus ?? (range.lowerBound + range.count / 2)
        let first = max(0, min(data.rows.count - count, center - count / 2))
        session.query.range = first..<(first + count)
    }

    private var navigation: some View {
        HStack {
            if range.count < data.rows.count {
                Button("Previous range", systemImage: "chevron.left") {
                    session.query.range = (range.lowerBound - 1)..<(range.upperBound - 1)
                }.disabled(range.lowerBound == 0)
            }
            Text(data.header[0]).lineLimit(1).help(data.header[0])
            Spacer()
            Text("\(range.lowerBound + 1)–\(range.upperBound) of \(data.rows.count)")
                .fixedSize()
            if range.count < data.rows.count {
                Button("Next range", systemImage: "chevron.right") {
                    session.query.range = (range.lowerBound + 1)..<(range.upperBound + 1)
                }.disabled(range.upperBound == data.rows.count)
            }
        }.font(.callout.monospacedDigit()).foregroundStyle(.secondary).labelStyle(.iconOnly).controlSize(.small)
    }

    private var legend: some View {
        HStack {
            ScrollView(.horizontal) {
                HStack(spacing: 8) {
                    ForEach(data.header.indices.dropFirst(), id: \.self) { c in
                        Button {
                            session.query.series = session.query.series == c ? nil : c
                        } label: {
                            HStack(spacing: 6) {
                                Circle().fill(color(c - 1)).frame(width: 10, height: 10)
                                Text(data.header[c]).lineLimit(1)
                            }
                            .padding(.horizontal, 9).padding(.vertical, 5)
                            .background(color(c - 1).opacity(view.columns.contains(c) ? 0.17 : 0.03), in: Capsule())
                        }.buttonStyle(.plain).disabled(data.header.count == 2)
                            .help("Isolate \(data.header[c]) or show all")
                    }
                }
                }.frame(height: 30)
            if data.header.count > 3 {
                Menu("Series", systemImage: "line.3.horizontal.decrease") {
                    Button("Show all") { session.query.series = nil }
                    ForEach(data.header.indices.dropFirst(), id: \.self) { c in
                        Button(data.header[c]) { session.query.series = c }
                    }
                }.labelStyle(.iconOnly).fixedSize()
            }
        }
    }

    private var plot: some View {
        Chart {
            ForEach(view.columns.dropFirst(), id: \.self) { c in
                ForEach(view.ids, id: \.self) { id in
                    marks(id, c)
                }
            }
            if let focus {
                RuleMark(x: .value("Category", data.rows[focus][0]))
                    .foregroundStyle(.secondary).lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 4]))
            }
        }
        .chartLegend(.hidden)
        .chartYScale(range: .plotDimension(startPadding: 8, endPadding: 21))
        .chartXAxis {
            AxisMarks { value in
                AxisValueLabel(collisionResolution: .greedy) {
                    Text(value.as(String.self) ?? "").font(.callout.monospacedDigit()).lineLimit(2)
                }
            }
        }
        .chartYAxis {
            AxisMarks(position: .leading, values: .automatic(desiredCount: 5)) { value in
                AxisGridLine(stroke: StrokeStyle(lineWidth: 1, dash: [3, 4])).foregroundStyle(.primary.opacity(0.2))
                AxisValueLabel {
                    if let n = value.as(Double.self) {
                        Text(n, format: .number.notation(.compactName)).font(.callout.monospacedDigit())
                    }
                }
            }
        }
        .chartOverlay { proxy in
            GeometryReader { geo in
                Color.clear.contentShape(Rectangle())
                    .onContinuousHover { phase in
                        if case let .active(point) = phase { hover = category(point, geo, proxy) }
                        else { hover = nil }
                    }
                    .onTapGesture { point in
                        let id = category(point, geo, proxy)
                        pinned = pinned == id ? nil : id
                    }
            }
        }
    }

    private func category(_ point: CGPoint, _ geo: GeometryProxy, _ proxy: ChartProxy) -> Int? {
        guard let anchor = proxy.plotFrame, geo[anchor].contains(point),
              let name = proxy.value(atX: point.x - geo[anchor].minX, as: String.self) else { return nil }
        return view.ids.first { data.rows[$0][0] == name }
    }

    @ChartContentBuilder private func marks(_ id: Int, _ c: Int) -> some ChartContent {
        let x = PlottableValue.value("Category", data.rows[id][0])
        let y = PlottableValue.value(data.header[c], Double(data.rows[id][c]) ?? 0)
        if view.format == .line {
            LineMark(x: x, y: y, series: .value("Series", data.header[c]))
                .foregroundStyle(color(c - 1)).lineStyle(StrokeStyle(lineWidth: 2.5, lineJoin: .round))
            PointMark(x: x, y: y).foregroundStyle(color(c - 1)).symbolSize(focus == id ? 100 : 36)
                .annotation(position: .top, spacing: 5) { valueLabel(id, c) }
        } else {
            BarMark(x: x, y: y, width: .ratio(0.72))
                .position(by: .value("Series", data.header[c]))
                .foregroundStyle(color(c - 1).gradient).cornerRadius(4)
                .opacity(focus == nil || focus == id ? 1 : 0.5)
                .annotation(position: .top, spacing: 4) { valueLabel(id, c) }
        }
    }

    @ViewBuilder private func valueLabel(_ id: Int, _ c: Int) -> some View {
        let value = data.rows[id][c]
        if view.columns.count == 2 && range.count <= 7 && value.count <= 5 {
            Text(value).font(.caption.bold().monospacedDigit())
        }
    }

    private var readout: some View {
        let id = focus ?? range.upperBound - 1
        let text = view.columns.dropFirst().map { "\(data.header[$0])  \(data.rows[id][$0])" }.joined(separator: "    ·    ")
        return HStack {
            Text(data.rows[id][0]).fontWeight(.semibold).lineLimit(1)
            Spacer(minLength: 6)
            Text(text).lineLimit(2).multilineTextAlignment(.trailing)
        }
        .font(.body.monospacedDigit()).padding(.horizontal, 10).frame(height: 49)
        .background(.primary.opacity(0.065), in: .rect(cornerRadius: 9))
        .help("\(data.rows[id][0])   \(text)\nHover for values. Click to pin.")
    }

    private var pie: some View {
        GeometryReader { geo in
            let vertical = geo.size.width < 460
            let layout = vertical ? AnyLayout(VStackLayout(spacing: 8)) : AnyLayout(HStackLayout(spacing: 18))
            let total = view.pieTotal
            let c = view.columns[1]
            layout {
                Chart(view.ids, id: \.self) { id in
                    SectorMark(angle: .value("Share", Double(data.rows[id][c]) ?? 0),
                               innerRadius: .ratio(0.60), outerRadius: .ratio(focus == id ? 1 : 0.95), angularInset: 1)
                        .cornerRadius(3).foregroundStyle(color(id))
                        .opacity(focus == nil || focus == id ? 1 : 0.52)
                        .accessibilityLabel(data.rows[id][0]).accessibilityValue(data.rows[id][c])
                }
                .chartLegend(.hidden)
                .overlay {
                    VStack(spacing: 2) {
                        Text(focus.map { data.rows[$0][0] } ?? "Total").foregroundStyle(.secondary)
                        Text(focus.map { data.rows[$0][c] } ?? total.formatted()).font(.title2.bold().monospacedDigit())
                    }.lineLimit(1).minimumScaleFactor(0.65)
                        .frame(width: min(geo.size.height, geo.size.width) * (vertical ? 0.28 : 0.48))
                        .allowsHitTesting(false)
                }
                .frame(width: vertical ? geo.size.width : geo.size.width * 0.44,
                       height: vertical ? geo.size.height * 0.45 : geo.size.height)
                .contentShape(Rectangle())
                .onContinuousHover { phase in
                    if case let .active(p) = phase {
                        let w = geo.size.width * (vertical ? 1 : 0.44), h = geo.size.height * (vertical ? 0.45 : 1)
                        let dx = p.x - w / 2, dy = p.y - h / 2
                        let radius = hypot(dx, dy) / (min(w, h) / 2)
                        let turn = (atan2(dx, -dy) / (2 * .pi) + 1).truncatingRemainder(dividingBy: 1)
                        var sum = 0.0
                        hover = (0.6...1).contains(radius) ? view.ids.first {
                            sum += Double(data.rows[$0][c]) ?? 0
                            return sum / total > turn
                        } : nil
                    } else { hover = nil }
                }
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(view.ids, id: \.self) { id in
                            Button {
                                pinned = pinned == id ? nil : id
                            } label: {
                                HStack {
                                    Circle().fill(color(id)).frame(width: 11, height: 11)
                                    Text(data.rows[id][0]).lineLimit(2)
                                    Spacer()
                                    Text(data.rows[id][c]).bold()
                                    Text((Double(data.rows[id][c]) ?? 0) / total, format: .percent.precision(.fractionLength(1)))
                                        .foregroundStyle(.secondary).frame(width: 64, alignment: .trailing)
                                }.padding(.horizontal, 7).padding(.vertical, vertical ? 3 : 7)
                                    .background(color(id).opacity(focus == id ? 0.2 : 0), in: .rect(cornerRadius: 7))
                            }.buttonStyle(.plain).help(data.rows[id][0])
                            Divider()
                        }
                    }
                }
            }
        }.font(.body.monospacedDigit())
    }
}
