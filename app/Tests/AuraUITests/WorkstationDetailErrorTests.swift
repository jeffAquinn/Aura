import Foundation
@testable import AuraKit
import Testing
@testable import AuraUI

/// Aura's condition (2026-12-13), and the code review of its fix: an agent card rejected on a full
/// drive closes, and the Workstation's own window says the rejection took effect.
private final class FullDriveTransport: AuraTransport, @unchecked Sendable {
    static let text = "The rejection took effect: scout wasn't installed. Its audit entry couldn't be saved (No space left on device); free some disk space."
    var taskList = [TaskInfo(id: "a1", skill: "scout", kind: "agent", stage: "awaiting", message: "")]
    func chat(_ text: String) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func approve(_ approvals: [Bool]) -> AsyncThrowingStream<AuraEvent, Error> { AsyncThrowingStream { $0.finish() } }
    func newConversation() async throws {}
    func warmup() async throws {}
    func health() async throws -> Health { throw URLError(.notConnectedToInternet) }
    var failRefresh = false
    func tasks() async throws -> [TaskInfo] {
        if failRefresh { throw URLError(.cannotConnectToHost) }
        return taskList
    }
    func task(_ id: String) async throws -> TaskInfo { taskList.first { $0.id == id }! }
    func decide(_ id: String, approve: Bool) async throws -> TaskInfo {
        taskList = taskList.map { TaskInfo(id: $0.id, skill: $0.skill, kind: $0.kind, stage: "rejected", message: "") }
        throw AuraClientError.http(status: 507, message: Self.text)
    }
}

@MainActor
struct WorkstationDetailErrorTests {
    @Test func theWorkstationSaysAnUnrecordedRejectTookEffect() async {
        let transport = FullDriveTransport()
        let store = WorkshopStore { transport }
        await store.refresh()
        #expect(WorkstationView.detailErrors(for: store).isEmpty && WorkshopView.detailNotice(for: store) == nil)
        store.selectedTaskID = "a1"
        for _ in 0..<10_000 where store.selected == nil { await Task.yield() }
        await store.decide(approve: false)
        #expect(WorkstationView.detailErrors(for: store) == [FullDriveTransport.text])
        #expect(WorkshopView.detailNotice(for: store) == FullDriveTransport.text)  // top of the Workshop's detail
        #expect(store.selected == nil)
        await store.refresh()  // polling refreshes every second while an audit runs: it stays
        #expect(WorkstationView.detailErrors(for: store) == [FullDriveTransport.text])
        transport.failRefresh = true  // a later error is shown too, never hidden behind it
        await store.refresh()
        #expect(WorkstationView.detailErrors(for: store).count == 2)
        #expect(WorkstationView.detailErrors(for: store).first == FullDriveTransport.text)
    }
}
