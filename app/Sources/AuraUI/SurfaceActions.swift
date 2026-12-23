import AuraKit
import SwiftUI
import UniformTypeIdentifiers

private extension NSColor {
    convenience init(surfaceHex hex: String) {
        let rgb = Int(hex, radix: 16) ?? 0
        self.init(srgbRed: CGFloat(rgb >> 16) / 255, green: CGFloat((rgb >> 8) & 255) / 255,
                  blue: CGFloat(rgb & 255) / 255, alpha: 1)
    }
}

extension Color {
    init(surfaceHex hex: String) { self.init(nsColor: NSColor(surfaceHex: hex)) }
}

extension SurfaceSnapshot {
    @MainActor func png(scale: Int) -> Data? {
        guard (1...3).contains(scale),
              let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width) * scale,
                  pixelsHigh: Int(size.height) * scale, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                  isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 32),
              let context = NSGraphicsContext(bitmapImageRep: bitmap) else { return nil }
        NSGraphicsContext.saveGraphicsState()
        defer { NSGraphicsContext.restoreGraphicsState() }
        NSGraphicsContext.current = context
        context.cgContext.scaleBy(x: CGFloat(scale), y: CGFloat(scale))
        for mark in marks {
            switch mark {
            case let .path(points, color, filled):
                let path = NSBezierPath()
                for (index, point) in points.enumerated() {
                    let p = CGPoint(x: point.x, y: size.height - point.y)
                    if index == 0 { path.move(to: p) } else { path.line(to: p) }
                }
                NSColor(surfaceHex: color).set()
                if filled { path.close(); path.fill() }
                else { path.lineWidth = 3; path.stroke() }
            case let .box(rect, color):
                NSColor(surfaceHex: color).setFill()
                rect.offsetBy(dx: 0, dy: size.height - rect.maxY - rect.minY).fill()
            case let .label(text, rect, font, color):
                let frame = CGRect(x: rect.minX, y: size.height - rect.maxY, width: rect.width, height: rect.height)
                (text as NSString).draw(in: frame, withAttributes: [
                    .font: NSFont.monospacedSystemFont(ofSize: CGFloat(font), weight: .regular),
                    .foregroundColor: NSColor(surfaceHex: color)
                ])
            }
        }
        context.flushGraphics()
        return bitmap.representation(using: .png, properties: [:])
    }
}

@MainActor enum SurfaceClipboard {
    static func write(_ png: Data?, text: String?, to board: NSPasteboard = .general) -> String {
        if let png {
            let item = NSPasteboardItem()
            if let text { item.setString(text, forType: .string) }
            if item.setData(png, forType: .png) {
                board.clearContents()
                if board.writeObjects([item]) { return text == nil ? "Image copied" : "Image and text copied" }
            }
        }
        if let text {
            board.clearContents()
            if board.setString(text, forType: .string) { return "Text copied" }
        }
        return "Copy failed"
    }
}

struct SurfaceActions: View {
    let session: SurfaceSession
    let detached: Bool
    @State private var composing = false
    @State private var notice = ""
    private var view: SurfaceProjection { session.projection }
    private var snapshot: SurfaceSnapshot { SurfaceSnapshot(view) }

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack {
                Menu("Copy", systemImage: "doc.on.doc") { copy }
                Menu("Save", systemImage: "square.and.arrow.down") { save }
                common
            }.fixedSize()
            Menu("Actions", systemImage: "ellipsis.circle") {
                Menu("Copy") { copy }
                Menu("Save") { save }
                common
            }.labelStyle(.iconOnly).fixedSize()
        }
        .sheet(isPresented: $composing) { ShareComposer(view: view) }
        .overlay(alignment: .topTrailing) {
            if !notice.isEmpty {
                Text(notice).font(.caption.monospacedDigit()).fixedSize().padding(8)
                    .background(.background, in: Capsule()).shadow(radius: 3).offset(y: 28)
                    .allowsHitTesting(false)
                    .task(id: notice) {
                        try? await Task.sleep(for: .seconds(2))
                        if !Task.isCancelled { notice = "" }
                    }
            }
        }.zIndex(2)
    }

    @ViewBuilder private var common: some View {
        Button("Share", systemImage: "square.and.arrow.up") { composing = true }
        if detached || session.window != nil {
            Button("Re-dock", systemImage: "rectangle.compress.vertical") { session.window?.close() }
        } else {
            Button("Pop out", systemImage: "macwindow.on.rectangle") { session.detach() }
        }
    }

    @ViewBuilder private var copy: some View {
        if view.data.isChart {
            Button("PNG · 2×") { notice = SurfaceClipboard.write(snapshot.png(scale: 2), text: nil) }
            Button("PNG with summary") {
                let text = "\(view.header.dropFirst().joined(separator: ", ")) by \(view.header[0])\n" + view.export(.tsv)
                notice = SurfaceClipboard.write(snapshot.png(scale: 2), text: text)
            }
        } else {
            Button("Tab-separated values") { copyTable(.tsv) }
            Button("Markdown") { copyTable(.markdown) }
        }
    }

    private func copyTable(_ format: SurfaceProjection.Format) {
        let result = SurfaceClipboard.write(nil, text: view.export(format))
        notice = result == "Text copied" ? "Copied \(view.countLabel)" : result
    }

    @ViewBuilder private var save: some View {
        if view.data.isChart {
            Button("PNG · 2×") { write(snapshot.png(scale: 2), .png) }
            Button("PNG · 3×") { write(snapshot.png(scale: 3), .png) }
            Button("SVG") { write(Data(snapshot.svg.utf8), .svg) }
        } else {
            Button("CSV") { write(Data(view.export(.csv).utf8), .commaSeparatedText) }
            Button("JSON") { write(Data(view.export(.json).utf8), .json) }
        }
    }

    private func write(_ bytes: Data?, _ type: UTType) {
        guard let bytes else { notice = "Image rendering failed"; return }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [type]
        panel.nameFieldStringValue = view.data.isChart ? "Chart" : "Table"
        panel.begin { response in
            guard response == .OK, let url = panel.url else { return }
            do { try bytes.write(to: url, options: .atomic); notice = "Saved" }
            catch { notice = "Couldn’t save file" }
        }
    }
}

