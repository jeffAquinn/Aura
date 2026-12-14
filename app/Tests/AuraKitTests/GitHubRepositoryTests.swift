import Foundation
import Testing
@testable import AuraKit

struct GitHubRepositoryTests {
    @Test func remoteNames() {
        for prefix in ["https://github.com/", "git@github.com:", "ssh://git@github.com/"] {
            #expect(GitHubRepository.name(for: prefix + "someone/aura-synthesis.git") == "someone/aura-synthesis")
        }
        for remote in ["file:///tmp/source", "https://secret@github.com/x/y", "https://github.com.example/x/y",
                       "https://github.com/a/b/c", "https://github.com/a/..", "https://github.com/a/b?auth=x",
                       "https://github.com/a/b\nhttps://github.com/a/c"] {
            #expect(GitHubRepository.name(for: remote) == nil)
        }
        #expect(GitHubRepository.validNewBranch("my-feature_2"))
        for branch in ["--tags", "a..b", "main.lock", "a b", "HEAD", "a:b"] {
            #expect(!GitHubRepository.validNewBranch(branch))
        }
    }

    /// The SSH shim only speaks to a disposable local bare repository.
    private struct Fixture {
        let root = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        var local: URL { root.appending(path: "local clone") }
        var vault: URL { root.appending(path: "vault") }
        var service: GitHubRepository { GitHubRepository(vault: vault, sshCommand: root.appending(path: "ssh").path) }
        let origin = "git@github.com:someone/example.git"

        init() throws {
            try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
            try git("init", "-b", "main")
            try git("config", "user.name", "Fixture")
            try git("config", "user.email", "test@example.invalid")
            try git("config", "commit.gpgsign", "false")
            try git("commit", "--allow-empty", "-m", "initial")
            try git("clone", "--bare", ".", "remote.git")
            let ssh = root.appending(path: "ssh")
            try """
            #!/bin/sh
            case "$*" in
              *git-upload-pack*) exec /usr/bin/git-upload-pack '\(root.path)/remote.git' ;;
              *git-receive-pack*) exec /usr/bin/git-receive-pack '\(root.path)/remote.git' ;;
              *) exit 1 ;;
            esac
            """.write(to: ssh, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: ssh.path)
        }

        func clone() async throws -> GitHubRepository.Checkout {
            let repo = try await service.clone(origin, into: local)
            try git("-C", local.path, "config", "user.name", "Fixture")
            try git("-C", local.path, "config", "user.email", "test@example.invalid")
            return repo
        }

