# How Aura reaches a decision

13 December 2026 · Source baseline `2b9cb2a792f2660cfdeb2880fde4d9bd855225ee`

## Findings for the app owner

Aura combines model proposals with rules that determine what counts as evidence. The most consequential defects I reproduced occurred when the app interpreted a result. For example, a process could print the target word and exit with an error, and the word count could still pass. A reviewer could quote a passing verdict before disagreeing with it. An invalid goal criterion could disappear while the remaining criterion passed.

The revision changes how these results are judged and what the model is asked to check when evidence is weak. It keeps the configured models, inference effort, approval controls and existing retry limits. It introduces no new external calls or weight downloads. The observed improvement is in decision handling. Whether a given model writes better analyses or makes fewer mistakes on unseen requests remains unmeasured.

**Measured result.** In a targeted offline comparison, baseline Aura got both sides right on 2 of 13 decisive changes. The revision got 13 of 13. Both versions got 13 of 13 stable controls right. Cases were selected from the audit findings, so those fractions must not be extrapolated to ordinary traffic.

## Decision map

| Surface | What actually happens | Where to inspect |
|---|---|---|
| ChatView and Auto | The client sends text and optional engine/model choices. The server infers a role and considers loaded Workshop skills before an automatic coding handoff. The slash selection applies to one turn. Name and purpose matches expose tools. A model can request further capabilities. | [Server](../src/aura/server.py) `choose_turn_model`, [routing](../src/aura/model_routing.py) `infer_role`, [skill matching](../src/aura/chat_skills.py), [composer](../app/Sources/AuraUI/ChatSkillPicker.swift) |
| Aura’s model loop | A provider generates an answer or tool requests. LangGraph feeds back observations. The system prompt contains identity, permanent rules, user corrections, current skills and limits. Middleware handles interruptions, approvals, refusal, context fitting and repeated calls. Tool visibility alone confers no authority. | [Brain](../src/aura/brain.py) `persona`, `stream`, `_run_once`, [middleware](../src/aura/middleware.py), [provider options](../src/aura/model_settings.py) |
| Context and memory | Provider effort and context settings affect generation. Summarization compresses conversation history. Model advice uses observed fit and resource estimates. Neither a large window nor a summary proves a claim. Provider-specific thinking blocks are sanitized for replay. | [Brain](../src/aura/brain.py) `UsageAwareSummarizationMiddleware`, [model advice](../src/aura/model_advice.py), [corrections](../src/aura/corrections.py) |
| Intent | Resolve Why extracts stated purposes, obligations, prohibitions and selected conflicts offline. The host checks trace IDs, quoted source text, roots and coverage. Off, advisory and enforce modes differ. Ordinary conversation does not automatically receive an enforced trace. | [Intent validation](../src/aura/intent.py), [plans](../src/aura/intent_plans.py), [coverage](../src/aura/cfo.py), [Create bindings](../src/aura/neo_intent.py) |
| Planning | Triage may request one structured local proposal and a bounded retry. The ordinary fallback matches tools by cues. With intent binding, the server checks up to four routes, excludes blockers and ranks preferences, weakest proposed check, risk, work, comparable runtime and ID. The rank applies to proposals before execution. | [Triage](../src/aura/path_triage.py), [planner](../src/aura/path_planner.py), [reply parser](../src/aura/model_replies.py), [ranking](../src/aura/intent_routing.py) |
| Execution | Plans track prerequisites, evidence IDs, failure, retry, replan and escalation. A finished step can be unproven. Goal criteria and open gaps determine completion. Exact Python checks rely on authorized runs. | [Plan state](../src/aura/plans.py), [execution](../src/aura/tools/plans.py), [checks](../src/aura/path_checks.py) |
| Create | A blueprint proposes work and approved skills. Trinity plans against a read-only snapshot. Create receives authorized work and dispatches the chosen Developer. The workflow ledger binds stage transitions and reviewer evidence to workspace snapshots. Belief is a permission setting, not estimated correctness. | [Blueprints](../src/aura/neo_blueprints.py), [handoffs](../src/aura/neo_plan.py), [ledger](../src/aura/neo_workflow.py), [Belief](../src/aura/neo_belief.py) |
| Knowledge and reuse | Citation verification checks a local marker’s path and existence. Synthesis checks quotations, fingerprints, intent, revision lineage and explicit acceptance for reuse. Exact source matches establish provenance. They cannot settle whether a conclusion follows. | [Citation check](../src/aura/citations.py), [Synthesis](../src/aura/synthesis.py), [store](../src/aura/synthesis_store.py) |
| Workshop and recognized agents | Skills execute audited code in the skill sandbox. Recognized agent manifests describe capabilities. The registry does not create a model process for every record. Resolve Contradictions uses a pinned Resolve Why implementation and reported origin. It cannot autonomously inspect or edit a Vault with its current permissions. | [Skills](../src/aura/skills.py), [registry](../src/aura/agents.py), [Workshop](../src/aura/governor/workshop.py), [skill source](../skills/resolve_contradictions/skill.py) |

