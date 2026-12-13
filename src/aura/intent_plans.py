"""Bridge between the isolated resolver and ordinary Aura Plans. No Developer or Neo dispatch."""

import graphlib
import json

from aura import cfo, intent, intent_routing
from aura.intent_store import IntentStore, digest, file_identity
from aura.plans import PlanError, make
from aura.synthesis import Synthesis
from aura.tools.vault import VaultError


def _ancestors(decision):
    """Transitive prerequisites on the already validated DAG."""
    ancestors = {}
    for key in graphlib.TopologicalSorter(decision["dependencies"]).static_order():
        parents = decision["dependencies"][key]
        ancestors[key] = set(parents).union(*(ancestors[parent] for parent in parents))
    return ancestors


def _prior_change(plan, decision, ancestors, step, name):
    """Infer the latest path mutation from dependencies, never from unrelated earlier steps."""
    changes = {key for key in ancestors[step.id] if decision["files"][key] == [name]
               and plan.steps[key].tool in {"write_file", "delete_path", "create_folder"}}
    latest = changes.difference(*(ancestors[key] for key in changes))
    if len(latest) > 1:
        raise PlanError([f"Order competing changes to {name} before {step.id}."])
    return plan.steps[latest.pop()].tool if latest else None


def shape(plan):
    """Fields a user approved. Execution status and evidence change independently."""
    return digest(
        [
            plan.goal,
            plan.criteria,
            plan.gaps,
            [[s.id, s.does, s.tool, s.done_when, s.after, s.check] for s in plan.steps.values()],
        ]
    )


