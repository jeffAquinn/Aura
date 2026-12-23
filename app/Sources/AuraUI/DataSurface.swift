import AuraKit
import Charts
import SwiftUI

struct SurfaceInput: Equatable {
    let data: SurfaceData
    var chat = ChatTextStyle.standard
    var header: [AttributedString] = []
    var rows: [[AttributedString]] = []

    init(data: SurfaceData) {
        self.data = data
        if !data.isChart {
            header = data.header.map { AttributedString($0) }
            rows = data.rows.map { $0.map { AttributedString($0) } }
        }
    }

    init(header: [AttributedString], rows: [[AttributedString]], chat: ChatTextStyle = .standard) {
        self.chat = chat
        let count = max(header.count, rows.map(\.count).max() ?? 0)
        self.header = header + Array(repeating: AttributedString(""), count: count - header.count)
        self.rows = rows
        data = SurfaceData(self.header.map { String($0.characters) }, rows.map { $0.map { String($0.characters) } })
    }

    var compact: Bool {
        data.header.count <= 2 && data.header.allSatisfy { $0.count <= 12 }
            && data.rows.prefix(6).allSatisfy { $0.allSatisfy { $0.count <= 16 } }
    }

    var height: CGFloat {
        if data.isChart { return 284 }
        if compact { return 82 + CGFloat(min(8, max(1, data.rows.count))) * 34 }
        return 132 + CGFloat(min(5, max(2, data.rows.count))) * 60
    }
}

@MainActor @Observable
final class SurfaceSession: NSObject, NSWindowDelegate {
    private(set) var input: SurfaceInput
    var query = SurfaceQuery() {
        didSet { projection = input.data.project(query) }
    }
    private(set) var widths: [CGFloat]
    private(set) var projection: SurfaceProjection
    var selected = Set<Int>()
    private(set) var window: NSWindow?

    init(_ input: SurfaceInput) {
        self.input = input
        widths = SurfaceTableLayout.measure(input)
        projection = input.data.project(.init())
    }

    func update(_ next: SurfaceInput) {
        guard input != next else { return }
        let reset = input.data.header != next.data.header || input.data.isChart != next.data.isChart
        widths = SurfaceTableLayout.measure(next)
        input = next
        selected = reset ? [] : selected.filter { next.data.rows.indices.contains($0) }
        var nextQuery = reset ? SurfaceQuery() : query
        if let range = nextQuery.range, range.upperBound > next.data.rows.count { nextQuery.range = nil }
        query = nextQuery
    }

    private var frameKey = ""

    func detach(boundsKey: String = "Aura.DataSurface") {
        if let window { window.makeKeyAndOrderFront(nil); return }
        let panel = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 860, height: 540),
                             styleMask: [.titled, .resizable, .closable, .miniaturizable], backing: .buffered, defer: false)
        panel.isReleasedWhenClosed = false
        panel.title = input.data.isChart ? "Aura Chart" : "Aura Table"
        panel.contentView = NSHostingView(rootView: SurfaceBody(session: self, detached: true))
        panel.minSize = NSSize(width: 420, height: 350)
        panel.center()
        frameKey = boundsKey
        panel.setFrameUsingName(boundsKey)
        panel.delegate = self
        window = panel
        panel.makeKeyAndOrderFront(nil)
    }

    func windowWillClose(_ notification: Notification) {
        guard let panel = notification.object as? NSWindow, panel === window else { return }
        panel.saveFrame(usingName: frameKey)
        panel.delegate = nil
        panel.contentView = nil
        window = nil
    }
}

struct DataSurface: View {
    let input: SurfaceInput
    @State private var session: SurfaceSession?

    var body: some View {
        Group {
            if let session {
                SurfaceBody(session: session, detached: false)
            } else {
                VStack(spacing: 10) {
                    Capsule().frame(width: 124, height: 14).frame(maxWidth: .infinity, alignment: .leading)
                    ForEach(0..<(input.data.isChart ? 1 : min(9, input.data.rows.count + 1)), id: \.self) { _ in
                        RoundedRectangle(cornerRadius: 5)
                    }
                }
                .foregroundStyle(.quaternary).padding(10).accessibilityLabel("Loading data")
            }
        }
        .frame(height: input.height)
        .task(id: input) {
            if let session { session.update(input) }
            else { session = SurfaceSession(input) }
        }
    }
}

