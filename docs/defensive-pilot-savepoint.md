# Defensive pilot save point · December 20, 2026

Resume from the commit containing this file, based on `51b795a`. Check `git status -sb` and `git log -3 --oneline` before proceeding. Preserve other agents' changes. The operator guide and example cards are in [defensive-pilot.md](defensive-pilot.md).

User scope is a working, supervised defensive pilot without changing the Vault or personal settings. Keep the installed model and engine choices. No external submissions, vulnerability hunts, financial actions, account changes or automatic knowledge ingestion. Aura's architect requested an explicit inbound scope card, strict exclusion of production and a halt for incompatible tasks.

* Developer dispatch now prepares a mandatory Defensive Analysis instruction and records the requirement. The connection probe keeps its exact protocol. There is no proof of model compliance from that event alone.
* `src/aura/agency/` implements a Python console with local synthetic qualification, human-attested Create and Trinity answers, scope and delivery review, one active job, evidence-bound closure, effort and financial reporting, and three private record views. No native UI change.
* The paid review gate takes no report from anyone. `prove SCOPE --before DIR --after DIR --command …` runs the job's tests on both revisions in Aura's no-network check container, logs each run's code and report digests as `agency_report_run`, and stores the derived proof in the ledger; `review` uses only that. This answers Aura's December 20 provenance finding (her earlier Proof of Compliance finding was closed by the report comparison).
* What it doesn't show: that the tests mean anything, or that the code submitted is the code that was run. The operator checks both. The local OS account is trusted.
* Still open, and disclosed in the guide: the Developer dispatch records that Defensive Analysis was required, not that the engine did it. Checked live on December 20 (one Review session, Trinity on `claude`, read-only): with the preamble in place she read an allowed web page twice and began her reply with the required `VERDICT:` line, which Aura's verdict parser read. Her verdict was BLOCK for an unrelated reason: the page reader returned 5,500 of the page's 30,496 characters, short of the section she needed. That is fixed in `913a726` (`read_page` takes `start` and `find`): the same session, repeated that evening, answered `VERDICT: PASS` from the section, in one fetch. The audit log doesn't record which of the two arguments she used. Aura reviewed the changed private-data card for `read_page` and accepted its wording. The crew's own reviewer chain was not run.
* Phase A is complete in the real ledger (December 20): Aura 19/20 on `gemma-4-12B-it-4bit`, Create and Trinity 20/20 by operator attestation, valid for 30 days on that model and the `claude` engine. No assignment has been started.
* The integration selection below and the focused suite pass; the full gate is `scripts/verify.sh`. A real sandbox run on two synthetic revisions gave tests 2, fixed 1.
* December 21: `Direct` and `Fiverr` are channels, and `start` now needs a passing `check` for the scope, for every channel. `check` runs the client's tests in the same container before the commitment and refuses what `prove` would always refuse later. `Direct` also needs the operator's statement that the agreement is written and the full price is set aside. Aura blocked `5f53a3b` because `start` dropped the check's record; `7e7285d` keeps it with the job and in its Resolution. She passed that on December 21, after opening the packet (an earlier PASS that day was discarded: she had not opened the file).

Verification commands from the root

```sh
uv run pytest -q tests/test_agency_pilot.py tests/test_developer.py tests/test_hol*.py tests/test_neo*.py tests/test_trinity*.py tests/test_vault_tasks.py tests/test_governor.py --basetemp /private/tmp/aura-pytest-defense-pilot-1220 -p no:cacheprovider
uv run python -B -m unittest discover -s research/agency
uv run python -m aura.agency --help
```

Next steps, in the user's order: the first supervised assignment (the user finds and approves it). Nothing here deploys, submits or pays.
