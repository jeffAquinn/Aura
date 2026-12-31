# How this repository is kept

Aura is one codebase with an app for each platform. This page says where each platform's code is, how work reaches `main`, how releases are named, and what a download may hold. The list of paths is `docs/platforms.toml`; `tests/test_platform_separation.py` checks it on every run of the gate.

## One repository, three kinds of path

| Kind | Where | Who needs it |
|---|---|---|
| Shared | `src/`, `contract/`, `tests/`, `docs/`, `skills/`, most of `scripts/` | Both platforms. The server is the same code on each. |
| Aura for Mac | `app/` and the scripts that build and sign it | The Mac only |
| Aura for Windows | `windows/`, the `scripts/pc-*.sh` and `scripts/verify-windows-*.sh` scripts, the `docs/windows-*.md` pages | Windows only |

The platforms are kept apart by folder, not by branch. A platform's build files and workflows never name the other platform's paths, and the test fails if one does. A comment may still point at the matching code on the other side. A new script or page whose name fits one of the patterns above belongs to that platform without an edit to the map.

## Branches

- `main` is the only line of the product. It always passes the gate (`scripts/verify.sh`), and every release of either platform is built from it.
- Work happens on short-lived branches that are merged into `main` and then deleted.
- `windows` is the PC's work branch. It holds what can only be made or proved on the PC: work in progress on the Windows app, and the proofs in `proofs/<commit>/`. It is never a download, and nobody installs from it.
- A change to shared code made on `windows` is reviewed on the Mac, where the full gate runs, and ships to `main` from there. The PC then merges `main` back. Shared code doesn't stay different between the two branches for longer than that review takes.
- History on `main` is never rewritten. A work branch's history may be, to take a personal detail out of a proof (a user name, a host name, a disk's identifier). Say so in the next commit's message.

## Tags and releases

- A release tag begins with its platform and a version: `mac-v1.0.0` for Aura for Mac, `windows-v1.0.0` for Aura for Windows. Any other tag is a milestone of reviewed work and not a release. `windows-w2-client` and `windows-w0-server-on-linux` are milestones.
- Tags are annotated, made on `main` after Aura's review and the owner's word.
- Each platform's release holds only that platform's packaged download.
- GitHub adds "Source code" archives to every release by itself, and those hold the whole repository, both platforms included. The packaged download is the one to point people at.

## What a download may hold

- A download for one platform is built from the shared paths and that platform's own paths in `docs/platforms.toml`, and from nothing under the other platform's.
- A release workflow is listed in the map under its platform, never as shared. The test then reads it, and fails if it names a path of the other platform.
- The test can't see a workflow that packs the whole checkout, since that names no path. So a packaging step takes its file list from the map, and comes with its own test that reads the archive it made.
- Neither download exists yet. Aura for Mac is built from source today (the README's Run section). Aura for Windows is in development. Each packaged download is its own ticket: the Mac's needs a Developer ID to sign and notarise the app, and the Windows app needs an installer.

## Line endings

`.gitattributes` stores and checks out text with LF on every machine. Outside code in `app/Vendor/` and the PC's proofs are kept byte for byte.

## Settings on GitHub

These are the owner's to set, and nothing in the repository can check them:

- Protect `main` against force pushes and deletion.
- Don't require status checks on `main` while `scripts/ship-from-clone.sh` pushes to it directly. GitHub refuses a direct push of a commit whose required checks haven't run yet, so that setting would block every ship. The gate on the Mac and the pre-push hook do that job; the `Linux suite` and `Windows core` workflows then run on the pushed commit.
- Leave `windows` open to force pushes for the PC's work.
- Keep push protection for secrets on.