struct SurfaceBody: View {
    @Bindable var session: SurfaceSession
    let detached: Bool

    var body: some View {
        VStack(spacing: 6) {
            HStack {
                if session.input.data.isChart {
                    Label("Chart", systemImage: "chart.bar.fill").fontWeight(.semibold)
                    Spacer()
                } else {
                    TextField("Search rows", text: $session.query.search)
                        .frame(minWidth: 72)
                        .textFieldStyle(.roundedBorder)
                    if !session.query.search.isEmpty {
                        Button("Clear", systemImage: "xmark.circle.fill") { session.query.search = "" }
                            .labelStyle(.iconOnly)
                    }
                    columns
                }
                SurfaceActions(session: session, detached: detached)
            }
            .controlSize(.small).zIndex(1)
            if session.input.data.isChart { SurfaceChart(session: session) }
            else { SurfaceTable(session: session) }
        }
        .font(.system(size: 13)).monospacedDigit()
        .foregroundStyle(.primary)
        .padding(8)
        .background(Color(nsColor: .textBackgroundColor), in: .rect(cornerRadius: 12))
        .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(.quaternary) }
    }

    private var columns: some View {
        Menu {
            ForEach(session.input.data.header.indices, id: \.self) { c in
                Toggle(session.input.data.header[c], isOn: Binding {
                    !session.query.hidden.contains(c)
                } set: { visible in
                    var q = session.query
                    if visible { q.hidden.remove(c) }
                    else {
                        q.hidden.insert(c)
                        q.sort.removeAll { $0.column == c }
                    }
                    session.query = q
                }).disabled(session.projection.columns == [c])
            }
            Divider()
            Button("Reset table") { session.query = .init(); session.selected.removeAll() }
        } label: { Label("Columns", systemImage: "rectangle.split.3x1") }
        .labelStyle(.iconOnly).fixedSize().help("Visible columns and reset")
    }
}

/// Measure a bounded sample once per input. Later, longer cells wrap in the same column.
struct SurfaceTableLayout {
    let widths: [CGFloat]
    let edges: [CGFloat]
    let total: CGFloat

    static func measure(_ input: SurfaceInput) -> [CGFloat] {
        guard !input.data.isChart else { return [] }
        let font = input.chat.style.nsFont(size: (input.chat.size * 0.92).rounded())
        func width(_ text: String) -> CGFloat {
            (String(text.prefix(64)) as NSString).size(withAttributes: [.font: font]).width.rounded(.up)
        }
        return input.data.header.indices.map { c in
            let title = width(input.data.header[c]) * 1.1 + 52
            var preferred = max(108, title)
            for row in input.data.rows.prefix(32) {
                if preferred >= 292 { break }
                preferred = max(preferred, width(row[c]) + 30)
            }
            return min(292, preferred)
        }
    }

    init(preferred: [CGFloat], columns: [Int], viewport: CGFloat) {
        let base = columns.map { preferred[$0] }
        let spare = max(0, viewport - 38 - base.reduce(0, +))
        let extra = spare / CGFloat(max(1, base.count))
        widths = base.map { $0 + extra }
        var positions: [CGFloat] = [38]
        for width in widths { positions.append((positions.last ?? 0) + width) }
        edges = Array(positions.dropLast())
        total = positions.last ?? 38
    }

    func step(from x: CGFloat, right: Bool, viewport: CGFloat) -> CGFloat {
        let end = max(0, total - viewport)
        let page = max(1, viewport - 36)
        if right {
            return min(end, x + page, edges.dropFirst().first { $0 > x + 1 } ?? end)
        }
        return max(0, x - page, edges.dropFirst().last { $0 < x - 1 } ?? 0)
    }
}

private struct TableGrid: View {
    let edges: [CGFloat]
    var body: some View {
        Canvas { context, size in
            var path = Path()
            for edge in edges {
                path.move(to: CGPoint(x: edge, y: 0))
                path.addLine(to: CGPoint(x: edge, y: size.height))
            }
            path.move(to: CGPoint(x: 0, y: size.height - 0.5))
            path.addLine(to: CGPoint(x: size.width, y: size.height - 0.5))
            context.stroke(path, with: .color(.primary.opacity(0.21)), lineWidth: 1)
        }.allowsHitTesting(false)
    }
}

