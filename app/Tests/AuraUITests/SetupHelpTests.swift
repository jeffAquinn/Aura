import AuraKit
import SwiftUI
import Testing
@testable import AuraUI

final class SetupSpy: AuraTransport, @unchecked Sendable {
    let state: String
    private let lock = NSLock()
    private var log: [String] = []
    var calls: [String] { lock.withLock { log } }
    init(_ state: String) { self.state = state }
    private func record(_ call: String) { lock.withLock { log.append(call) } }

    func health() async throws -> Health {
        record("health")
        let json = """
        {"status":"ok","model":"demo","searchMode":"none","vault":"","busy":false,"awaitingApproval":false,
         "runtimeHealth":{"state":"\(state)","provider":"demo","model":"demo","detail":"test"}}
        """
        return try JSONDecoder().decode(Health.self, from: Data(json.utf8))
    }

    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> {
        record("chat")
        return AsyncThrowingStream { $0.finish() }
    }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> {
        record("approval")
        return AsyncThrowingStream { $0.finish() }
    }
    func secrets() async throws -> [SecretInfo] { record("keys"); return [] }
    func setSecret(_ name: String, value: String) async throws -> SecretInfo {
        record("key write")
        throw URLError(.unsupportedURL)
    }
    func updateModels(_ update: ModelRoutingUpdate) async throws -> ModelCatalog {
        record("model write")
        throw URLError(.unsupportedURL)
    }
    func newConversation() async throws { record("new") }
    func warmup() async throws { record("warmup") }
}

@MainActor
struct SetupHelpTests {
    @Test func guideUsesOnlyExistingStatus() async throws {
        let pages = SetupPage.load(SnapshotTests.repo.appending(path: "contract/creation/setup_help.json"))
        #expect(Set(pages.keys) == Set(SetupStatus.allCases.map(\.rawValue)))
        for (state, expected) in ["loaded": SetupStatus.ready, "unavailable": .missing,
                                  "idle": .idle, "loading": .loading, "unknown": .unknown, "future": .unknown] {
            let spy = SetupSpy(state)
            let store = ChatStore(items: [])
            store.transport = spy
            defer { store.transport = nil }
            // Attaching starts the store's normal health poll. Wait for that snapshot.
            for _ in 0..<100 where store.health == nil {
                try await Task.sleep(for: .milliseconds(10))
            }
            try #require(store.health != nil)
            let status = SetupStatus.current(store)
            #expect(status == expected)
            let guide = SetupHelp(status: status, pages: pages)
            #expect(guide.page?.steps.isEmpty == false)
            let image = try #require(ImageRenderer(content: guide.background(.background)).cgImage)
            if let path = ProcessInfo.processInfo.environment["AURA_SNAPSHOT_DIR"] {
                let data = try #require(NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]))
                try data.write(to: URL(fileURLWithPath: path).appending(path: "setup-\(state).png"))
            }
            #expect(image.width > 0 && image.height > 0)
            #expect(spy.calls == ["health"])
            #expect(store.items.isEmpty)
        }
    }

    @Test func missingResourceAndDisconnectedStartup() {
        #expect(SetupPage.load(nil).isEmpty)
        #expect(SetupStatus.current(ChatStore(items: [], connection: .offline("test"))) == .offline)
        #expect(SetupStatus.current(ChatStore(items: [], connection: .starting)) == .loading)
        #expect(SetupStatus.current(ChatStore(items: [])) == .unknown)
        #expect(SetupStatus.current(ChatStore(items: [], phase: .waking)) == .loading)
    }
}
