"""Seed a scratch Aura data folder with one plan, for the live wire check. Usage: seed_plan.py gap|stopped"""
import sys

from aura.config import Settings
from aura.plans import make
from aura.tools import Toolbox

phase = sys.argv[1]
box = Toolbox.from_settings(Settings.from_env())
tools = {"search_vault", "write_file", "run_python", "develop_skill"}
steps = [{"does": "Find notes", "tool": "search_vault", "done_when": "listed"},
         {"does": "Think it through", "tool": "think", "done_when": "a view", "after": [1]},
         {"does": "Save it", "tool": "write_file", "done_when": "saved", "after": [2]}]
gaps = [{"name": "chart_maker", "why": "draw the tide chart"}] if phase == "gap" else None
plan = box.plans.create(make("Write a research note on tides", steps, tools,
                             criteria=[{"kind": "file_exists", "path": "Knowledge/tides.md"}], gaps=gaps))


def change(p):
    if phase == "gap":
        p.start("s1"); p.finish("s1", "done", "found", evidence="c1")
        p.steps["s1"].check_status = "passed"
        p.start("s2"); p.finish("s2", "done", "thought")
        p.steps["s2"].check_status = "unproven"
    else:
        p.start("s1"); p.wait("s1"); p.deny("s1", "You denied write_file on its card.")


saved = box.plans.change(plan.id, change)
print(phase, saved.id, saved.state, [g["name"] for g in saved.open_gaps])
