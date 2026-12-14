import Foundation

/// Direct user actions on a trusted checkout. No chat tools or Vault history commands.
public actor GitHubRepository {
    public static let synthesisName = "jeffAquinn/aura-synthesis"
    public static let scopeNotice = "Public sync includes LICENSE and regular files under recipes/ only. Vault history stays local."
    public static let synthesisRemote = "https://github.com/\(synthesisName).git"

    public static func synthesisFolder(in vault: URL) -> URL {
        vault.standardizedFileURL.resolvingSymlinksInPath().appending(path: "aura-synthesis", directoryHint: .isDirectory)
    }

    public struct Failure: LocalizedError {
        public let errorDescription: String?
        init(_ text: String) { errorDescription = text }
    }

    public struct Checkout: Equatable, Sendable {
        public let folder: URL
        public let name: String
        public let branch: String
        public let head: String
        public let dirty: Bool
        let remote: String

        public var isPublicSynthesis: Bool { name.lowercased() == GitHubRepository.synthesisName.lowercased() }
        public var webURL: URL { URL(string: "https://github.com/\(name)")! }
    }

    public enum Action: String, Sendable { case push = "Push", pull = "Pull" }

    public struct Review: Sendable {
        public let action: Action
        public let checkout: Checkout
        public let count: Int
        public let newBranch: Bool
        public let target: String
        public let subjects: [String]
        fileprivate let remoteHead: String?
    }

    private let vault: URL
    private let sshCommand: String

    public init(vault: URL) {
        self.init(vault: vault, sshCommand: "/usr/bin/ssh -o BatchMode=yes")
    }

    init(vault: URL, sshCommand: String) {
        self.sshCommand = sshCommand
        self.vault = vault.standardizedFileURL.resolvingSymlinksInPath()
    }

    public static func name(for remote: String) -> String? {
        let prefixes = ["https://github.com/", "git@github.com:", "ssh://git@github.com/"]
        guard let prefix = prefixes.first(where: { remote.hasPrefix($0) }) else { return nil }
        var path = String(remote.dropFirst(prefix.count))
        if path.hasSuffix("/") { path.removeLast() }
        if path.lowercased().hasSuffix(".git") { path.removeLast(4) }
        guard path.wholeMatch(of: /[A-Za-z0-9-]{1,39}\/[A-Za-z0-9._-]{1,100}/) != nil,
              !path.hasSuffix("/."), !path.hasSuffix("/..") else { return nil }
        return path
    }

    private var synthesis: URL { Self.synthesisFolder(in: vault) }

    /// Only this exact directory can cross the Vault boundary. Never adopt another folder via a link.
    private func isSynthesisFolder(_ folder: URL) throws -> Bool {
        guard folder.standardizedFileURL.path == synthesis.path else { return false }
        guard (try? folder.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) != true,
              folder.resolvingSymlinksInPath().path == synthesis.path else {
            throw Failure("The public repository must have its own folder, not a symbolic link.")
        }
        return true
    }

    public func connectSynthesis() throws -> Checkout {
        if FileManager.default.fileExists(atPath: synthesis.path) {
            return try inspect(synthesis)
        }
        return try clone(Self.synthesisRemote, into: synthesis)
    }

    private func allowed(_ folder: URL) throws -> URL {
        let url = folder.standardizedFileURL.resolvingSymlinksInPath()
        let path = url.path.lowercased() + "/"
        let protected = vault.path.lowercased() + "/"
        guard !path.hasPrefix(protected), !protected.hasPrefix(path),
              !path.contains("/aura_vault/") else {
            throw Failure("Use the standalone aura-synthesis folder or choose a repository outside the Vault.")
        }
        return url
    }

    public func clone(_ remote: String, into destination: URL) throws -> Checkout {
        guard Self.name(for: remote) != nil else { throw Failure("Enter a GitHub HTTPS or SSH clone URL.") }
        let folder: URL
        if try isSynthesisFolder(destination) {
            guard Self.name(for: remote)?.lowercased() == Self.synthesisName.lowercased() else {
                throw Failure("This Vault folder is reserved for the public aura-synthesis repository.")
            }
            folder = synthesis
        } else {
            guard Self.name(for: remote)?.lowercased() != Self.synthesisName.lowercased() else {
                throw Failure("Connect aura-synthesis in its dedicated Vault folder.")
            }
            folder = try allowed(destination)
        }
        guard !FileManager.default.fileExists(atPath: folder.path) else {
            throw Failure("That folder already exists. Connect it or choose another location.")
        }
        let scoped = folder.path == synthesis.path
        let flags = scoped ? ["--no-checkout", "--single-branch", "--no-tags"] : []
        try git(folder.deletingLastPathComponent(), ["clone", "--no-recurse-submodules"] + flags + ["--", remote, folder.path])
        if scoped {
            let repo = try inspect(folder)
            try validateHistory(repo, target: repo.head)
            try git(folder, ["checkout", "--no-recurse-submodules", repo.branch])
        }
        return try inspect(folder)
    }

    public func inspect(_ folder: URL) throws -> Checkout {
        let inVault = try isSynthesisFolder(folder)
        let root = try inVault ? synthesis : allowed(folder)
        let metadata = root.appending(path: ".git")
        if inVault {
            let values = try? metadata.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
            guard values?.isDirectory == true, values?.isSymbolicLink == false else {
                throw Failure("The existing aura-synthesis folder is not a standalone checkout. Its contents were left alone.")
            }
        }
        guard FileManager.default.fileExists(atPath: root.appending(path: ".git").path),
              URL(fileURLWithPath: try git(root, ["rev-parse", "--show-toplevel"])).resolvingSymlinksInPath().path == root.path else {
            throw Failure("Choose the top folder of a local Git checkout.")
        }
        // A linked worktree may sit outside the Vault while sharing its history.
        let common = try git(root, ["rev-parse", "--path-format=absolute", "--git-common-dir"])
        let history = URL(fileURLWithPath: common).resolvingSymlinksInPath()
        if inVault {
            guard history.path == metadata.path else { throw Failure("Shared Vault history cannot be connected.") }
        } else {
            _ = try allowed(history)
        }
        let remote = try git(root, ["remote", "get-url", "--all", "origin"])
        guard let name = Self.name(for: remote),
              try git(root, ["remote", "get-url", "--push", "--all", "origin"]) == remote else {
            throw Failure("Use one GitHub origin with matching fetch and push URLs and no embedded credentials.")
        }
        if inVault != (name.lowercased() == Self.synthesisName.lowercased()) {
            throw Failure("Only the dedicated Vault checkout can connect to \(Self.synthesisName).")
        }
        let branch = try git(root, ["branch", "--show-current"])
        guard !branch.isEmpty else { throw Failure("Check out a local branch first. HEAD is detached.") }
        let head = try git(root, ["rev-parse", "--verify", "HEAD"])
        let status = try git(root, ["status", "--porcelain", "--untracked-files=normal"])
        return Checkout(folder: root, name: name, branch: branch, head: head, dirty: !status.isEmpty, remote: remote)
    }

    private func validate(_ repo: Checkout, _ action: Action) throws {
        // Both preview and application pass here, including reviews created before a restart.
        guard try inspect(repo.folder) == repo else {
            throw Failure("The checkout changed. Refresh and review the branch again.")
        }
        if action == .pull && repo.dirty {
            throw Failure("Commit or stash local changes before pulling.")
        }
        let directory = try git(repo.folder, ["rev-parse", "--absolute-git-dir"])
        for marker in ["MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge", "sequencer"] {
            if FileManager.default.fileExists(atPath: URL(fileURLWithPath: directory).appending(path: marker).path) {
                throw Failure("Finish the Git operation in progress first.")
            }
        }
    }

    // A deleted file can still travel in an ancestor. Validate every reachable tree,
    // including merge parents, before publication or checkout.
    private func validateHistory(_ repo: Checkout, target: String) throws {
        guard repo.isPublicSynthesis else { return }
        let root = repo.folder
        guard try git(root, ["rev-parse", "--is-shallow-repository"]) == "false",
              !FileManager.default.fileExists(atPath: root.appending(path: ".git/info/grafts").path) else {
            throw Failure("A complete, unmodified Synthesis history is required.")
        }
        let trees = try git(root, ["log", "--format=%T", target, "--"]).split(separator: "\n")
        guard !trees.isEmpty else { throw Failure("Cannot verify Synthesis history.") }
        for tree in Set(trees) {
            let files = try git(root, ["ls-tree", "-rz", "--full-tree", String(tree)])
            for entry in files.split(separator: "\0") {
                let parts = entry.split(separator: "\t", maxSplits: 1)
                guard parts.count == 2,
                      parts[0].hasPrefix("100644 blob ") || parts[0].hasPrefix("100755 blob "),
                      parts[1] == "LICENSE" || parts[1].hasPrefix("recipes/"),
                      !parts[1].split(separator: "/").contains(where: { $0.hasPrefix(".") }) else {
                    throw Failure("Blocked a file outside the public scope, a hidden path or a link. " + Self.scopeNotice)
                }
            }
        }
    }

    /// Fetch only the selected branch. Never rely on a stale tracking ref for the review.
    public func review(_ repo: Checkout, action: Action) throws -> Review {
        try validate(repo, action)
        let root = repo.folder
        let ref = "refs/heads/" + repo.branch
        let tracking = "refs/remotes/origin/" + repo.branch
        let exists = try !git(root, ["ls-remote", "--heads", "origin", ref]).isEmpty
        if !exists && action == .pull { throw Failure("This branch does not exist on GitHub yet.") }
        var remoteHead: String?
        if exists {
            try git(root, ["fetch", "--no-tags", "--no-recurse-submodules", "origin", "+\(ref):\(tracking)"])
            remoteHead = try git(root, ["rev-parse", "--verify", tracking])
        }
        let target = action == .push ? repo.head : (remoteHead ?? repo.head)
        try validateHistory(repo, target: target)
        if let remoteHead {
            let base = action == .push ? remoteHead : repo.head
            if target == base { throw Failure("Already up to date.") }
            let common = try git(root, ["merge-base", repo.head, remoteHead])
            if common == target {
                throw Failure(action == .push ? "Pull the newer commits first." : "Your branch is ahead. Nothing to pull.")
            }
            guard common == base else {
                throw Failure("The branches have diverged. Reconcile them in Git before syncing.")
            }
        }
        let range = remoteHead.map { (action == .push ? $0 : repo.head) + ".." + target } ?? target
        guard let count = Int(try git(root, ["rev-list", "--count", range])) else {
            throw Failure("Could not count the commits.")
        }
        let log = try git(root, ["log", "-3", "--format=%h %s", range])
        return Review(action: action, checkout: repo, count: count, newBranch: !exists, target: target,
                      subjects: log.components(separatedBy: "\n"), remoteHead: remoteHead)
    }

    public static func validNewBranch(_ name: String) -> Bool {
        name.wholeMatch(of: /[A-Za-z0-9][A-Za-z0-9._-]{0,79}/) != nil &&
            !name.contains("..") && !name.hasSuffix(".lock") && !name.hasSuffix(".") && name != "HEAD"
    }

    public func apply(_ review: Review, newBranch: String? = nil) throws {
        let repo = review.checkout
        try validate(repo, review.action)
        try validateHistory(repo, target: review.target)
        switch review.action {
        case .push:
            if let newBranch {
                guard Self.validNewBranch(newBranch), newBranch != repo.branch, !review.newBranch else {
                    throw Failure("Choose a different, unused branch name.")
                }
            }
            let ref = "refs/heads/" + (newBranch ?? repo.branch)
            let current = try git(repo.folder, ["ls-remote", "--heads", "origin", ref])
            if newBranch != nil && !current.isEmpty {
                throw Failure("That branch already exists. Choose a new name.")
            }
            let expected = newBranch == nil ? review.remoteHead : nil
            guard current.split(separator: "\t").first.map(String.init) == expected else {
                throw Failure("GitHub changed. Review the push again.")
            }
            try git(repo.folder, ["-c", "remote.origin.mirror=false", "push", "--no-follow-tags",
                                  "--recurse-submodules=no", "origin", "\(repo.head):\(ref)"])
        case .pull:
            try git(repo.folder, ["merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", review.target])
        }
    }

    // Arguments never pass through a shell. Keep diagnostics (including URLs and credentials) out of chat.
    @discardableResult
    private func git(_ root: URL, _ args: [String]) throws -> String {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/git")
        process.arguments = ["-C", root.path, "-c", "core.fsmonitor=false", "-c", "submodule.recurse=false",
                             "-c", "core.hooksPath=/dev/null", "-c", "push.autoSetupRemote=false"] + args
        var env = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("GIT_") }
        env["GIT_NO_REPLACE_OBJECTS"] = "1"
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_SSH_COMMAND"] = sshCommand
        env["LC_ALL"] = "C"
        process.environment = env
        process.standardInput = FileHandle.nullDevice
        let pipe = Pipe()
        process.standardOutput = pipe
        // Keep SSH notices and progress out of machine-readable Git output.
        let diagnostics = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        guard FileManager.default.createFile(atPath: diagnostics.path, contents: nil, attributes: [.posixPermissions: 0o600])
        else { throw Failure("Cannot create temporary Git diagnostics.") }
        let errors = try FileHandle(forUpdating: diagnostics)
        try FileManager.default.removeItem(at: diagnostics)
        defer { try? errors.close() }
        process.standardError = errors
        do { try process.run() } catch { throw Failure("Install Git with Apple’s Command Line Tools.") }
        let timeout = DispatchWorkItem { if process.isRunning { process.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + 120, execute: timeout)
        defer { timeout.cancel() }
        var output = Data()
        while true {
            let chunk = pipe.fileHandleForReading.availableData
            if chunk.isEmpty { break }
            if output.count < 64 * 1024 { output.append(chunk) }
        }
        process.waitUntilExit()
        let text = String(decoding: output, as: UTF8.self).trimmingCharacters(in: .newlines)
        guard process.terminationStatus == 0 else {
            try errors.seek(toOffset: 0)
            let text = String(decoding: try errors.read(upToCount: 65536) ?? Data(), as: UTF8.self)
            if text.contains("GH013") || text.contains("GH006") || text.contains("protected branch") {
                throw Failure("GitHub requires a pull request or signed commits. Push a feature branch and open a pull request.")
            }
            if text.contains("403") || text.contains("Permission denied") || text.contains("Authentication failed") ||
                text.contains("terminal prompts disabled") || text.contains("Repository not found") {
                throw Failure("Check GitHub access and sign in to Git on this Mac. A browser login alone may not grant access.")
            }
            if text.contains("No such remote") { throw Failure("Set up a GitHub remote named origin first.") }
            if text.contains("Needed a single revision") { throw Failure("Create the first commit in Git before connecting.") }
            if text.contains("Could not resolve") || text.contains("connect to") { throw Failure("Check your network and try again.") }
            if text.contains("rejected") { throw Failure("GitHub rejected the push. Check branch rules and remote changes.") }
            throw Failure("Git could not finish. Check the checkout and Git access, then refresh.")
        }
        return text
    }
}
