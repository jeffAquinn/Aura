import AppKit
import AuraKit
import SwiftUI

struct GitHubMenu: View {
    let vaultPath: String?
    // An absent preference follows the active Vault. An explicit empty string stays disconnected.
    @AppStorage("gitHubCheckoutPath") private var selection: String?
    private var vault: URL {
        vaultPath.map { URL(fileURLWithPath: $0) }
            ?? FileManager.default.homeDirectoryForCurrentUser.appending(path: "Documents/Aura_Vault")
    }
    var path: String { selection ?? GitHubRepository.synthesisFolder(in: vault).path }

    init(vaultPath: String?, preferences: UserDefaults = .standard) {
        self.vaultPath = vaultPath
        _selection = AppStorage("gitHubCheckoutPath", store: preferences)
    }

    func disconnect() {
        selection = ""
    }

    @State private var presented = false
    @State private var checkout: GitHubRepository.Checkout?
    @State private var review: GitHubRepository.Review?
    @State private var busy: String?
    @State private var unseenResult = false
    @State private var message: String?
    @State private var problem = false
    @State private var useBranch = false
    @State private var branchName = ""
    @State private var compareURL: URL?
    @State private var cloning = false
    @State private var remote = GitHubRepository.synthesisRemote

    static let mark: NSImage? = {
        if let url = Bundle.main.url(forResource: "GitHub", withExtension: "svg") {
            return NSImage(contentsOf: url)
        }
        #if DEBUG
        // SwiftPM previews and snapshot tests run outside the signed app bundle.
        let source = URL(fileURLWithPath: #filePath)
        let root = (0..<4).reduce(source) { url, _ in url.deletingLastPathComponent() }
        return NSImage(contentsOf: root.appending(path: "assets/GitHub.svg"))
        #else
        return nil
        #endif
    }()

    var body: some View {
        Button {
            if !presented && busy == nil {
                if !unseenResult {
                    review = nil
                    cloning = false
                }
                if !path.isEmpty && !unseenResult { refresh() }
                unseenResult = false
            }
            presented.toggle()
        } label: {
            Group {
                if let mark = Self.mark {
                    Image(nsImage: mark).renderingMode(.template).resizable().scaledToFit()
                        .frame(width: 16, height: 16)
                } else {
                    Image(systemName: "point.3.connected.trianglepath.dotted").font(.system(size: 15))
                }
            }
            .foregroundStyle(.primary.opacity(0.72))
            .frame(width: 24, height: 24)
            .contentShape(.rect)
            .overlay(alignment: .topTrailing) {
                if busy != nil { ProgressView().controlSize(.mini) }
                else if unseenResult { Circle().fill(problem ? Color.orange : Color.accentColor).frame(width: 6, height: 6) }
            }
        }
        .buttonStyle(.plain)
        .fixedSize()
        .accessibilityLabel("GitHub")
        .help("GitHub · " + (checkout?.name ?? (selection == nil ? "aura-synthesis · Public" : "Connect a repository")))
        .onChange(of: vaultPath) {
            if selection == nil {
                checkout = nil
                review = nil
                if presented && busy == nil { refresh() }
            }
        }
        .popover(isPresented: $presented, arrowEdge: .top) { panel }
    }

    private var showsPublic: Bool {
        if cloning {
            return GitHubRepository.name(for: remote)?.lowercased() == GitHubRepository.synthesisName.lowercased()
        }
        return checkout?.isPublicSynthesis ?? (selection == nil)
    }

    var panel: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("GitHub").font(.headline)
                if showsPublic {
                    Label("Public", systemImage: "globe")
                        .font(.caption.weight(.semibold))
                        .padding(.horizontal, 7).padding(.vertical, 3)
                        .background(.quaternary, in: Capsule())
                }
                Spacer()
                if !path.isEmpty && review == nil && !cloning {
                    Button { refresh() } label: { Image(systemName: "arrow.clockwise") }
                        .buttonStyle(.plain).help("Refresh local status").accessibilityLabel("Refresh local status")
                }
            }
            if cloning {
                Text("Clone a GitHub repository").font(.subheadline.bold())
                TextField("HTTPS or SSH clone URL", text: $remote)
                    .textFieldStyle(.roundedBorder).accessibilityLabel("GitHub clone URL")
                Text("Choose a parent folder. Aura will create a new folder for this repository.")
                    .font(.callout).foregroundStyle(.secondary)
                HStack {
                    Button("Cancel") { cloning = false; message = nil }
                    Spacer()
                    Button("Choose Location…") { selectFolder(clone: true) }
                        .disabled(GitHubRepository.name(for: remote) == nil)
                        .buttonStyle(.borderedProminent)
                }
            } else {
                if let checkout {
                    repository(checkout)
                } else {
                    Text(path.isEmpty ? "No repository connected" : (selection == nil ? GitHubRepository.synthesisName : "Repository unavailable"))
                        .font(.body.bold())
                    Text(path.isEmpty ? "Choose a trusted local checkout or clone a repository from GitHub." : path)
                        .font(.callout).foregroundStyle(.secondary).lineLimit(3).truncationMode(.middle)
                }
                if showsPublic {
                    Label(GitHubRepository.scopeNotice, systemImage: "folder")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let review {
                    confirmation(review)
                } else {
                    Divider()
                    if selection != nil && checkout?.isPublicSynthesis != true {
                        Button("Connect aura-synthesis · Public") {
                            perform("Connecting to aura-synthesis…") { git in
                                let repo = try await git.connectSynthesis()
                                selection = nil
                                checkout = repo
                            }
                        }.buttonStyle(.plain).foregroundStyle(.tint)
                    }
                    HStack {
                        Button(path.isEmpty ? "Connect Folder…" : "Switch…") { selectFolder(clone: false) }
                        Button("Clone…") { message = nil; cloning = true }
                        Spacer()
                        if !path.isEmpty {
                            Button("Disconnect") {
                                compareURL = nil
                                disconnect()
                                checkout = nil
                                message = nil
                            }
                            .buttonStyle(.plain).foregroundStyle(.tint).help("Forget this connection. Local files stay in place.")
                        }
                    }.controlSize(.small)
                }
            }
            if let compareURL {
                Link("Compare and open pull request ↗", destination: compareURL)
            }
            if let busy {
                HStack { ProgressView().controlSize(.small); Text(busy) }
            } else if let message {
                Label(message, systemImage: problem ? "exclamationmark.triangle" : "checkmark.circle")
                    .font(.callout).foregroundStyle(problem ? Color.orange : Color.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityElement(children: .combine)
            }
        }
        .disabled(busy != nil)
        .frame(width: 304, alignment: .leading)
        .padding(16)
    }

