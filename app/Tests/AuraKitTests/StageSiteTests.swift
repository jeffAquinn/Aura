import Foundation
import Testing
@testable import AuraKit

/// Phase 4's "Stage a site" with a goal: what the app sends, and what it reads back.
struct StageSiteTests {
    @Test func aGoalIsSentTrimmedAndAnEmptyOneIsLeftOut() {
        let url = "https://docs.python.org/3/"
        #expect(NeoIntake.stageSiteBody(url: url, goal: "  logging handlers \n") == ["url": url, "goal": "logging handlers"])
        // No goal: the request an older server already knows.
        #expect(NeoIntake.stageSiteBody(url: url, goal: "") == ["url": url])
        #expect(NeoIntake.stageSiteBody(url: url, goal: "  \n\t ") == ["url": url])
    }

    @Test func aGoalLongerThanTheServerTakesIsCut() {
        let body = NeoIntake.stageSiteBody(url: "https://docs.python.org/3/", goal: String(repeating: "word ", count: 400))
        #expect(body["goal"]?.count == NeoIntake.siteGoalLimit)
        #expect(NeoIntake.siteGoalLimit == 500)
    }

    @Test func theAnswerSaysWhetherPagesWereChosenForTheGoal() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let new = #"{"host_path": "/v/a", "container_path": "/vault/a", "pages": 5, "denied": [], "ranked": true, "copies": 1}"#
        let staged = try decoder.decode(StagedSite.self, from: Data(new.utf8))
        #expect(staged.ranked == true && staged.copies == 1 && staged.pages == 5)
        // An older server's answer has neither field, and still reads.
        let old = #"{"host_path": "/v/a", "container_path": "/vault/a", "pages": 2, "denied": ["cdn.example.com"]}"#
        let before = try decoder.decode(StagedSite.self, from: Data(old.utf8))
        #expect(before.ranked == nil && before.copies == nil && before.denied == ["cdn.example.com"])
    }
}
