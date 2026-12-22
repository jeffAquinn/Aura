#!/bin/sh
# NEO-006/007/008/009: run Neo contracts without allowing silent skips.
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
RESULT_DIR="${NEO_CI_RESULTS_DIR:-$ROOT/.build/ci}"
RESULT_FILE="$RESULT_DIR/neo-boundary.junit.xml"
mkdir -p "$RESULT_DIR"

cd "$ROOT"
uv run pytest -q --strict-config --strict-markers \
  tests/test_meta_roles.py tests/test_ci_gate.py tests/test_role_parity.py \
  tests/test_persona_schema_lock.py \
  tests/test_security_routes.py \
  tests/test_neo_workflow.py \
  tests/test_hol_agent.py::test_neo_snapshot_is_the_whole_vault_minus_protected_paths \
  tests/test_hol_agent.py::test_unreviewed_neo_changes_survive_stop_and_a_restart_then_apply_on_approval \
  tests/test_verify_check.py::test_the_check_container_has_no_network_no_credentials_and_a_throwaway_copy_of_the_workspace \
  tests/test_trinity_agent.py::test_files_changed_in_the_vault_reach_trinity_at_vault_now_and_neos_copy_is_untouched \
  tests/test_live_messages.py::test_the_inbox_long_polls_and_shows_the_model_each_message_once \
  tests/test_wisdom.py::test_an_edit_is_reindexed_and_a_stale_cache_is_never_served \
  tests/test_knowledge_search.py::test_the_snippet_is_the_matching_section_not_the_table_of_contents \
  tests/test_computer.py::test_without_an_approved_grant_every_action_is_refused \
  tests/test_web_reader.py::test_argv_reaches_only_the_given_hosts_through_its_own_proxy \
  tests/test_registry_lookup.py::test_the_client_follows_no_redirect_ignores_proxies_and_has_a_ten_second_limit \
  tests/test_verification_report.py \
  --junitxml="$RESULT_FILE"
uv run python scripts/check-junit-no-skips.py "$RESULT_FILE"