/// Move the table clip view directly. An animated single-axis ScrollPosition
/// update in a two-axis scroll view can send a non-finite origin to AppKit.
@MainActor final class TableScroller {
    weak var marker: NSView?

    func move(to x: CGFloat, resetVertical: Bool = false) {
        guard x.isFinite, let scroll = marker?.enclosingScrollView,
              let document = scroll.documentView else { return }
        let clip = scroll.contentView
        let y = resetVertical ? 0 : clip.bounds.minY
        let limit = document.bounds.width - clip.bounds.width
        guard limit.isFinite, y.isFinite else { return }
        clip.setBoundsOrigin(NSPoint(x: max(0, min(x, limit)), y: y))
        scroll.reflectScrolledClipView(clip)
    }
}

struct TableScrollMarker: NSViewRepresentable {
    final class Marker: NSView {
        let scroller: TableScroller
        init(_ scroller: TableScroller) {
            self.scroller = scroller
            super.init(frame: .zero)
        }
        required init?(coder: NSCoder) { nil }
    }
    let scroller: TableScroller
    func makeNSView(context: Context) -> NSView {
        let marker = Marker(scroller)
        scroller.marker = marker
        return marker
    }
    func updateNSView(_ nsView: NSView, context: Context) {}
}

private struct SurfaceTable: View {
    @State private var expanded: Cell?
    @State private var scroller = TableScroller()
    @State private var offset: CGFloat = 0
    private struct Cell: Hashable {
        let row: Int
        let column: Int
    }
    @Bindable var session: SurfaceSession
    private var view: SurfaceProjection { session.projection }

    var body: some View {
        GeometryReader { geo in
            let viewport = geo.size.width
            let layout = SurfaceTableLayout(preferred: session.widths, columns: view.columns, viewport: viewport)
            let end = max(0, layout.total - viewport)
            VStack(spacing: 4) {
                ScrollView([.vertical, .horizontal]) {
                    LazyVStack(spacing: 0, pinnedViews: [.sectionHeaders]) {
                        Section {
                            if view.ids.isEmpty {
                                Text("No matching rows").padding(10).frame(width: viewport)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                            ForEach(view.ids.enumerated(), id: \.element) { index, id in
                                row(id, layout)
                                    .background(session.selected.contains(id) ? Color.accentColor.opacity(0.20)
                                                : Color.primary.opacity(index.isMultiple(of: 2) ? 0 : 0.06))
                            }
                        } header: {
                            header(layout)
                        }
                    }
                    .frame(width: layout.total)
                    .background { TableScrollMarker(scroller: scroller).allowsHitTesting(false) }
                }
                .scrollIndicators(.hidden, axes: .horizontal)
                .scrollIndicators(.visible, axes: .vertical)
                .onScrollGeometryChange(for: CGFloat.self) { $0.contentOffset.x } action: { _, x in
                    if x.isFinite { offset = max(0, min(end, x)) }
                }
                .onChange(of: end) { _, limit in
                    if offset > limit { scroller.move(to: limit) }
                }
                .onChange(of: session.query.search) { scroller.move(to: 0, resetVertical: true) }
                .onChange(of: view.columns) { scroller.move(to: 0) }
                .overlay { Rectangle().strokeBorder(.primary.opacity(0.2)).allowsHitTesting(false) }
                if end > 0.5 {
                    HStack(spacing: 10) {
                        Button("Scroll left", systemImage: "chevron.left") {
                            scroller.move(to: layout.step(from: offset, right: false, viewport: viewport))
                        }.disabled(offset < 0.5).help("Scroll to the previous column")
                        Slider(value: Binding(get: { min(offset, end) }, set: { scroller.move(to: $0) }),
                               in: 0...end) { Text("Horizontal scroll") }.labelsHidden()
                        Button("Scroll right", systemImage: "chevron.right") {
                            scroller.move(to: layout.step(from: offset, right: true, viewport: viewport))
                        }.disabled(offset >= end - 0.5).help("Scroll to the next column")
                    }.labelStyle(.iconOnly).controlSize(.small).frame(height: 24)
                }
            }
        }
        .font(session.input.chat.font(0.92).monospacedDigit())
    }

    private func row(_ id: Int, _ layout: SurfaceTableLayout) -> some View {
        HStack(alignment: .top, spacing: 0) {
            Toggle("Select row \(id + 1)", isOn: Binding {
                session.selected.contains(id)
            } set: { value in
                if value { session.selected.insert(id) } else { session.selected.remove(id) }
            }).toggleStyle(.checkbox).labelsHidden().frame(width: 38, height: 24)
            ForEach(view.columns.enumerated(), id: \.element) { i, c in
                let raw = view.data.rows[id][c]
                cell(id, c)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 12)
                    .frame(width: layout.widths[i], alignment: Double(raw) == nil ? .leading : .trailing)
                    .help(raw)
                    .contentShape(Rectangle())
                    .onTapGesture(count: 2) { expanded = Cell(row: id, column: c) }
                    .popover(isPresented: Binding {
                        expanded == Cell(row: id, column: c)
                    } set: { if !$0 { expanded = nil } }) {
                        ScrollView {
                            Text(raw).textSelection(.enabled).monospacedDigit()
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }.frame(width: 300, height: 120).padding()
                    }
            }
        }
        .padding(.vertical, session.input.compact ? 5 : 10)
        .overlay { TableGrid(edges: layout.edges) }
    }

