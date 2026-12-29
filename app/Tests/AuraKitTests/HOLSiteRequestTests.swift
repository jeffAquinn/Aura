import Foundation
import Testing
@testable import AuraKit

/// Packet 25: a site card that is no longer waiting when the user answers it. Since packet 24 the server
/// answers every waiting request for a site once the user allows one of them, so a second card for that
/// site goes from the list a moment later. A click on it in that moment gets a 409: the app says why
/// and shows what still waits; it never leaves a card that can't be answered on screen.
private final class SiteHTTP: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var answers: [String: (status: Int, body: String)] = [:]  // by HTTP method
    nonisolated(unsafe) static var seen: [String] = []

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let method = request.httpMethod ?? "GET"
        Self.seen.append("\(method) \(request.url?.path ?? "")")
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
        configuration.protocolClasses = [SiteHTTP.self]
        return AuraClient(port: 1, token: "t", session: URLSession(configuration: configuration))
    }
}

private func sites(_ ids: [String]) -> String {
    let pending = ids.map { #"{"id": "\#($0)", "host": "docs.python.org", "who": "Neo", "purpose": "read_page https://docs.python.org/3/"}"# }
    return #"{"hosts": [], "pending": [\#(pending.joined(separator: ", "))]}"#
}

@MainActor
@Suite(.serialized)
struct HOLSiteRequestTests {
    @Test func aCardAnsweredByAnotherIsRefusedWithAReasonAndGoesFromTheList() async {
        SiteHTTP.seen = []
        SiteHTTP.answers = ["GET": (200, sites(["a1", "b2"]))]
        let client = SiteHTTP.client()
        let store = HOLStore(transport: { client })
        var published: [[String]] = []
        store.onSiteRequestsChange = { published.append($0.map(\.id)) }
        await store.refreshSiteRequests()
        #expect(store.siteRequests.map(\.id) == ["a1", "b2"])

        // The user allows the first card; the server answers the second with it, so it is no longer waiting.
        SiteHTTP.answers = ["POST": (200, #"{"ok": true}"#), "GET": (200, sites([]))]
        #expect(await store.decideSite("a1", allow: true))
        #expect(store.siteRequests.map(\.id) == ["b2"])  // until the next poll, the second card is still shown

        // A click on it in that moment: refused, with the server's reason, and the list is read again.
        SiteHTTP.answers = ["POST": (409, #"{"error": "That request is no longer waiting: it was answered, stopped, or timed out."}"#),
                            "GET": (200, sites([]))]
        #expect(await store.decideSite("b2", allow: false) == false)
        #expect(store.siteRequests.isEmpty && published.last == [])
        #expect(store.lastError?.contains("no longer waiting") == true)
        #expect(SiteHTTP.seen.last == "GET /v1/web/sites")
    }
}
