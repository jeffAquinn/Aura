import Foundation
import Testing
@testable import AuraKit

/// A web search Aura's session asks to make (search under Claude Code, T3). Every search asks, and the
/// app's part is small: show what the server says waits, send the user's own answer under that request's
/// id, and never leave a card on screen that can no longer be answered.
private final class SearchHTTP: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var answers: [String: (status: Int, body: String)] = [:]  // by HTTP method
    nonisolated(unsafe) static var seen: [String] = []
    nonisolated(unsafe) static var bodies: [String] = []

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let method = request.httpMethod ?? "GET"
        Self.seen.append("\(method) \(request.url?.path ?? "")")
        if method == "POST", let stream = request.httpBodyStream {
            stream.open()
            var data = Data(), buffer = [UInt8](repeating: 0, count: 1024)
            while stream.hasBytesAvailable {
                let read = stream.read(&buffer, maxLength: buffer.count)
                if read <= 0 { break }
                data.append(buffer, count: read)
            }
            Self.bodies.append(String(decoding: data, as: UTF8.self))
        }
        let answer = Self.answers[method] ?? (200, "{}")
        let response = HTTPURLResponse(url: request.url!, statusCode: answer.status, httpVersion: nil,
                                       headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(answer.body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}

    static func client() -> AuraClient {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [SearchHTTP.self]
        return AuraClient(port: 1, token: "t", session: URLSession(configuration: configuration))
    }
}

private let note = "This session holds your private data: check the query contains none of it."

private func searches(_ ids: [String]) -> String {
    let pending = ids.map {
        #"{"id": "\#($0)", "who": "Trinity", "query": "Qt 6 deployment guide", "destinations": "DuckDuckGo", "note": "\#(note)"}"#
    }
    return #"{"pending": [\#(pending.joined(separator: ", "))]}"#
}

@MainActor
@Suite(.serialized)
struct SearchRequestTests {
    @Test func aWaitingSearchIsShownAsTheServerSentItAndAnsweredUnderItsOwnId() async {
        SearchHTTP.seen = []; SearchHTTP.bodies = []
        SearchHTTP.answers = ["GET": (200, searches(["s1", "s2"]))]
        let client = SearchHTTP.client()
        let store = HOLStore(transport: { client })
        var published: [[String]] = []
        store.onSearchRequestsChange = { published.append($0.map(\.id)) }
        await store.refreshSearchRequests()
        #expect(store.searchRequests.map(\.id) == ["s1", "s2"])
        #expect(store.searchRequests.first == SearchRequest(id: "s1", who: "Trinity", query: "Qt 6 deployment guide",
                                                             destinations: "DuckDuckGo", note: note))
        #expect(SearchHTTP.seen == ["GET /v1/web/searches"])

        // Deny on the first: sent under its id, as allow false; the other card still waits.
        SearchHTTP.answers = ["POST": (200, #"{"ok": true}"#), "GET": (200, searches(["s2"]))]
        #expect(await store.decideSearch("s1", allow: false))
        #expect(SearchHTTP.seen.last == "POST /v1/web/searches/requests/s1")
        #expect(SearchHTTP.bodies.last?.contains("false") == true)
        #expect(store.searchRequests.map(\.id) == ["s2"] && published.last == ["s2"])

        // Allow on the second: sent under its own id, as allow true.
        #expect(await store.decideSearch("s2", allow: true))
        #expect(SearchHTTP.seen.last == "POST /v1/web/searches/requests/s2")
        #expect(SearchHTTP.bodies.last?.contains("true") == true)
        #expect(store.searchRequests.isEmpty)
    }

    @Test func aSearchThatNoLongerWaitsIsRefusedWithAReasonAndGoesFromTheList() async {
        SearchHTTP.seen = []; SearchHTTP.bodies = []
        SearchHTTP.answers = ["GET": (200, searches(["s1"]))]
        let client = SearchHTTP.client()
        let store = HOLStore(transport: { client })
        await store.refreshSearchRequests()
        SearchHTTP.answers = ["POST": (409, #"{"error": "That request is no longer waiting: it was answered, stopped, or timed out."}"#),
                              "GET": (200, searches([]))]
        #expect(await store.decideSearch("s1", allow: true) == false)
        #expect(store.searchRequests.isEmpty && store.lastError?.contains("no longer waiting") == true)
        #expect(SearchHTTP.seen.last == "GET /v1/web/searches")
    }

    @Test func theChatShowsEachWaitingSearchAndTakesOneAnswerAtATime() async {
        let chat = ChatStore()
        var answered: [(String, Bool)] = []
        chat.onDecideSearch = { id, allow in
            answered.append((id, allow))
            try? await Task.sleep(for: .milliseconds(30))
            return true
        }
        let one = SearchRequest(id: "s1", who: "Trinity", query: "Qt 6", destinations: "DuckDuckGo", note: note)
        chat.mirrorSearchRequests([one])
        #expect(chat.searchRequests == [one])
        chat.decideSearch("s1", allow: false)
        chat.decideSearch("s1", allow: true)  // while the first answer is in flight: ignored
        #expect(chat.decidingSearch == "s1")
        try? await Task.sleep(for: .milliseconds(120))
        #expect(answered.count == 1 && answered.first?.0 == "s1" && answered.first?.1 == false && chat.decidingSearch == nil)
    }
}
