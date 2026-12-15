@testable import AuraKit
import Testing
@testable import AuraUI

/// S5 T7 (docker-sandboxes-s5.md): what each of Neo's two pull cards says. The image and the digest are
/// shown as the server sent them: that is what the user allows.
struct PullRequestCardTests {
    private let digest = "sha256:" + String(repeating: "c", count: 64)

    private func card(_ stage: String, digest: String?) -> SandboxPullRequest {
        SandboxPullRequest(id: "r1", stage: stage, who: "Neo", session: "h-1", image: "docker.io/library/postgres:16",
                           digest: digest, profile: "The server's profile text.")
    }

    @Test func theLookupCardAsksToSendTheNameToDockerHub() {
        let lookup = card("lookup", digest: nil)
        #expect(PullRequestCard.title(lookup) == "\(DisplayNames.text("Neo")) wants to look up docker.io/library/postgres:16 on Docker Hub")
        #expect(PullRequestCard.allowLabel(lookup) == "Allow lookup")
    }

    @Test func thePullCardNamesTheImageAndShowsItsDigestWhole() {
        let pull = card("pull", digest: digest)
        #expect(PullRequestCard.title(pull) == "\(DisplayNames.text("Neo")) wants to pull docker.io/library/postgres:16")
        #expect(PullRequestCard.allowLabel(pull) == "Allow pull")
        #expect(PullRequestCard.digestLine(pull) == digest)
        #expect(PullRequestCard.digestLine(card("lookup", digest: nil)) == nil)
    }
}