    private func header(_ layout: SurfaceTableLayout) -> some View {
        HStack(spacing: 0) {
            if session.selected.isEmpty {
                Button("Select matching rows", systemImage: "square") { session.selected = Set(view.ids) }
                    .labelStyle(.iconOnly).buttonStyle(.plain).frame(width: 38)
                    .disabled(view.ids.isEmpty).help("Select matching rows")
            } else {
                Button("Clear selection", systemImage: "xmark.circle.fill") { session.selected.removeAll() }
                    .labelStyle(.iconOnly).buttonStyle(.plain).frame(width: 38)
                    .help("Clear \(session.selected.count) selected rows")
            }
            ForEach(view.columns.enumerated(), id: \.element) { i, c in
                Button { session.query.cycle(c) } label: {
                    HStack(spacing: 4) {
                        Text(styledMarkdown(session.input.header[c], session.input.chat))
                            .fontWeight(.semibold).multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                        if let priority = session.query.sort.firstIndex(where: { $0.column == c }) {
                            Text((session.query.sort[priority].descending ? "↓" : "↑") + "\(priority+1)").foregroundStyle(.tint)
                        } else { Image(systemName: "chevron.up.chevron.down").font(.caption).foregroundStyle(.secondary) }
                    }.padding(.horizontal, 12).frame(width: layout.widths[i], alignment: .leading).contentShape(Rectangle())
                }
                .buttonStyle(.plain).help("\(view.data.header[c]) · Click to add sort, reverse, then remove")
            }
        }
        .padding(.vertical, session.input.compact ? 5 : 11)
        .background(Color.primary.opacity(0.1).background(Color(nsColor: .textBackgroundColor)))
        .overlay { TableGrid(edges: layout.edges) }
    }

    @ViewBuilder private func cell(_ id: Int, _ c: Int) -> some View {
        let raw = view.data.rows[id][c]
        let value = session.input.rows[id].indices.contains(c) ? session.input.rows[id][c] : AttributedString(raw)
        let styled = styledMarkdown(value, session.input.chat)
        let status = raw.lowercased()
        if ["done","passed","active","failed","blocked","pending"].contains(status) {
            let color: Color = ["failed","blocked"].contains(status) ? .red : status == "pending" ? .orange : .green
            Text(styled).padding(.horizontal, 8).padding(.vertical, 3).background(color.opacity(0.18), in: Capsule())
        } else if let values = Self.trend(raw) {
            HStack {
                Canvas { context, size in
                    let scale = values.map(abs).max() ?? 1
                    let points = values.map { $0 / (scale == 0 ? 1 : scale) }
                    let low = points.min() ?? 0, high = points.max() ?? 1
                    var path = Path()
                    for (i, n) in points.enumerated() {
                        let y = high == low ? 0.5 : (high - n) / (high - low)
                        let p = CGPoint(x: size.width * Double(i) / Double(points.count - 1), y: size.height * y)
                        if i == 0 { path.move(to: p) } else { path.addLine(to: p) }
                    }
                    context.stroke(path, with: .color(.accentColor), lineWidth: 2)
                }.frame(width: 48, height: 18)
                Text(values.last ?? 0, format: .number)
            }.accessibilityElement(children: .ignore).accessibilityLabel(raw)
        } else { Text(styled).lineLimit(nil).lineSpacing(2) }
    }

