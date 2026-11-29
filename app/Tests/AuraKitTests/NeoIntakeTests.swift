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
}
