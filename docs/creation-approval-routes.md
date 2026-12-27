# Creation approval routes

The table covers the approval surface, every HTTP grant in [the security inventory](security-routes.toml), and the custom server decision classified as a write. The links refer to this working tree. Only the chat card route consumes a chat approval. Each other workflow keeps its own controls.

| Request | Registered handler | Surface / operation |
| --- | --- | --- |
| `POST /v1/moments` | [moment_review](../src/aura/server.py#L1900) | moments / grant |
| `POST /v1/approvals` | [approvals](../src/aura/server.py#L2380) | approval / grant |
| `POST /v1/stop` | [stop](../src/aura/server.py#L2431) | approval / stop |
| `GET /v1/approvals/pending` | [pending_approval](../src/aura/server.py#L2712) | approval / response |
| `POST /v1/sandbox/pulls/requests/{request_id}` | [sandbox_pull_decide](../src/aura/server.py#L3648) | approval / grant |
| `POST /v1/hol/terminals/{terminal_id}/plan/acceptance` | [hol_terminal_acceptance](../src/aura/server.py#L3713) | session / grant |
| `POST /v1/hol/terminals/{terminal_id}/decide` | [hol_terminal_decide](../src/aura/server.py#L3757) | approval / grant |
| `POST /v1/hol/terminals/{terminal_id}/return` | [hol_terminal_return](../src/aura/server.py#L3779) | approval / handoff |
| `POST /v1/hol/terminals/{terminal_id}/send-back` | [hol_terminal_send_back](../src/aura/server.py#L3795) | approval / handoff |
| `POST /v1/hol/terminals/{terminal_id}/computer` | [hol_terminal_computer_move](../src/aura/server.py#L3821) | session / grant |
| `POST /v1/hol/terminals/{terminal_id}/belief` | [hol_terminal_belief](../src/aura/server.py#L3830) | session / grant |
| `POST /v1/hol/terminals/{terminal_id}/skills` | [hol_terminal_add_skill](../src/aura/server.py#L3838) | session / grant |
| `POST /v1/web/sites/requests/{request_id}` | [web_site_decide](../src/aura/server.py#L3856) | approval / grant |
| `POST /v1/hol/terminals/{terminal_id}/override` | [hol_terminal_override](../src/aura/server.py#L3899) | approval / grant |
| `POST /v1/hol/kept/{session_id}/decide` | [decide_kept_hol](../src/aura/server.py#L3952) | approval / grant |
| `POST /v1/hol/kept/{session_id}/discard` | [discard_kept_hol](../src/aura/server.py#L3963) | approval / write |
| `POST /v1/hol/terminals/{terminal_id}/stop` | [stop_hol_terminal](../src/aura/server.py#L3971) | approval / stop |
| `POST /v1/mcp/{server_id}/decide` | [decide_custom_server](../src/aura/server.py#L4414) | workshop / write |
| `POST /v1/tasks/{task_id}/decision` | [decide](../src/aura/server.py#L4485) | workshop / grant |

## Chat answers outside the table

[Mac](../app/Sources/AuraKit/AuraClient.swift#L602) and [Windows](../windows/Aura.Core/Requests.cs#L19) send a card ID and one decision per action. The [server](../src/aura/server.py#L2415) and [Slack](../src/aura/connections/remote.py#L255) call [Aura.resume](../src/aura/brain.py#L3137) directly. A new comprehension requirement must cover those calls too. The test-only decision format has no authority on these routes.

The [terminal](../src/aura/main.py#L93) and [synchronous chat](../src/aura/brain.py#L3288) use [answer_displayed](../src/aura/brain.py#L3256). It checks the original card before each question and passes its ID to [resume](../src/aura/brain.py#L3265). A replaced or withdrawn request stops the remaining prompts and produces a generic notice. Interrupting an individual terminal question counts as a denial for that question. The [offline tests](../tests/test_creation_callers.py) exercise scripted interleavings. They do not establish that all concurrent access is serialized.

Separate decisions include [plan review](../src/aura/tools/plans.py#L582), [dropped files](../src/aura/dropped_files.py#L142), [Moments](../src/aura/moments/review.py#L138) and [Neo’s decision tool](../src/aura/developer/decide_mcp.py). See the inventory for non-HTTP paths and cancellation rules. This map does not certify a production consent mechanism.