        @discardableResult func git(_ args: String...) throws -> String {
            let task = Process()
            task.executableURL = URL(fileURLWithPath: "/usr/bin/git")
            task.arguments = ["-C", root.path, "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"] + args
            let pipe = Pipe()
            task.standardOutput = pipe
            task.standardError = pipe
            try task.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            task.waitUntilExit()
            let output = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .newlines)
            guard task.terminationStatus == 0 else { throw GitHubRepository.Failure(output) }
            return output
        }
    }

    @Test func pushesReviewedCommitAndFastForwards() async throws {
        let f = try Fixture()
        defer { try? FileManager.default.removeItem(at: f.root) }
        let git = f.service
        let original = try await f.clone()
        try f.git("commit", "--allow-empty", "-m", "incoming")
        try f.git("push", "remote.git", "main")
        let pull = try await git.review(original, action: .pull)
        #expect(pull.count == 1)
        try await git.apply(pull)
        #expect(try await git.inspect(f.local).head == pull.target)
        try f.git("-C", f.local.path, "commit", "--allow-empty", "-m", "outgoing")
        let push = try await git.review(git.inspect(f.local), action: .push)
        #expect(push.count == 1)
        try await git.apply(push, newBranch: "review")
        #expect(try f.git("-C", "remote.git", "rev-parse", "review") == push.target)
        #expect(try f.git("-C", "remote.git", "rev-parse", "main") == pull.target)
        try await git.apply(push)
        #expect(try f.git("-C", "remote.git", "rev-parse", "main") == push.target)
    }

    @Test func synthesisRejectsOtherCheckoutsAndStaleReviews() async throws {
        let f = try Fixture()
        defer { try? FileManager.default.removeItem(at: f.root) }
        let original = try await f.clone()
        try f.git("-C", f.local.path, "commit", "--allow-empty", "-m", "pending")
        let review = try await f.service.review(f.service.inspect(f.local), action: .push)
        for remote in [GitHubRepository.synthesisRemote, "git@github.com:JEFFAQUINN/AURA-SYNTHESIS.git",
                       "ssh://git@github.com/jeffAquinn/aura-synthesis.GIT/"] {
            try f.git("-C", f.local.path, "remote", "set-url", "origin", remote)
            await #expect(throws: GitHubRepository.Failure.self) { try await f.service.inspect(f.local) }
            await #expect(throws: GitHubRepository.Failure.self) {
                try await f.service.apply(review, newBranch: "blocked")
            }
        }
        #expect(try f.git("-C", "remote.git", "rev-parse", "main") == original.head)
        #expect(try f.git("-C", "remote.git", "branch", "--list", "blocked").isEmpty)
    }

    @Test func preventsUnsafeSync() async throws {
        let f = try Fixture()
        defer { try? FileManager.default.removeItem(at: f.root) }
        let git = f.service
        let original = try await f.clone()
        await #expect(throws: GitHubRepository.Failure.self) { try await git.inspect(f.root) }
        await #expect(throws: GitHubRepository.Failure.self) { try await git.clone(f.origin, into: f.vault) }
        try f.git("-C", f.local.path, "commit", "--allow-empty", "-m", "outgoing")
        let push = try await git.review(git.inspect(f.local), action: .push)
        try "unsaved".write(to: f.local.appending(path: "note"), atomically: true, encoding: .utf8)
        await #expect(throws: GitHubRepository.Failure.self) { try await git.apply(push) }
        await #expect(throws: GitHubRepository.Failure.self) { try await git.review(git.inspect(f.local), action: .pull) }
        #expect(try f.git("-C", "remote.git", "rev-parse", "main") == original.head)
        try f.git("-C", f.local.path, "remote", "set-url", "--push", "origin", "git@github.com:someone/other.git")
        await #expect(throws: GitHubRepository.Failure.self) { try await git.inspect(f.local) }
    }

    @Test func refusesDivergenceAndChangedPushTarget() async throws {
        let f = try Fixture()
        defer { try? FileManager.default.removeItem(at: f.root) }
        let git = f.service
        let original = try await f.clone()
        await #expect(throws: GitHubRepository.Failure.self) { try await git.review(original, action: .push) }
        try f.git("-C", f.local.path, "commit", "--allow-empty", "-m", "outgoing")
        let local = try await git.inspect(f.local)
        let push = try await git.review(local, action: .push)
        try f.git("commit", "--allow-empty", "-m", "another commit")
        try f.git("push", "remote.git", "main")
        await #expect(throws: GitHubRepository.Failure.self) { try await git.apply(push) }
        for action in [GitHubRepository.Action.pull, .push] {
            await #expect(throws: GitHubRepository.Failure.self) { try await git.review(local, action: action) }
        }
        #expect(try await git.inspect(f.local).head == local.head)
    }

    @Test func handlesNewBranchAndDetachedHead() async throws {
        let f = try Fixture()
        defer { try? FileManager.default.removeItem(at: f.root) }
        let git = f.service
        let original = try await f.clone()
        try f.git("-C", f.local.path, "switch", "-c", "new/topic")
        let push = try await git.review(git.inspect(f.local), action: .push)
        #expect(push.newBranch)
        try await git.apply(push)
        #expect(try f.git("-C", "remote.git", "rev-parse", "new/topic") == original.head)
        try f.git("-C", f.local.path, "checkout", "--detach")
        await #expect(throws: GitHubRepository.Failure.self) { try await git.inspect(f.local) }
    }

    @Test func onlyStandalonePublicSynthesisCanConnectInVault() async throws {
        let f = try Fixture()
        defer { try? FileManager.default.removeItem(at: f.root) }
        try FileManager.default.createDirectory(at: f.vault, withIntermediateDirectories: true)
        let git = f.service
        let folder = GitHubRepository.synthesisFolder(in: f.vault)
        let remote = "git@github.com:jeffAquinn/aura-synthesis.git"
        await #expect(throws: GitHubRepository.Failure.self) { try await git.clone(f.origin, into: folder) }
        await #expect(throws: GitHubRepository.Failure.self) {
            try await git.clone(remote, into: f.vault.appending(path: "Aura"))
        }
        let repo = try await git.clone(remote, into: folder)
        #expect(repo.isPublicSynthesis)
        #expect(try await git.connectSynthesis() == repo)
        try f.git("-C", folder.path, "remote", "set-url", "origin", f.origin)
        await #expect(throws: GitHubRepository.Failure.self) { try await git.connectSynthesis() }
        #expect(try f.git("-C", folder.path, "remote", "get-url", "origin") == f.origin)
    }

    @Test func synthesisPullStaysInsideItsOwnCheckout() async throws {
        let f = try Fixture()
        defer { try? FileManager.default.removeItem(at: f.root) }
        try FileManager.default.createDirectory(at: f.vault, withIntermediateDirectories: true)
        let sibling = f.vault.appending(path: "LICENSE")
        try "private".write(to: sibling, atomically: true, encoding: .utf8)
        let git = f.service
        let folder = GitHubRepository.synthesisFolder(in: f.vault)
        let repo = try await git.clone("git@github.com:jeffAquinn/aura-synthesis.git", into: folder)
        try "public".write(to: f.root.appending(path: "LICENSE"), atomically: true, encoding: .utf8)
        try f.git("add", "LICENSE")
        try f.git("commit", "-m", "incoming")
        try f.git("push", "remote.git", "main")
        let review = try await git.review(repo, action: .pull)
        try f.git("-C", folder.path, "config", "core.worktree", f.vault.path)
        await #expect(throws: GitHubRepository.Failure.self) { try await git.apply(review) }
        try f.git("-C", folder.path, "config", "--unset", "core.worktree")
        try await git.apply(review)
        #expect(try String(contentsOf: sibling, encoding: .utf8) == "private")
        #expect(try String(contentsOf: folder.appending(path: "LICENSE"), encoding: .utf8) == "public")
    }

    @Test func synthesisChecksEveryCommitInBothDirections() async throws {
        let f = try Fixture()
        defer { try? FileManager.default.removeItem(at: f.root) }
        try FileManager.default.createDirectory(at: f.vault, withIntermediateDirectories: true)
        let git = f.service
        let folder = GitHubRepository.synthesisFolder(in: f.vault)
        let remote = "git@github.com:jeffAquinn/aura-synthesis.git"
        let original = try await git.clone(remote, into: folder)
        try f.git("-C", folder.path, "config", "user.name", "Fixture")
        try f.git("-C", folder.path, "config", "user.email", "test@example.invalid")
        try FileManager.default.createDirectory(at: folder.appending(path: "recipes"), withIntermediateDirectories: true)
        try "sample".write(to: folder.appending(path: "recipes/example.md"), atomically: true, encoding: .utf8)
        try f.git("-C", folder.path, "add", "recipes")
        try f.git("-C", folder.path, "commit", "-m", "recipe")
        let push = try await git.review(git.inspect(folder), action: .push)
        try await git.apply(push, newBranch: "sample")
        #expect(try f.git("-C", "remote.git", "rev-parse", "sample") == push.target)
        try FileManager.default.createSymbolicLink(at: folder.appending(path: "recipes/link"), withDestinationURL: f.vault)
        try f.git("-C", folder.path, "add", "recipes/link")
        try f.git("-C", folder.path, "commit", "-m", "link")
        try f.git("-C", folder.path, "rm", "recipes/link")
        try f.git("-C", folder.path, "commit", "-m", "remove link")
        await #expect(throws: GitHubRepository.Failure.self) { try await git.review(git.inspect(folder), action: .push) }
        try "private".write(to: f.root.appending(path: "private.md"), atomically: true, encoding: .utf8)
        try f.git("add", "private.md")
        try f.git("commit", "-m", "out of scope")
        try f.git("push", "remote.git", "main")
        try f.git("-C", folder.path, "switch", "-c", "clean", original.head)
        try f.git("-C", folder.path, "branch", "-M", "main")
        await #expect(throws: GitHubRepository.Failure.self) { try await git.review(git.inspect(folder), action: .pull) }
        #expect(!FileManager.default.fileExists(atPath: folder.appending(path: "private.md").path))
    }

    @Test func defaultDoesNotFollowLinksOrOverwriteFiles() async throws {
        let f = try Fixture()
        defer { try? FileManager.default.removeItem(at: f.root) }
        let folder = GitHubRepository.synthesisFolder(in: f.vault)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let file = folder.appending(path: "keep.txt")
        try "keep".write(to: file, atomically: true, encoding: .utf8)
        await #expect(throws: GitHubRepository.Failure.self) { try await f.service.connectSynthesis() }
        #expect(try String(contentsOf: file, encoding: .utf8) == "keep")
        let other = f.vault.appending(path: "Other")
        try FileManager.default.moveItem(at: folder, to: other)
        try FileManager.default.createSymbolicLink(at: folder, withDestinationURL: other)
        await #expect(throws: GitHubRepository.Failure.self) { try await f.service.connectSynthesis() }
    }
}
