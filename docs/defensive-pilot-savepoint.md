# Defensive pilot save point · December 20, 2026

Resume from the commit containing this file, based on `51b795a`. Check `git status -sb` and `git log -3 --oneline` before proceeding. Preserve other agents' changes. The operator guide and example cards are in [defensive-pilot.md](defensive-pilot.md).

User scope is a working, supervised defensive pilot without changing the Vault or personal settings. Keep the installed model and engine choices. No external submissions, vulnerability hunts, financial actions, account changes or automatic knowledge ingestion. Aura's architect requested an explicit inbound scope card, strict exclusion of production and a halt for incompatible tasks.

* Developer dispatch now prepares a mandatory Defensive Analysis instruction and records the requirement. The connection probe keeps its exact protocol. There is no proof of model compliance from that event alone.
* `src/aura/agency/` implements a Python console with local synthetic qualification, human-attested Neo and Trinity answers, scope and delivery review, one active job, evidence-bound closure, effort and financial reporting, and three private record views. No native UI change.
* The paid review gate reads two JUnit XML reports (`review SCOPE review.json --before … --after …`) and derives the regression proof itself: a test failed before, every test passes after, none went missing. The typed `regression_passed` flag is gone and is rejected. The ledger keeps report digests and counts only.
* Aura reviewed that change in chat on Gemma 4 (December 20): it closes her Proof of Compliance finding for the paid gate. Her remaining point is provenance: the console can't tell where a report came from, so a forged before report would pass. The operator attests to both runs. Tying a report to one authentic run (a signed digest or a task identifier inside the report) is the next bounded task, not part of this one.
* Still open, and disclosed in the guide: the Developer dispatch records that Defensive Analysis was required, not that the engine did it.
* One disposable local Gemma exercise scored 20/20. No real qualification persisted. Neo and Trinity have not been qualified. Revenue remains locked. Do not use the assisted research replay as qualification.
* The integration selection below passed 1,215 with 14 live tests excluded, and the focused suite passed 32, including the guide's example cards. Ruff is clean on the new files.

Verification commands from the root

```sh
uv run pytest -q tests/test_agency_pilot.py tests/test_developer.py tests/test_hol*.py tests/test_neo*.py tests/test_trinity*.py tests/test_vault_tasks.py tests/test_governor.py --basetemp /private/tmp/aura-pytest-defense-pilot-1220 -p no:cacheprovider
uv run python -B -m unittest discover -s research/agency
uv run python -m aura.agency --help
```

Next steps, in the user's order: run the real Phase A qualification for Aura, Neo and Trinity (an operator sits at the terminal for the last two), then report provenance. Nothing here deploys, submits or pays.
