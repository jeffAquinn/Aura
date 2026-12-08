import Foundation
import Testing
@testable import AuraKit

@MainActor
struct NeoIntakeTests {
    private func temporaryVault() throws -> URL {
        let root = FileManager.default.temporaryDirectory.appending(path: "aura-neo-intake-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root.appending(path: "Aura"), withIntermediateDirectories: true)
        return root
    }

    @Test func stagingPathIsInsideTheVaultAndUsesTheMountedContainerPath() async throws {
        let vault = try temporaryVault()
        defer { try? FileManager.default.removeItem(at: vault) }

        let staged = try await NeoIntake.stage(source: "pypi:example-package", vaultProject: vault.appending(path: "Aura").path)

        #expect(staged.kind == .reference)
        #expect(staged.hostPath.hasPrefix(vault.appending(path: "The_Interface_Many/Neo/Incoming").path))
        #expect(staged.containerPath.hasPrefix("/vault/The_Interface_Many/Neo/Incoming/"))
        let contents = try String(contentsOfFile: staged.hostPath, encoding: .utf8)
        #expect(contents.contains("pypi:example-package"))
    }

    @Test func localFilesAndFoldersAreCopiedIntoOneIncomingLane() throws {
        let vault = try temporaryVault()
        let source = vault.appending(path: "source")
        let folder = source.appending(path: "fixture-folder")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let file = source.appending(path: "fixture.txt")
        try FileManager.default.createDirectory(at: source, withIntermediateDirectories: true)
        try "safe source".write(to: file, atomically: true, encoding: .utf8)
        defer { try? FileManager.default.removeItem(at: vault) }

        let staged = try NeoIntake.stage(local: [file, folder], vaultProject: vault.appending(path: "Aura").path)

        #expect(staged.kind == .local)
        #expect(FileManager.default.fileExists(atPath: staged.hostPath + "/fixture.txt"))
        #expect(FileManager.default.fileExists(atPath: staged.hostPath + "/fixture-folder"))
    }

    /// Live run (2026-12-03): a repository's .git link staged GitHub's web page, not its files.
    /// Staging takes only the downloadable file and points the user to it.
    /// Second live run at The ONE (2026-12-07): staging the same archive again wrote a byte-identical
    /// main-f8fc53ae.zip beside main-ca72389c.zip. A download that is already staged is reused.
    @Test func aDownloadThatIsAlreadyStagedIsReusedAndNotCopiedAgain() throws {
        let vault = try temporaryVault()
        let project = vault.appending(path: "Aura").path
        let downloads = vault.appending(path: "downloads")
        try FileManager.default.createDirectory(at: downloads, withIntermediateDirectories: true)
        func download(_ bytes: String) throws -> URL {
            let file = downloads.appending(path: UUID().uuidString + ".tmp")
            try bytes.write(to: file, atomically: true, encoding: .utf8)
            return file
        }

        let first = try NeoIntake.place(downloaded: try download("archive v1"), named: "main.zip", submitted: "u", vaultProject: project)
        let again = try download("archive v1")
        let second = try NeoIntake.place(downloaded: again, named: "main.zip", submitted: "u", vaultProject: project)
        let lane = NeoIntake.stagingDirectory(vaultProject: project)

        #expect(!first.reused && second.reused && second.hostPath == first.hostPath)
        #expect(second.containerPath == first.containerPath)
        #expect(try FileManager.default.contentsOfDirectory(atPath: lane.path).count == 1)
        #expect(!FileManager.default.fileExists(atPath: again.path))  // the second download isn't left behind

        let changed = try NeoIntake.place(downloaded: try download("archive v2"), named: "main.zip", submitted: "u", vaultProject: project)
        #expect(!changed.reused && changed.hostPath != first.hostPath)  // a new version is a new file
        let sameSize = try NeoIntake.place(downloaded: try download("archive v3"), named: "main.zip", submitted: "u", vaultProject: project)
        #expect(!sameSize.reused)  // the same length isn't the same file
        #expect(try FileManager.default.contentsOfDirectory(atPath: lane.path).count == 3)
    }

    @Test func aLocalFileThatIsAlreadyStagedIsReused() throws {
        let vault = try temporaryVault()
        let project = vault.appending(path: "Aura").path
        let file = vault.appending(path: "notes.md")
        try "same notes".write(to: file, atomically: true, encoding: .utf8)
        let first = try NeoIntake.stage(local: [file], vaultProject: project)
        let second = try NeoIntake.stage(local: [file], vaultProject: project)
        #expect(!first.reused && second.reused && second.hostPath == first.hostPath)
        #expect(FileManager.default.fileExists(atPath: file.path))  // the user's own file is never removed
        let lane = NeoIntake.stagingDirectory(vaultProject: project)
        #expect(try FileManager.default.contentsOfDirectory(atPath: lane.path).count == 1)
    }

    @Test func gitHubPageLinksPointToTheDownloadableFile() {
        let zip = "https://github.com/EbookFoundation/free-programming-books/archive/HEAD.zip"
        for link in ["https://github.com/EbookFoundation/free-programming-books.git",
                     "https://github.com/EbookFoundation/free-programming-books",
                     "https://www.github.com/EbookFoundation/free-programming-books/",
                     "git@github.com:EbookFoundation/free-programming-books.git",
                     "ssh://git@github.com/EbookFoundation/free-programming-books.git",
                     "git://github.com/EbookFoundation/free-programming-books.git"] {
            #expect(NeoIntake.downloadableFile(for: link) == zip, "\(link)")
        }
        #expect(NeoIntake.downloadableFile(for: "https://github.com/o/r/tree/dev/docs")
                == "https://github.com/o/r/archive/dev.zip")
        #expect(NeoIntake.downloadableFile(for: "https://github.com/o/r/tree/v1.2")
                == "https://github.com/o/r/archive/v1.2.zip")  // GitHub resolves tags and commits here too
        #expect(NeoIntake.downloadableFile(for: "https://github.com/o/r/blob/main/books/a.md")
                == "https://raw.githubusercontent.com/o/r/main/books/a.md")
        for direct in ["https://github.com/o/r/archive/refs/heads/main.zip", "https://github.com/o/r/archive/HEAD.zip",
                       "https://github.com/o/r/releases/download/v1/r.tar.gz", "https://raw.githubusercontent.com/o/r/main/a.md",
                       "https://example.com/a.zip", "https://github.com/o", "https://github.com/",
                       "https://github.com/orgs/acme", "https://github.com/settings/tokens", "https://github.com/topics/swift"] {
            #expect(NeoIntake.downloadableFile(for: direct) == nil, "\(direct)")
        }
    }

    @Test func stagingAGitHubPageLinkIsRefusedWithTheRightLink() async throws {
        let vault = try temporaryVault()
        defer { try? FileManager.default.removeItem(at: vault) }
        await #expect(throws: NeoIntakeError.gitHubPage(suggested: "https://github.com/o/r/archive/HEAD.zip")) {
            _ = try await NeoIntake.stage(source: "https://github.com/o/r.git", vaultProject: vault.appending(path: "Aura").path)
        }
        let message = NeoIntakeError.gitHubPage(suggested: "https://github.com/o/r/archive/HEAD.zip").errorDescription ?? ""
        #expect(message.contains("https://github.com/o/r/archive/HEAD.zip"))
        let incoming = vault.appending(path: NeoIntake.folderComponent)
        #expect((try? FileManager.default.contentsOfDirectory(atPath: incoming.path))?.isEmpty ?? true)  // nothing staged
    }

    @Test func emptyAndUnsupportedSourcesAreRejected() async throws {
        let vault = try temporaryVault()
        defer { try? FileManager.default.removeItem(at: vault) }

        do {
            _ = try await NeoIntake.stage(source: "  ", vaultProject: vault.appending(path: "Aura").path)
            Issue.record("An empty source should be rejected")
        } catch let error as NeoIntakeError {
            #expect(error == .emptySource)
        }
        do {
            _ = try await NeoIntake.stage(source: "ftp://example.com/source.zip", vaultProject: vault.appending(path: "Aura").path)
            Issue.record("An unsupported URL should be rejected")
        } catch let error as NeoIntakeError {
            #expect(error == .invalidURL)
        }
    }

    /// Stage a site (the Web Reader, 2026-12-03): https pages on a named host only; GitHub stays a zip.
    @Test func stageASiteTakesOnlyHttpsPagesAndLeavesGitHubToItsZip() {
        #expect(NeoIntake.siteAddress(" https://docs.python.org/3/tutorial/ ") == "https://docs.python.org/3/tutorial/")
        #expect(NeoIntake.siteAddress("http://docs.python.org/3/") == nil)
        #expect(NeoIntake.siteAddress("https://localhost/") == nil)
        #expect(NeoIntake.siteAddress("https://docs.python.org:8443/") == nil)
        #expect(NeoIntake.siteAddress("https://user@docs.python.org/") == nil)
        #expect(NeoIntake.siteAddress("https://github.com/EbookFoundation/free-programming-books") == nil)
        #expect(NeoIntake.siteAddress("requests") == nil)
    }
}
