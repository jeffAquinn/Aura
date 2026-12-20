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
    /// Seconds between the response's first bytes and its end: nil answers at once. While it trickles,
    /// URLSession's inactivity timeout never fires.
    nonisolated(unsafe) static var trickle: TimeInterval?
    private var stopped = false

    override func startLoading() {
        Self.seen.append(request)
        if let trickle = Self.trickle {
            let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil,
                                           headerFields: ["Content-Type": "application/json"])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            let end = Date().addingTimeInterval(trickle)
            Thread.detachNewThread { [self] in
                while Date() < end, !stopped {  // a byte every 20 ms: the wait between bytes stays short
                    client?.urlProtocol(self, didLoad: Data(" ".utf8))
                    Thread.sleep(forTimeInterval: 0.02)
                }
                guard !stopped else { return }
                client?.urlProtocol(self, didLoad: Data(Self.answer.body.utf8))
                client?.urlProtocolDidFinishLoading(self)
            }
            return
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: Self.answer.status, httpVersion: nil,
                                       headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(Self.answer.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() { stopped = true }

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

    /// N12 (code review): an Allow runs the checks again first, 300 seconds each at most. With the ordinary wait of 300
    /// the app gave up as a hung check ended, so neither the refusal nor Hold was ever shown.
    @Test func anAllowWaitsForTheChecksAndItsRefusalSaysWhetherHoldApplies() async throws {
        SandboxHTTP.seen = []
        SandboxHTTP.answer = (409, #"{"error": "Not shipped", "ship_refused": true, "takes_reason": false, "hold_allowed": true}"#)
        let refused = AuraClientError.shipRefused(message: "Not shipped", takesReason: false, holdAllowed: true)
        await #expect(throws: refused) { _ = try await SandboxHTTP.client().decideHOLChanges("t", allowed: [true], seen: ["d"], override: "") }
        await #expect(throws: refused) { _ = try await SandboxHTTP.client().decideKeptHOL("h", allowed: [true], seen: ["d"], override: "") }
        #expect(SandboxHTTP.seen.count == 2 && SandboxHTTP.seen.allSatisfy { $0.timeoutInterval == 14_400 })
    }

    @Test func anAnswerForOtherFilesShowsTheOnesThatWaitNow() async throws {
        SandboxHTTP.answer = (409, #"{"error": "These files changed", "files_changed": true, "output": [], "neo": null, "changes": [{"path": "a.txt", "kind": "modify", "digest": "new", "description": "a", "added": 1, "removed": 0}]}"#)
        let now = HOLMessageResult(output: [], changes: [HOLChange(path: "a.txt", kind: "modify", description: "a", added: 1, removed: 0, digest: "new")])
        await #expect(throws: AuraClientError.filesChanged(message: "These files changed", now: now)) {
            _ = try await SandboxHTTP.client().decideHOLChanges("t", allowed: [true], seen: ["old"], override: "")
        }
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

    /// Aura's post-build review: a request's `timeoutInterval` counts the wait between bytes, so an
    /// answer that keeps trickling never reaches it. The read's limit is on the wall clock.
    @Test func aReadThatKeepsTricklingIsStillEndedAtItsLimit() async {
        SandboxHTTP.answer = (200, #"{"installed": true, "tool": true, "keychain_link": true, "journals": [], "jobs": []}"#)
        SandboxHTTP.trickle = 3
        defer { SandboxHTTP.trickle = nil }
        let started = Date()
        do {
            _ = try await SandboxHTTP.client().holSandbox(timeout: 0.3)
            Issue.record("the read must end at its limit")
        } catch {
            #expect((error as? URLError)?.code == .timedOut)
        }
        let took = Date().timeIntervalSince(started)
        #expect(took >= 0.3 && took < 1.5)  // not the 3 seconds the answer took
        SandboxHTTP.trickle = 0.1  // an answer inside the limit still arrives whole
        let state = try? await SandboxHTTP.client().holSandbox(timeout: 2)
        #expect(state?.tool == true)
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