    @ViewBuilder private func repository(_ repo: GitHubRepository.Checkout) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Link(destination: repo.webURL) {
                HStack(spacing: 5) {
                    Text(repo.name).fontWeight(.semibold).lineLimit(1).truncationMode(.middle)
                    Image(systemName: "arrow.up.right").font(.caption)
                }
            }.help("Open \(repo.name) on GitHub")
            Label(repo.branch, systemImage: "arrow.triangle.branch")
                .lineLimit(1).truncationMode(.middle).help(repo.branch)
            Button { NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: path) } label: {
                Label(path, systemImage: "folder").font(.caption).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.middle)
            }.buttonStyle(.plain).help(path)
        }
        if review == nil {
            HStack {
                ForEach([GitHubRepository.Action.pull, .push], id: \.rawValue) { action in
                    Button {
                        perform("Checking GitHub…") { git in
                            useBranch = false
                            branchName = ""
                            let preview = try await git.review(repo, action: action)
                            useBranch = repo.isPublicSynthesis && action == .push && repo.branch == "main" && !preview.newBranch
                            review = preview
                        }
                    } label: {
                        Label(action.rawValue + "…", systemImage: action == .pull ? "arrow.down" : "arrow.up")
                            .frame(maxWidth: .infinity)
                    }
                    .disabled(action == .pull && repo.dirty)
                }
            }.controlSize(.large)
            Text(repo.dirty ? "Local edits stay private. Commit or stash them before pulling."
                 : (repo.isPublicSynthesis ? "Push committed changes to a branch and open a pull request for main." : "Pull fast-forwards only. Push sends existing commits."))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    @ViewBuilder private func confirmation(_ preview: GitHubRepository.Review) -> some View {
        Divider()
        let verb = preview.action.rawValue
        Text("\(verb) \(preview.count) commit\(preview.count == 1 ? "" : "s")?").font(.headline)
        if preview.newBranch {
            Text("This creates a branch on GitHub and sends its entire history.").foregroundStyle(.orange)
        } else if preview.action == .push {
            Toggle("Push to a new branch for a pull request", isOn: $useBranch)
                .toggleStyle(.checkbox)
            if useBranch {
                TextField("New branch name", text: $branchName).textFieldStyle(.roundedBorder)
                Text("Your local branch stays unchanged. Use letters, numbers, dots, underscores or hyphens.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        VStack(alignment: .leading, spacing: 4) {
            ForEach(preview.subjects, id: \.self) { Text($0).lineLimit(2).font(.callout.monospaced()) }
            if preview.count > 3 { Text("+ \(preview.count - 3) more").foregroundStyle(.secondary) }
        }
        HStack {
            Button("Cancel") { review = nil }.keyboardShortcut(.cancelAction)
            Spacer()
            Button(verb) {
                let destination = useBranch ? branchName : nil
                review = nil
                perform(verb == "Push" ? "Pushing…" : "Pulling…") { git in
                    try await git.apply(preview, newBranch: destination)
                    if let destination {
                        let repo = preview.checkout
                        let relative = "compare/" + repo.branch + "..." + destination
                        compareURL = repo.webURL.appending(path: relative)
                    }
                    checkout = try await git.inspect(preview.checkout.folder)
                    message = "\(verb) complete · \(preview.target.prefix(8))"
                }
            }.buttonStyle(.borderedProminent)
            .disabled(useBranch && (!GitHubRepository.validNewBranch(branchName) || branchName == preview.checkout.branch))
        }
    }

    private func refresh() {
        let folder = URL(fileURLWithPath: path, isDirectory: true)
        checkout = nil
        let useDefault = selection == nil
        perform(useDefault ? "Connecting to aura-synthesis…" : "Reading checkout…") { git in
            checkout = try await (useDefault ? git.connectSynthesis() : git.inspect(folder))
        }
    }

    private func selectFolder(clone: Bool) {
        let picker = NSOpenPanel()
        picker.canChooseFiles = false
        picker.canChooseDirectories = true
        picker.canCreateDirectories = true
        picker.prompt = clone ? "Clone Here" : "Connect"
        picker.message = clone ? "Choose the parent folder for the new checkout." : "Choose a trusted GitHub checkout with an origin remote."
        guard picker.runModal() == .OK, let folder = picker.url else { presented = true; return }
        presented = true
        perform(clone ? "Cloning…" : "Connecting…") { git in
            let repo: GitHubRepository.Checkout
            if clone, let name = GitHubRepository.name(for: remote)?.split(separator: "/").last {
                repo = try await git.clone(remote, into: folder.appending(path: String(name)))
            } else {
                repo = try await git.inspect(folder)
            }
            selection = repo.folder.path
            checkout = repo
            cloning = false
        }
    }

    private func perform(_ title: String, operation: @escaping @MainActor (GitHubRepository) async throws -> Void) {
        guard busy == nil else { return }
        let vault = self.vault
        compareURL = nil
        busy = title
        message = nil
        problem = false
        Task {
            defer {
                busy = nil
                unseenResult = !presented && message != nil
            }
            do { try await operation(GitHubRepository(vault: vault)) }
            catch { problem = true; message = error.localizedDescription }
        }
    }
}
