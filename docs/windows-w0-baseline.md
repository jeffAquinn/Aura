# Aura on Linux: the baseline (Windows design, phase W0)

The server will run inside WSL2 on Windows, which is Linux. This is what the non-live suite does on Linux today, before any of phase W0's changes, and which ticket answers for each failure. The tickets are in the Vault (`Aura/docs/specs/windows-w0-tickets.md`); the design is `windows-design.md`, revision 3.

## The run

- Commit b828d32, 2026-12-24, with `scripts/verify-linux.sh tests`: Linux on ARM in a container on this Mac, Python 3.12, the locked dependencies, no network.
- **6,528 passed, 167 failed**, 65 deselected (`live`), in 18 minutes. The Mac gate on the same commit: 6,695 passed.
- The 16 tests of `tests/test_push_gate.py` hung until their `git push` was stopped by hand: the hook they install is a zsh script and the image has no zsh. T9 settles them.

Most of the server already runs on Linux. The failures come from a short list of causes.

## The failures, by cause

| Cause | Failures | Where | Ticket |
|---|---|---|---|
| macOS file flags: `st_flags` on a file's stat, and `os.chflags` | 70 | `personal_data.py`, reached from `test_sandbox_inputs`, `test_personal_data`, `test_sandbox` and others | T3 |
| `renameatx_np`, macOS's rename that refuses to replace | 15 | the no-clobber publish in the Vault writers | T3 |
| A file's creation time (`st_birthtime`), read by a test | 14 | `test_holds`, `test_lineage`, `test_lineage_chats`, `test_vault_map`, `test_moments`, `test_hol` | T4 for the code (the first-seen time); T9 names the tests that prove the macOS half |
| The Mac's ship gate: zsh scripts, and a git history the container doesn't have | 29 | `test_push_gate`, the `ship-from-clone.sh` and `verify-stamp.sh` tests, `test_spec_packets`, `test_source_mirror` | T9 |
| macOS paths: `/private/tmp`, Homebrew and `~/Library` places, where Docker and the coding engines are looked for | about 30 | `test_temp_cleanup`, `test_disk_caches`, `test_cleanup`, `test_sandbox` ("Docker isn't installed"), the Neo tests that need a terminal engine (`KeyError: 'terminal'`, "not ready in this HOL snapshot") | T2 |
| A tool the image lacks (`ps`), and the project not installed in it | 3 | `test_own_packages` and two more | T1's image, settled in T9 |
| The disk tells letter case apart: `chats/x.md` is not `Chats/x.md`, as it is on the Mac | 6 | `test_chats` (5), `test_skill_provenance` (1) | T3: the private folders must stay private under any spelling |
| Still to be read | about 15 | `test_trinity_agent` (12), and single tests in `test_models_tool`, `test_llama_server`, `test_speech`, `test_observer` | T3 or T9, once read |

The counts by cause are from the error line of each failure and overlap a little at the edges; the count by file below is exact.

## The failures, by file

| Failures | File |
|---|---|
| 44 | `tests/test_sandbox_inputs.py` |
| 16 | `tests/test_personal_data.py` |
| 15 | `tests/test_push_gate.py` |
| 13 | `tests/test_sandbox.py` |
| 12 | `tests/test_trinity_agent.py` |
| 12 | `tests/test_temp_cleanup.py` |
| 7 | `tests/test_lineage.py` |
| 5 | `tests/test_chats.py` |
| 4 | `tests/test_neo_plan_approval.py` |
| 4 | `tests/test_neo_belief.py` |
| 3 | `tests/test_observer.py` |
| 3 | `tests/test_neo_consult.py` |
| 3 | `tests/test_disk_caches.py` |
| 3 | `tests/test_cleanup.py` |
| 2 | `tests/test_neo_blueprint.py` |
| 2 | `tests/test_holds.py` |
| 2 | `tests/test_governor.py` |
| 2 | `tests/test_containment_demo.py` |
| 1 | `tests/test_vault_tasks.py` |
| 1 | `tests/test_vault_map.py` |
| 1 | `tests/test_speech.py` |
| 1 | `tests/test_spec_packets.py` |
| 1 | `tests/test_source_mirror.py` |
| 1 | `tests/test_skill_provenance.py` |
| 1 | `tests/test_skill_container_run.py` |
| 1 | `tests/test_own_packages.py` |
| 1 | `tests/test_neo_personal_data.py` |
| 1 | `tests/test_moments.py` |
| 1 | `tests/test_models_tool.py` |
| 1 | `tests/test_llama_server.py` |
| 1 | `tests/test_lineage_chats.py` |
| 1 | `tests/test_hol.py` |
| 1 | `tests/test_creative_path.py` |