## Who reasons about what

The [role registry](../src/aura/neo_agents.py) defines eleven operational roles and two meta roles. The Claude Code crew definitions are generated from the nine roles other than Create and Trinity. Engine selection matters. A role shown by the app does not establish that it ran. The host also runs separate read-only review passes. Several roles may use the same underlying model, so agreement does not imply independent statistical evidence.

| Actor | Evidence question emphasized by this revision |
|---|---|
| Aura | When a request is ambiguous or a tool fails, which observable fact would change the answer? |
| Trinity | Which requirement does each check establish? Which assumption must be verified before dependent work? Review pending changes against evidence independently. |
| Trinity’s adviser | What alternative explanation remains plausible given the limited, masked evidence? The adviser has one call and no tools. |
| Create | What is the smallest authorized change and what nearby behavior must remain intact? |
| Guide | Which design assumption would change the recommendation? |
| Filter | Which source establishes the premise? |
| Analyst | Which downstream work depends on this prerequisite? |
| Dispatcher | Which acceptance test detects a missing dependency? |
| Guardian | Which operating boundary must stay intact when inputs change? |
| Chronicler | Which event supports the claimed result? |
| Adversary | Where does the diff depart from the agreed scope? |
| Auditor | Do evidence and approval refer to this revision? |
| Boundary Keeper | Could a displayed result be mistaken for an authorized action? |
| Goals reviewer | Does a specific project-level conflict warrant a block under the existing grounds? Ticket quality concerns stay in notes. |
| Developer and Workshop builder | Distinguish the competing causes, test the smallest fix and preserve an unaffected case. |
| System architect and architect | Governance and human alignment are meta roles. Their checks remain in the host and user approval flow. |

Implementation points include [role guidance](../src/aura/reasoning.py), [crew and review prompts](../src/aura/neo_agents.py), [Create](../src/aura/hol_agent.py), [Trinity](../src/aura/trinity_agent.py), [adviser](../src/aura/neo_consult.py), [Developer](../src/aura/developer/vault_tasks.py) and [builder](../src/aura/developer/workspace.py). The shared prompt helper adds evidence questions before the existing moral code and user corrections. The constitution is unchanged.

## Decisions changed

| Priority | Reproduced weakness or inspection finding | Revised behavior and limit |
|---|---|---|
| High | A nonzero exit, timeout or a refused result containing a target word could count as success. Prefix matching could treat `Exit code 01` as a pass. | Recognize execution headers before result checks. Nonzero and timeout fail. Malformed exit evidence is unproven. Zero exit alone still only establishes process completion. |
| High | Code could count empty regex matches and text in a truncation notice. A missing match in a clipped result could be reported as conclusive. | Count nonempty matches before the first omission. A shortfall on incomplete evidence is unproven. The clipped suffix cannot supply a count, a conservative choice. |
| High | A crew report could contain a verdict anywhere. Formal review could accept extra text on line one, multiple verdict lines, or a bare pass. | All surfaces use a single first-line parser. Repeated declaration lines are ambiguous. Formal passes also require an explanation beyond a note. An invalid decision supplies no passing evidence. A syntactically valid explanation can still be wrong. |
| High | Last-key-wins JSON, scalar lists, repeated handoff fields and duplicate step IDs could change the apparent plan. | Reject ambiguous data. Invalid model proposals get only the existing retry and fallback. Approval parsing refuses repeated fields. Earlier approved artifacts with repeated fields may need a fresh proposal. |
| High | A valid subset of goal checks could replace the entire goal. | An ordinary incomplete criterion list retains an explicit judged obligation. Enforced routing independently rejects malformed criteria. |
| Medium | A later step could appear feasible solely because it had some predecessor. A planned mutation could invalidate an already bound read. | Check transitive dependencies for the same literal path. Detect competing latest mutations and stale future reads before approval. A subsequent read of a changed path requires a fresh plan or a check on the mutation itself. |
| Medium | The card identified a winner without showing whether the decisive factor mattered. | Re-rank eligible routes without the winner. Show the next candidate, a tie, or lack of alternatives and the weakest proposed evidence. This reranking never dispatches a fallback. |
| Medium | Chat had retry limits but little guidance specific to uncertain or incomplete observations. | Inspect up to 32 recent messages, stop at the latest user request, and look for uncertainty in its first 8,192 characters. Failures, repeated failures and truncation select fixed guidance. Ordinary turns add none. No raw evidence is inserted in the system prompt by this code. |

