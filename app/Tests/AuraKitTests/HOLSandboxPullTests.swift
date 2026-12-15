import Foundation
import Testing
@testable import AuraKit

/// S5 T7 (docker-sandboxes-s5.md): Neo's image pull cards as the app reads and answers them.
/// GET /v1/sandbox/pulls lists them; POST /v1/sandbox/pulls/requests/{id} answers one. Deny is the
/// default, and an Allow on the pull card names that card's own digest.
private final class PullHTTP: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var answer: (status: Int, body: String) = (200, "{}")
    nonisolated(unsafe) static var seen: [(request: URLRequest, body: Data?)] = []

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var body = request.httpBody
        if body == nil, let stream = request.httpBodyStream {
            stream.open()
            var data = Data()
            var buffer = [UInt8](repeating: 0, count: 4096)
            while stream.hasBytesAvailable {
                let read = stream.read(&buffer, maxLength: buffer.count)
                if read <= 0 { break }
                data.append(buffer, count: read)
            }
            stream.close()
            body = data
        }
        Self.seen.append((request, body))
        let response = HTTPURLResponse(url: request.url!, statusCode: Self.answer.status, httpVersion: nil,
                                       headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(Self.answer.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}

    static func client() -> AuraClient {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [PullHTTP.self]
        return AuraClient(port: 1, token: "t", session: URLSession(configuration: configuration))
    }
}

private let digest = "sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a"

private let waiting = #"""
{"pending": [
  {"id": "a1", "stage": "lookup", "who": "Neo", "session": "h-88f2d0d5", "image": "docker.io/library/postgres:16",
   "digest": null, "profile": "Sends this image's name to Docker Hub to find its digest. Nothing is pulled yet."},
  {"id": "b2", "stage": "pull", "who": "Neo", "session": "h-88f2d0d5", "image": "docker.io/library/postgres:16",
   "digest": "sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a",
   "profile": "Pulls exactly this digest into this call's sandbox."}
]}
"""#

@MainActor
@Suite(.serialized) struct HOLSandboxPullTests {
    private func sent() throws -> [String: Any] {
        let body = try #require(PullHTTP.seen.last?.body)
        return try #require(try JSONSerialization.jsonObject(with: body) as? [String: Any])
    }

    @Test func theWaitingCardsDecodeWithTheLookupsDigestMissing() async throws {
        PullHTTP.seen = []
        PullHTTP.answer = (200, waiting)
        let pending = try await PullHTTP.client().sandboxPulls()
        #expect(PullHTTP.seen.last?.request.url?.path == "/v1/sandbox/pulls")
        #expect(PullHTTP.seen.last?.request.httpMethod == "GET")
        #expect(pending.map(\.stage) == ["lookup", "pull"])
        #expect(pending[0].digest == nil && !pending[0].isPull)
        #expect(pending[1].digest == digest && pending[1].isPull && pending[1].image == "docker.io/library/postgres:16")
    }

    @Test func anAllowCarriesTheDigestAndADenyCarriesNone() async throws {
        PullHTTP.seen = []
        PullHTTP.answer = (200, #"{"ok": true}"#)
        try await PullHTTP.client().decidePull("b2", allow: true, digest: digest)
        #expect(PullHTTP.seen.last?.request.url?.path == "/v1/sandbox/pulls/requests/b2")
        #expect(PullHTTP.seen.last?.request.httpMethod == "POST")
        var body = try sent()
        #expect(body["allow"] as? Bool == true && body["digest"] as? String == digest)
        try await PullHTTP.client().decidePull("b2", allow: false, digest: digest)
        body = try sent()
        #expect(body["allow"] as? Bool == false && body["digest"] == nil)
    }

    @Test func aRefusedAnswerThrows() async {
        PullHTTP.answer = (409, #"{"error": "That card is no longer waiting."}"#)
        await #expect(throws: (any Error).self) {
            try await PullHTTP.client().decidePull("b2", allow: true, digest: digest)
        }
    }

    @Test func theHOLStorePublishesTheWaitingCardsAndForgetsAnAnsweredOne() async throws {
        PullHTTP.answer = (200, waiting)
        let client = PullHTTP.client()
        let store = HOLStore(transport: { client })
        var published: [[String]] = []
        store.onPullRequestsChange = { published.append($0.map(\.id)) }
        await store.refreshPullRequests()
        #expect(store.pullRequests.map(\.id) == ["a1", "b2"])
        await store.refreshPullRequests()  // nothing changed: nothing published again
        #expect(published == [["a1", "b2"]])
        PullHTTP.answer = (200, #"{"ok": true}"#)
        #expect(await store.decidePull("a1", allow: false, digest: nil))
        #expect(store.pullRequests.map(\.id) == ["b2"] && published.last == ["b2"])
    }
}