    static func trend(_ raw: String) -> [Double]? {
        guard raw.hasPrefix("["), raw.hasSuffix("]"), raw.count < 1024 else { return nil }
        let parts = raw.dropFirst().dropLast().split(separator: ",", omittingEmptySubsequences: false)
        let values = parts.compactMap { Double($0.trimmingCharacters(in: .whitespaces)) }
        return values.count >= 3 && values.count == parts.count && values.allSatisfy(\.isFinite) ? values : nil
    }
}

private struct SurfaceChart: View {
    @Bindable var session: SurfaceSession
    @State private var hover: String?
    private var view: SurfaceProjection { session.projection }
    private var data: SurfaceData { view.data }
    private var range: Range<Int> { session.query.range ?? data.rows.indices }

    var body: some View {
        HStack {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack {
                    ForEach(data.header.indices.dropFirst(), id: \.self) { c in
                        Button {
                            session.query.series = session.query.series == c ? nil : c
                        } label: {
                            HStack(spacing: 4) {
                                Circle().fill(Color(surfaceHex: SurfaceSnapshot.palette[c-1])).frame(width: 9)
                                Text(data.header[c]).lineLimit(1)
                            }.opacity(view.columns.contains(c) ? 1 : 0.55)
                        }.buttonStyle(.plain).help("Isolate \(data.header[c]) or show all series")
                    }
                }
            }
            Button("Previous", systemImage: "chevron.left") {
                session.query.range = (range.lowerBound-1)..<(range.upperBound-1)
            }.disabled(range.lowerBound == 0)
            Button("Zoom in", systemImage: "plus.magnifyingglass") {
                session.query.range = range.lowerBound..<(range.lowerBound + (range.count+1)/2)
            }.disabled(range.count < 2)
            Button("Next", systemImage: "chevron.right") {
                session.query.range = (range.lowerBound+1)..<(range.upperBound+1)
            }.disabled(range.upperBound == data.rows.count)
            Button("Reset", systemImage: "arrow.counterclockwise") { session.query = .init() }
        }.labelStyle(.iconOnly).controlSize(.small).frame(height: 24)
        Chart {
            ForEach(view.ids, id: \.self) { id in
                ForEach(view.columns.dropFirst(), id: \.self) { c in
                    BarMark(x: .value(data.header[0], data.rows[id][0]),
                            y: .value(data.header[c], Double(data.rows[id][c]) ?? 0))
                        .position(by: .value("Series", data.header[c]))
                        .foregroundStyle(Color(surfaceHex: SurfaceSnapshot.palette[c-1]))
                        .opacity(hover == nil || hover == data.rows[id][0] ? 1 : 0.6)
                }
            }
        }
        .chartXAxisLabel(data.header[0])
        .chartXAxis {
            AxisMarks { value in
                AxisValueLabel { Text(value.as(String.self) ?? "").font(.caption.monospacedDigit()).lineLimit(1) }
            }
        }
        .chartYAxis {
            AxisMarks { value in
                AxisGridLine()
                AxisValueLabel {
                    if let n = value.as(Double.self) { Text(n, format: .number.notation(.compactName)).font(.caption.monospacedDigit()) }
                }
            }
        }
        .chartOverlay { proxy in
            GeometryReader { geo in
                Color.clear.contentShape(Rectangle()).onContinuousHover { phase in
                    if case let .active(point) = phase, let frame = proxy.plotFrame, geo[frame].contains(point) {
                        hover = proxy.value(atX: point.x - geo[frame].minX, as: String.self)
                    } else { hover = nil }
                }
            }
        }
        .onChange(of: range) { hover = nil }
        let detail = view.ids.first(where: { data.rows[$0][0] == hover }).map { id in
            view.columns.map { "\(data.header[$0]) \(data.rows[id][$0])" }.joined(separator: "   ·   ")
        } ?? "\(range.lowerBound + 1)–\(range.upperBound) of \(data.rows.count)   ·   Hover for values"
        Text(detail).font(.caption.monospacedDigit()).lineLimit(1).help(detail)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}