private struct ShareComposer: View {
    let view: SurfaceProjection
    @Environment(\.dismiss) private var dismiss
    @State private var aspect: SurfaceSnapshot.Aspect = .wide
    @State private var watermark = false
    @State private var metadata = false
    @State private var caption = ""
    @State private var notice = ""

    var body: some View {
        let snapshot = SurfaceSnapshot(view, aspect: aspect, watermark: watermark, metadata: metadata)
        VStack(alignment: .leading, spacing: 14) {
            Text("Share \(view.data.isChart ? "chart" : "table")").font(.title2.bold())
            Picker("Format", selection: $aspect) {
                ForEach(SurfaceSnapshot.Aspect.allCases, id: \.self) { Text($0.rawValue).tag($0) }
            }.pickerStyle(.segmented)
            Group {
                if let bytes = snapshot.png(scale: 1), let image = NSImage(data: bytes) {
                    Image(nsImage: image).resizable().scaledToFit()
                } else { Text("Preview unavailable") }
            }.frame(width: 480, height: 310).background(.quaternary, in: .rect(cornerRadius: 8))
            HStack {
                Toggle("Aura watermark", isOn: $watermark)
                Toggle("Data counts", isOn: $metadata)
            }
            TextField("Add a caption", text: $caption, axis: .vertical).lineLimit(2...4)
            HStack {
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
                Spacer()
                Text(notice).font(.caption)
                Button("Copy image") {
                    notice = SurfaceClipboard.write(snapshot.png(scale: 2), text: caption.isEmpty ? nil : caption)
                }
                ShareButton(snapshot: snapshot, caption: caption, notice: $notice).fixedSize()
            }
        }.padding(22).frame(width: 524)
    }
}

private struct ShareButton: NSViewRepresentable {
    let snapshot: SurfaceSnapshot
    let caption: String
    @Binding var notice: String

    func makeCoordinator() -> Coordinator { Coordinator() }
    func makeNSView(context: Context) -> NSButton {
        NSButton(title: "Share…", target: context.coordinator, action: #selector(Coordinator.share(_:)))
    }
    func updateNSView(_ nsView: NSButton, context: Context) {
        let coordinator = context.coordinator
        coordinator.action = { [weak coordinator] button in
            let bytes = snapshot.png(scale: 2)
            guard let bytes, let image = NSImage(data: bytes) else { notice = "Image unavailable"; return }
            var items: [Any] = [image]
            if !caption.isEmpty { items.append(caption) }
            let picker = NSSharingServicePicker(items: items)
            coordinator?.fallback = {
                notice = SurfaceClipboard.write(bytes, text: caption.isEmpty ? nil : caption)
            }
            picker.delegate = coordinator
            picker.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        }
    }
    @MainActor final class Coordinator: NSObject, NSSharingServicePickerDelegate {
        var fallback: (() -> Void)?
        nonisolated func sharingServicePicker(_ picker: NSSharingServicePicker, sharingServicesForItems items: [Any],
                                  proposedSharingServices services: [NSSharingService]) -> [NSSharingService] {
            let unavailable = services.isEmpty
            Task { @MainActor in
                if unavailable { fallback?() }
                fallback = nil
            }
            return services
        }

        var action: ((NSButton) -> Void)?
        @objc func share(_ sender: NSButton) { action?(sender) }
    }
}