## What phase W0 adds to this

- T4 (the first-seen time) and T7 (package provenance by architecture) change code the baseline passes on: both are needed for what the server must do on Linux, not for a failing test.
- T5 (a Vault on the wrong disk is refused) and T6 (the secrets backend is pinned) add refusals that don't exist yet.
- T8 gives each security inventory entry its proof on each platform, and T9 ends with the full suite passing on Linux here and on Ubuntu in CI, with every macOS-only test named and its reason given.

## After phase W0 (2026-12-25)

The same run, at the end of the phase: `scripts/verify-linux.sh tests`, Linux on ARM in a container on this Mac, no network.

- **6,801 passed, none failed, 58 skipped**, 65 deselected (`live`), in 9 minutes. The Mac gate at 2cfa109, just before this ticket: 6,853 passed and 3 skipped.
- Every skip has its reason, and `-rs` prints it. A test written for one kind of machine is named in a table, `MACHINE_TESTS` in `tests/conftest.py`, with the condition it needs; an entry that matches no test fails the run. The table is not every skip (corrected after Aura's review, 2026-12-25): a test file may also skip its own tests for what the machine lacks when it runs, which is how the voices (all of `tests/test_speech.py`), the macOS file flags, Docker, Ollama, the sign-ins and three Linux-only tests are skipped. Those print their reasons too, and the check for stale entries doesn't cover them.
- Since that review the provenance check for names that differ only by case compares the names and no longer asks the disk, so its test runs on Linux, and the skill-folder test is split so that only one assertion depends on the disk. Both are in `docs/security-platforms.toml`. The counts above are the run before those two changes; after them the same run gives 6,817 passed, none failed, 56 skipped.

| Skipped | Why |
|---|---|
| 16 | The Mac's ship gate: zsh scripts and git hooks that run where the work is shipped from (`tests/test_push_gate.py`; these hung the first run) |
| 13 | The Mac's creation time: the half of decision 6 that rests on a creation time the disk carries over a save. Linux's half is `tests/test_first_seen.py` |
| 14 | The Mac's neural voices (MLX) |
| 8 | A disk that ignores letter case: the test reaches a file by another spelling of its name. Linux's side is `tests/test_letter_case.py` |
| 2 | macOS file flags |
| 2 | A git checkout: the test reads this repository's history, which a copy of the working tree doesn't have |
| 3 | Something this machine doesn't have: Ollama installed, a Codex sign-in, Aura installed from its folder |

What changed between the two runs, by ticket: T2 (folders), T3 (the calls only macOS had), T4 (a hold's line from Aura's own record), T5 (a Vault on the wrong disk refused), T6 (the secrets store pinned), T7 (packages for this machine's architecture), T8 (`docs/security-platforms.toml`), T10 (removed files beside the Vault), and T9: the test image has a `docker` command that answers as Docker does when it isn't running, the Neo tests no longer depend on Docker being up, the run has a time limit, and CI runs it on every push (`.github/workflows/linux-suite.yml`, on x86-64).

Two controls still block a Windows release, and both need the app: placing or releasing a hold, and keeping real keys. What can only be shown on the PC is in `docs/windows-pc-setup.md`.
