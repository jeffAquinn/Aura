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