The change protects the shared reasoning and plan modules under `src/aura/` from Create self-approval. This only affects change approval. It does not grant execution rights. Approval cards show the server’s existing intent summary in [PlanViews](../app/Sources/AuraUI/PlanViews.swift).

## Audit of the supplied research note

**Computability.** Penrose raised a question about computability without fixing the formal model. Exact membership in the Blum–Shub–Smale model differs from approximating a distance function with prescribed error. The BSS undecidability result is real. Infinite visual detail by itself is insufficient as an argument. Finite escape certifies an exterior point, while failure to escape within a chosen bound generally leaves membership unresolved. See the [2025 MFCS treatment of robust escape](https://drops.dagstuhl.de/storage/00lipics/lipics-vol345-mfcs2025/html/LIPIcs.MFCS.2025.79/LIPIcs.MFCS.2025.79.html).

**Conditional proof.** [Hertling’s theorem](https://doi.org/10.1002/malq.200310124) gives a sufficient condition for computability of the two-sided distance function. The supplied text’s “only if” reverses the implication. Aura should distinguish a sufficient check from a necessary condition and keep an unproven state when the evidence runs out.

**Learning from finite trajectories.** [Tjahjono and colleagues, Tables 2 and 4](https://arxiv.org/pdf/2509.00903) report different results by model and task. At four iterates KNN scores 95.8% on overall Mandelbrot classification and 91.2% on the boundary task. Random Forest scores 95.6% and 93.6%. MLP scores 94.9% and 82.5%. Overall classification is not a smooth-interior-only estimate. The size of the difference varies. These are predictive experiments on numerical examples. They do not establish exact membership, calibration under distribution shift or proficiency on general language tasks.

**Neuroscience.** The [Nature Communications study](https://www.nature.com/articles/s41467-021-25876-x) and [Dartmouth account](https://home.dartmouth.edu/news/2021/10/brain-networks-supporting-complex-thought-mirror-fractals) concern higher-order patterns in observed activity during coherent and scrambled stories. Self-similarity is an analogy. The study does not demonstrate a literal Mandelbrot recurrence, identify an optimal number of model passes or establish that copying a brain network would improve Aura.

**Boundary-focused inference.** I could not substantiate a primary publication for the exact “Mandelbrot Cognition Engine” name. The recurrence is useful as a design analogy only. Aura uses observable signals such as a conflicting verdict or incomplete result. A count of iterations is neither evidence strength nor a calibrated probability. No fractal arithmetic participates in approvals.

## GitHub audit

Reviewed [SophonticAI/Geometric-Reasoner-124M at df9caf5](https://github.com/SophonticAI/Geometric-Reasoner-124M/tree/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60). The recursive tree returned 332 entries without truncation. I traced the inference, generation, evaluation and verification paths, reviewed the model and data descriptions, and sampled the later reports. I did not retrain models, execute downloaded code, inspect every manuscript line, audit model weights, or reproduce provider calls.

### What the release does

1. The [PyTorch demo](https://github.com/SophonticAI/Geometric-Reasoner-124M/blob/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/demo/models/pytorch/sophontic_geometric_reasoning.py) builds inference batches with the answer withheld. The [chain forward implementation](https://github.com/SophonticAI/Geometric-Reasoner-124M/blob/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/demo/models/pytorch/holodiff/v5_chain_forward.py) fills four latent positions sequentially from preceding hidden states, then performs a fifth readout pass. The demo decodes one vocabulary argmax at an answer position. This is fixed-depth continuous feedback for a specific checkpoint. Aura’s normal tool interface does not expose equivalent embedding writes.
2. The [model guide](https://github.com/SophonticAI/Geometric-Reasoner-124M/blob/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/demo/models/README.md) distinguishes GPT-2’s restricted Boolean readout from the latent model’s language-head readout and the MLX baselines. Differences in training, input layout, readout, parsing and compute prevent attributing the entire score difference to recurrence alone.
3. The [pair generator](https://github.com/SophonticAI/Geometric-Reasoner-124M/blob/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/qsd_generators/minibench/pairs.py) includes symbolic checks and optional stable controls. The [scorer](https://github.com/SophonticAI/Geometric-Reasoner-124M/blob/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/perturbation_paradigm/scoring.py) checks both answers, separately counts parse abstentions and distinguishes required flips from required holds. An unobserved class should be reported as untested even when an implementation returns zero for a zero denominator.
4. The [upstream verifier](https://github.com/SophonticAI/Geometric-Reasoner-124M/blob/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/demo/evaluation/verify.py) checks packet hashes, identities, population balance and consistency with logged events. The [Arena](https://github.com/SophonticAI/Geometric-Reasoner-124M/blob/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/demo/README.md) plays recorded responses. Internal consistency cannot establish the origin of the predictions, independence of training examples or the correctness of every generated label.
5. [Paper 11](https://github.com/SophonticAI/Geometric-Reasoner-124M/blob/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/manuscripts/11.%20COMPARATIVE_BENCHMARK_REPORT.md) distinguishes a depth sweep, frozen demo and transfer evaluations. [Paper 14](https://github.com/SophonticAI/Geometric-Reasoner-124M/blob/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/manuscripts/14.%20Oracle-Driven%20Progressive%20Latent%20Internalisation.md) describes a separate staged training intervention. Their reported outcomes cannot be pooled into one accuracy number. This implementation uses an original paired test harness. The app bundles no upstream weights, code or data. The offline audit reads external JSONL separately. The release describes separate terms for code and records in its [license](https://github.com/SophonticAI/Geometric-Reasoner-124M/blob/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/LICENSE).

### Independent rescore of recorded predictions

The [data release](https://github.com/SophonticAI/Geometric-Reasoner-124M/tree/df9caf53b5a0f43f6fa61e9fd96b1a74fd497b60/demo/data) contains four pair-result files. I verified their Git blob IDs and the curriculum against the pinned tree. [The offline rescorer](../scripts/audit-minibench.py) checks file digests, unique IDs, curriculum binding and coverage. It compares both parsed predictions directly to the two answer keys. An unparsed answer fails its pair. All 15,000 recomputed pair outcomes agreed with the published flags. I did not independently parse raw generations.

| Recorded condition | Both correct, all levels | Both correct, level 10 | Pairs with an unparsed side, all levels |
|---|---:|---:|---:|
| Sophontic 124M | 3,000 / 3,000 | 300 / 300 | 0 |
| Foundation COCONUT | 1,814 / 3,000 | 126 / 300 | 77 |
| CoT | 739 / 3,000 | 82 / 300 | 35 |
| Vanilla GPT-2 | 31 / 3,000 | 1 / 300 | 0 |

Each of the ten API conditions covers only level 10, with 48–300 successful pairs out of 300. Two also scored 300. These are labels and results in the release. No independent API run was performed.

- Each of six families contributes 500 pairs, with 50 per level. All 3,000 are Boolean flips. Stability under irrelevant changes is unmeasured here.
- There are 5,934 distinct strings among 6,000 prompts and 2,967 distinct unordered prompt pairs. Reversed pairs reuse stimuli. Treating every row as independent would overstate the effective sample size.
- D3 has 500 True originals and 500 False edits. The other five families balance original labels. A system given family and side could exploit that pattern. This observation does not show that any evaluated model received side information.
- A general-purpose rollout would require held-out tasks, distractor-only edits, cases where abstaining is correct, prompt paraphrases, tool failures, conflicting sources and resource measurements on each deployed provider. The frozen packet alone cannot establish those capabilities.

### Reproduce the comparisons

From Aura’s root, run the scorecard with the current source and then the archived baseline. The baseline intentionally exits nonzero when a pair fails. The scorecard uses standard app functions and never executes an assertion, changes a file in the Vault or calls a provider.

```sh
PYTHONPATH=src .venv/bin/python scripts/check-reasoning.py
base=$(mktemp -d)
git archive 2b9cb2a src | tar -x -C "$base"
PYTHONPATH="$base/src" .venv/bin/python scripts/check-reasoning.py
.venv/bin/python -m pytest -q tests/test_reasoning.py
```

For a local checkout of the reviewed external revision, run `python3 scripts/audit-minibench.py /path/to/Geometric-Reasoner-124M`. It reads only the five pinned JSONL files and checks their SHA-256 digests.

The local scorecard’s decisive cases cover process exit, timeout, refusal, malformed assertion receipts, count validity, duplicate fields, nonfinite values, list shape, goal coverage, quotations, conflicting verdicts, scope and route blockers. The baseline passed refusal and route blockers. The controls include benign output, extra JSON structure, supplemental review text and a blocked third route. Passing requires both answers to be correct. [The tests](../tests/test_reasoning.py) additionally exercise live application logic with a scripted model, failure recovery, clipped evidence, dependency order, reviewer roles and approval scope.

## Remaining limits

- A model can ignore guidance. A successful process may check the wrong requirement. The current parser can recognize a declared verdict and require a reason, but cannot establish the truth of arbitrary prose.
- The uncertainty signals use English patterns and tool status. Some tools return plain text. A document that begins with an execution header can resemble a receipt. Structured tool outcomes would remove this ambiguity.
- Approval previews compare the current bounded candidate set. They do not search every valid plan. A later change to the inputs still requires revalidation.
- This audit covers the app’s operational decision paths, public research claims and selected external release artifacts. It cannot inspect proprietary provider internals, infer private reasoning or certify all possible user requests.
