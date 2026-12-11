import Foundation
import Testing
@testable import AuraKit

/// S6b (docker-sandboxes-s6.md, revision 3): what GET /v1/hol/sandbox says, as the app reads it, and
/// the two calls. Cases 5 to 7.
private final class SandboxHTTP: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var answer: (status: Int, body: String) = (200, "{}")
    nonisolated(unsafe) static var seen: [URLRequest] = []

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        Self.seen.append(request)
        let response = HTTPURLResponse(url: request.url!, statusCode: Self.answer.status, httpVersion: nil,
                                       headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(Self.answer.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}

    static func client() -> AuraClient {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [SandboxHTTP.self]
        return AuraClient(port: 1, token: "t", session: URLSession(configuration: configuration))
    }
}

@MainActor
@Suite(.serialized) struct HOLSandboxStateTests {
    private func decode(_ json: String) throws -> HOLSandboxState {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(HOLSandboxState.self, from: Data(json.utf8))
    }

    @Test func aBodyWithAJournalAndItsJobDecodes() throws {
        let state = try decode(#"""
        {"installed": true, "tool": true, "keychain_link": true,
         "journals": [{"session": "h-0000000c", "state": "uncertain", "reason": "the listing couldn't be read",
                       "name": "aura-h-0000000c", "report": "kept: the listing couldn't be read",
                       "at": "2026-12-11T20:00:00+00:00", "job": "recovery-0123456789ab", "job_state": "done"}],
         "jobs": [{"session": "h-0000000c", "job": "recovery-0123456789ab", "job_state": "done",
                   "report": "kept: the listing couldn't be read", "at": "2026-12-11T20:00:00+00:00"}]}
        """#)
        #expect(state.installed && state.tool && state.keychainLink)
        #expect(state.journals.map(\.session) == ["h-0000000c"] && state.journals[0].jobState == "done")
        #expect(state.journals[0].reason == "the listing couldn't be read" && state.journals[0].job == "recovery-0123456789ab")
        #expect(state.journals[0].active == nil && state.journals[0].kept)  // a server that sends no `active`
        let busy = try decode(#"""
        {"installed": true, "tool": true, "keychain_link": true, "jobs": [],
         "journals": [{"session": "h-0000000c", "state": "running", "active": true, "reason": "", "name": "aura-h-0000000c",
                       "report": "", "at": "", "job": "", "job_state": ""}]}
        """#)
        #expect(busy.journals[0].active == true && !busy.journals[0].kept)
        #expect(state.jobs.map(\.job) == ["recovery-0123456789ab"] && state.jobs[0].report.hasPrefix("kept"))
        #expect(state.job("recovery-0123456789ab")?.jobState == "done" && state.job("other") == nil)
    }

    @Test func aCleanBodyAndAnOlderServersBodyDecode() throws {
        let clean = try decode(#"{"installed": true, "tool": false, "keychain_link": false, "journals": [], "jobs": []}"#)
        #expect(clean.installed && !clean.tool && clean.journals.isEmpty && clean.jobs.isEmpty)
        // A server from before S6 sends neither flag; a journal there has no job yet.
        let older = try decode(#"""
        {"installed": true, "journals": [{"session": "h-0000000c", "state": "removing", "reason": "", "name": "aura-h-0000000c",
                                          "report": "", "at": "", "job": "", "job_state": ""}], "jobs": []}
        """#)
        #expect(!older.tool && !older.keychainLink && older.journals.count == 1 && older.journals[0].job.isEmpty)
        let missing = try decode(#"{"installed": false, "journals": [], "jobs": [], "error": "Docker Sandboxes isn't installed"}"#)
        #expect(!missing.installed && !missing.tool && !missing.keychainLink)
    }

    @Test func theClientReadsTheStateAndPostsCheckAgainForOneSession() async throws {
        SandboxHTTP.seen = []
        SandboxHTTP.answer = (200, #"{"installed": true, "tool": true, "keychain_link": false, "journals": [], "jobs": []}"#)
        let state = try await SandboxHTTP.client().holSandbox()
        #expect(state.tool && !state.keychainLink)
        #expect(SandboxHTTP.seen.last?.url?.path == "/v1/hol/sandbox" && SandboxHTTP.seen.last?.httpMethod == "GET")
        #expect(SandboxHTTP.seen.last?.timeoutInterval == 10)

        SandboxHTTP.answer = (202, #"{"session": "h-0000000c", "job": "0123456789ab", "state": "running"}"#)
        let job = try await SandboxHTTP.client().checkHOLSandboxAgain("h-0000000c")
        #expect(job == "0123456789ab")
        #expect(SandboxHTTP.seen.last?.url?.path == "/v1/hol/sandbox/h-0000000c/check-again")
        #expect(SandboxHTTP.seen.last?.httpMethod == "POST")
    }

    @Test func aRefusedCheckAgainIsAnErrorWithTheServersText() async {
        SandboxHTTP.answer = (409, #"{"error": "Docker Sandboxes isn't installed"}"#)
        do {
            _ = try await SandboxHTTP.client().checkHOLSandboxAgain("h-0000000c")
            Issue.record("a 409 must throw")
        } catch let AuraClientError.http(status, message) {
            #expect(status == 409 && message == "Docker Sandboxes isn't installed")
        } catch {
            Issue.record("unexpected error: \(error)")
        }
    }

    @Test func refreshKeepsTheLastSandboxStateWhenItsRequestFails() async throws {
        let transport = HOLMutableTransport(nextOverview: holTestOverview())
        transport.sandboxState = try decode(#"{"installed": true, "tool": true, "keychain_link": true, "journals": [], "jobs": []}"#)
        let store = HOLStore(transport: { transport })
        await store.refresh()
        #expect(store.sandbox?.tool == true && store.coherence == .complete)
        transport.sandboxState = nil  // the request fails from here on
        await store.refresh()
        #expect(store.coherence == .complete && store.overview != nil && store.history != nil)
        #expect(store.sandbox?.tool == true)  // the last state stays
    }
}
