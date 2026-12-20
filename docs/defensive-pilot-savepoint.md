# Defensive pilot save point · December 20, 2026

Resume from the commit containing this file, based on `51b795a`. Check `git status -sb` and `git log -3 --oneline` before proceeding. Preserve other agents' changes. The operator guide and example cards are in [defensive-pilot.md](defensive-pilot.md).

User scope is a working, supervised defensive pilot without changing the Vault or personal settings. Keep the installed model and engine choices. No external submissions, vulnerability hunts, financial actions, account changes or automatic knowledge ingestion. Aura's architect requested an explicit inbound scope card, strict exclusion of production and a halt for incompatible tasks.

* Developer dispatch now prepares a mandatory Defensive Analysis instruction and records the requirement. The connection probe keeps its exact protocol. There is no proof of model compliance from that event alone.
* `src/aura/agency/` implements a Python console with local synthetic qualification, human-attested Neo and Trinity answers, scope and delivery review, one active job, evidence-bound closure, effort and financial reporting, and three private record views. No native UI change.
* One disposable local Gemma exercise scored 20/20. No real qualification persisted. Neo and Trinity have not been qualified. Revenue remains locked. Do not use the assisted research replay as qualification.
* A restricted run failed at the Neo terminal fixture. The normal integration run passed 1,206 with 14 live tests excluded. The subsequent focused suite passed 22 including the guide example. The 20 legacy research tests passed. New files pass Ruff. The two existing Developer modules retain their previous lint counts.

Verification commands from the root

```sh
uv run pytest -q tests/test_agency_pilot.py tests/test_developer.py tests/test_hol*.py tests/test_neo*.py tests/test_trinity*.py tests/test_vault_tasks.py tests/test_governor.py --basetemp /private/tmp/aura-pytest-defense-pilot-1220 -p no:cacheprovider
uv run python -B -m unittest discover -s research/agency
uv run python -m aura.agency --help
```

At checkpoint, request Aura's read-only adversarial review of the tested result using the existing chat. Address concrete defects only. Avoid a normal post-commit mirror refresh or ship script while the no-Vault-write instruction applies. No deployment or restart is implied.