class IntentPolicy:
    def __init__(self, settings, manager, audit, state, vault):
        self.mode = settings.intent_mode
        if self.mode not in {"off", "advisory", "enforce"}:
            raise ValueError("AURA_INTENT_MODE must be off, advisory or enforce")
        self.manager = manager
        self.vault = vault
        self.state = state
        self.records = IntentStore(settings.data_dir, digest(str(settings.vault_dir.resolve()))[:24], audit)

    def intake(self, text, prior=None, answer=""):
        """A clarification must target the latest revision of the original question."""
        if prior:
            base = self.records.current(prior)
            if text != base["sources"]["target"] or not answer.strip():
                raise ValueError("Clarify the existing objective or start a new trace")
        record = intent.resolve(
            self.manager,
            text,
            trace=prior["trace"] if prior else None,
            revision=prior["revision"] + 1 if prior else 1,
            previous=prior["digest"] if prior else "",
            context=answer,
            masker=self.records.audit.masker,
        )
        return self.records.save(record, prior["digest"] if prior else ""), record

    def question(self, thread, ref, result):
        """Only an absent purpose can be settled by appending context."""
        issue = next((i for i in result["Conflict_Report"] if i["blocking"]), None)
        if not issue or issue["evidence"] != "Purpose unconfirmed.":
            question = issue["question"] if issue else "Which constraint should change?"
            if issue and issue["kind"] == "unsupported":
                question = issue["evidence"] + " " + question
            return question + " Restate the plan with its purpose and constraints."
        if any(r["exclusion"] and not r["predicate"] for r in result["Resolution_Matrix"]):
            return "This exclusion needs a specific guard. Restate the permitted operation and exact file."
        self.state.set_meta("why:" + thread, json.dumps(ref))
        return f"{issue['question']} Reply with “Purpose {ref['digest'][:10]}: …” to clarify this plan."

    def clarify(self, thread, text):
        prefix, _, answer = text.partition(":")
        ref = json.loads(self.state.get_meta("why:" + thread) or "{}")
        if not ref or prefix.lower() != "purpose " + ref["digest"][:10] or not answer.strip():
            raise ValueError("Stale question")
        target = self.records.current(ref)["sources"]["target"]
        return target, self.intake(target, ref, answer.strip())

    @staticmethod
    def brief(record):
        result = record["resolution"]
        nodes = {n["id"]: n["text"] for n in result["Nested_Whys"]}
        return json.dumps(
            {
                "goals": [nodes[r["id"]] for r in result["Root_Intent_Map"]],
                "requirements": {r["constraint"]: r["proof"] for r in result["Resolution_Matrix"]},
            },
            ensure_ascii=False,
        )

    def _snapshot(self, path):
        """Detect changed input files without reading their contents before approval."""
        target = self.vault.resolve(path)
        if target != self.vault.root / path:
            raise ValueError("A linked path falls outside the literal plan scope")
        return file_identity(target)

    def stale(self, plan):
        changed = {
            path for path, stamp in plan.intent["inputs"].items() if self._snapshot(path) != stamp
        }
        return cfo.affected(plan.intent, changed) if changed else set()

    def prepare(self, path, ref, record, available, previous=None):
        """Select before issuing a ticket. Losers cannot be looked up as approved plans."""
        candidates = {key: intent_routing.Route(key, blockers=("Invalid or unavailable steps.",))
                      for key in path.rejected}
        valid = {}
        failed = None
        if (previous and not previous.stopped and previous.intent
                and previous.goal == path.goal and previous.failed_step()):
            self.check_active(previous)
            if any(step.denied for step in previous.steps.values()):
                raise PlanError(["A step was denied. Revise the request before planning again."])
            failed = previous.intent.get("routing", {}).get("winner")
        options = (path, *path.alternatives) if path.source == "model" else ()
        proposals = [(option, None) for option in options]
        if self.mode == "enforce" and not failed:
            library = Synthesis(self.records, self.vault)
            slots = intent_routing.MAX_ROUTES - len(proposals) - len(candidates)
            proposals.extend(library.recipes(record, slots))
        for option, recipe in proposals:
            key = digest([option.goal, option.steps, option.criteria, option.gaps])
            if key in valid:
                continue
            try:
                if key == failed:
                    raise PlanError(["This route failed. Request a different plan."])
                route, binding = self._assess(key, option, ref, record, available)
            except PlanError as error:
                candidates[key] = intent_routing.Route(key, blockers=tuple(error.reasons))
            except (OSError, ValueError, VaultError):
                candidates[key] = intent_routing.Route(key, blockers=("Vault prerequisite unavailable.",))
            else:
                if recipe:
                    binding["recipe"] = recipe
                candidates[key] = route
                valid[key] = option, binding
        routing = intent_routing.rank(list(candidates.values()))
        self.records.audit.record("plan_intent_routing", reference=ref, routing=routing)
        if not routing["winner"]:
            raise PlanError(dict.fromkeys(reason for r in candidates.values() for reason in r.blockers))
        chosen, binding = valid[routing["winner"]]
        if self.mode != "enforce":
            return chosen, None
        binding["routing"] = routing
        token = digest(binding)
        self.state.set_meta("intent:" + token, json.dumps(binding))
        return chosen, token

    def _assess(self, key, path, ref, record, available):
        result = record["resolution"]
        plan = make(path.goal, path.steps, available, criteria=path.criteria, gaps=path.gaps)
        if " ".join(record["sources"]["target"].split()) != plan.goal:
            raise PlanError(["The planner changed the objective."])
        coverage = {f"s{i}": s.get("covers", []) for i, s in enumerate(path.steps, 1)}
        decision = cfo.evaluate(result, plan, coverage, available, cfo.paths(record["sources"]["target"]))
        if not decision["allowed"]:
            raise PlanError(decision["reasons"])
        inputs = {}
        ancestors = _ancestors(decision)
        for step in plan.steps.values():
            if step.tool not in cfo.FILE_TOOLS:
                continue
            name, = decision["files"][step.id]
            if step.tool in {"read_file", "list_vault"}:
                inputs[name] = self._snapshot(name)
                target = self.vault.root / name
            else:
                target = self.vault.writable(name)
                if target != self.vault.root / name or self.vault.fence_problem(name):
                    raise PlanError([f"Vault policy blocks {step.id}."])
            prior = _prior_change(plan, decision, ancestors, step, name)
            if prior and step.tool in {"read_file", "list_vault"}:
                # The read would be bound to a pre-change snapshot and immediately stale.
                raise PlanError([f"Read {name} in a fresh plan after changing it, or check the change in its own step."])
            is_file = prior == "write_file" if prior else target.is_file()
            is_dir = prior == "create_folder" if prior else target.is_dir()
            if (
                (step.tool == "read_file" and not is_file)
                or (step.tool == "list_vault" and not is_dir)
                or (step.tool == "delete_path" and not (is_file or is_dir))
                or (step.tool == "write_file" and is_dir)
                or (step.tool == "create_folder" and is_file)
            ):
                raise PlanError([f"Missing prerequisite for {step.id}: {name}."])
        binding = {
            "mode": self.mode,
            "reference": ref,
            "matrix": digest(result["Resolution_Matrix"]),
            "shape": shape(plan),
            "coverage": coverage,
            "files": decision["files"],
            "dependencies": decision["dependencies"],
            "inputs": inputs,
        }
        return intent_routing.assess(key, plan, coverage, result["Resolution_Matrix"]), binding

    def lookup(self, ticket):
        if not isinstance(ticket, str) or len(ticket) != 64:
            raise ValueError("Missing intent ticket")
        binding = json.loads(self.state.get_meta("intent:" + ticket) or "{}")
        if digest(binding) != ticket:
            raise ValueError("Changed intent ticket")
        return binding

    def preview(self, ticket):
        binding = self.lookup(ticket)
        record = self.records.current(binding["reference"])
        info = json.loads(self.brief(record))
        lines = ["Purpose — " + ", ".join(info["goals"])]
        for key, requirement in info["requirements"].items():
            steps = ", ".join(s for s, ids in binding["coverage"].items() if key in ids)
            lines.append(f"{key} · {steps} — {requirement}")
        if routing := binding.get("routing"):
            if binding.get("recipe"):
                lines.append("From a verified private read recipe. Review the proposed steps again.")
            lines.append(f"Route {routing['winner'][:10]} — {routing['reason']}.")
            lines.append(intent_routing.comparison(routing))
            for route in routing["candidates"]:
                detail = ", ".join(route["blockers"]) or f"{route['calls']} planned tool calls"
                if not route["blockers"]:
                    proof = ("judgment", "tool completion", "specific check")[route["proof"]]
                    detail += f", weakest planned evidence: {proof}"
                lines.append(f"{route['id'][:10]} · {detail}")
        return {**binding, "summary": "\n".join(lines)}

    def bind(self, plan, ticket):
        if not ticket and self.mode != "enforce":
            return
        try:
            binding = self.lookup(ticket)
            if binding["mode"] != self.mode:
                raise ValueError()
            plan.intent = {**binding, "ticket": ticket}
            self.verify(plan)
            if self.stale(plan):
                raise ValueError("Input changed before approval")
        except Exception as exc:
            raise PlanError(["A current intent approval is required. Start a new Plan request."]) from exc

    def verify(self, plan):
        binding = plan.intent
        if not binding:
            return
        try:
            token = binding["ticket"]
            if (
                self.mode != binding["mode"]
                or binding != {**self.lookup(token), "ticket": token}
                or shape(plan) != binding["shape"]
            ):
                raise ValueError()
            result = self.records.current(binding["reference"])["resolution"]
            if result["status"] != "resolved" or digest(result["Resolution_Matrix"]) != binding["matrix"]:
                raise ValueError()
            if "recipe" in binding:
                Synthesis(self.records, self.vault).reuse(binding["recipe"])
            if not any(s.name == "resolve_why" for s in self.manager.loaded()):
                raise ValueError()
        except Exception as exc:
            raise PlanError(["Intent or plan changed. Stop and request a new approval."]) from exc

    def check_active(self, plan):
        """Losing the binding on reload must not turn a protected plan into a legacy one."""
        expected = self.state.get_meta("bound-plan:" + plan.id)
        if (plan.intent_mode == "enforce") != bool(plan.intent) or expected != (plan.intent or {}).get("ticket"):
            raise PlanError(["Missing or changed plan binding."])
        self.verify(plan)
        if plan.intent and plan.complete and self.stale(plan):
            raise PlanError(["Input evidence changed. Request a new plan."])
