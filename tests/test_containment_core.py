"""Security containment, its core, on Python's standard library alone.

For a reviewer whose container has no packages (Aura's): nothing here needs pytest or any other
install, and the modules under test need none either (`dotenv`, which the settings module imports
on the way, is stood in for when it is missing).

    PYTHONPATH=src python -m unittest tests/test_containment_core.py -v

pytest collects the same tests. They cover the four things the plan rests on: a hold denies exact
content and its place; what was made from held content is found and held; a stop is saved before
its work is told and is still there after a restart; and stopped work is refused its next record.
"""
import hashlib
import sys
import tempfile
import types
import unittest
from pathlib import Path

if "dotenv" not in sys.modules:
    try:
        import dotenv  # noqa: F401
    except ImportError:  # a container with no packages: the settings module only calls load_dotenv
        stand_in = types.ModuleType("dotenv")
        stand_in.load_dotenv = lambda *args, **kwargs: False
        sys.modules["dotenv"] = stand_in

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aura.audit import acting_as
from aura.containment import Containment
from aura.holds import HoldStore, OwnerCases
from aura.lineage import Lineage, Stopped, holder
from aura.state import StateStore


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Core(unittest.TestCase):
    def setUp(self) -> None:
        self.home = tempfile.TemporaryDirectory(prefix="aura-core-")
        self.addCleanup(self.home.cleanup)
        home = Path(self.home.name).resolve()
        self.vault, self.data = home / "vault", home / "data"
        self.vault.mkdir()
        self.data.mkdir(mode=0o700)
        self.store = HoldStore(self.data, self.vault)
        self.records = self.store.lineage = Lineage(self.data, self.vault)
        self.addCleanup(self.records.close)
        self.state = StateStore(self.data / "state.sqlite")
        self.addCleanup(self.state.close)
        self.input = self.vault / "input.md"
        self.input.write_text("HARMLESS-MARK figures\n")

    def flag(self, path: Path) -> str:
        with acting_as("user"):
            return OwnerCases(self.data, self.vault).flag(path)

    def release(self, case: str) -> None:
        with acting_as("user"):
            OwnerCases(self.data, self.vault).release(case)

    def test_a_hold_denies_the_exact_content_and_its_place_and_nothing_else(self) -> None:
        other = self.vault / "other.md"
        other.write_text("something else\n")
        copy = self.vault / "copy-under-another-name.md"
        copy.write_bytes(self.input.read_bytes())
        self.assertFalse(self.store.snapshot().restricted)
        case = self.flag(self.input)
        policy = self.store.snapshot()
        self.assertTrue(policy.blocks(self.input, self.input.read_bytes()))
        self.assertTrue(policy.blocks(copy, copy.read_bytes()))  # by its bytes
        self.assertTrue(policy.blocks(self.input, b"new bytes at the held place"))  # by its place
        self.assertFalse(policy.blocks(other, other.read_bytes()))
        self.assertEqual(self.input.read_text(), "HARMLESS-MARK figures\n")  # the original stays where it is
        self.release(case)
        self.assertFalse(self.store.snapshot().blocks(self.input, self.input.read_bytes()))

    def test_what_was_made_from_held_content_is_found_and_held_and_separate_work_is_not(self) -> None:
        reached, apart = holder("job", "v-0000beef"), holder("job", "v-11111111")
        summary, unrelated = self.vault / "summary.md", self.vault / "unrelated.md"
        summary.write_text("made from the input\n")
        unrelated.write_text("made from nothing held\n")
        for who in (reached, apart):
            self.records.begin(who)
        self.records.read(reached, self.input, sha(self.input))
        self.records.wrote(reached, summary, sha(summary))
        self.records.wrote(apart, unrelated, sha(unrelated))
        self.flag(self.input)
        policy = self.store.snapshot()
        found = self.records.affected(policy)
        self.assertEqual(found.holders, frozenset({reached}))
        self.assertTrue(self.records.blocks(reached, policy))
        self.assertFalse(self.records.blocks(apart, policy))
        self.assertTrue(policy.blocks(summary, summary.read_bytes()))  # the descendant is held by its bytes
        self.assertFalse(policy.blocks(unrelated, unrelated.read_bytes()))

    def test_a_stop_is_saved_before_its_work_is_told_and_is_there_after_a_restart(self) -> None:
        seen = []

        class Developer:
            def stop_task(inner, task_id: str) -> bool:
                seen.append(self.state.stop_of("job:" + task_id)["state"])  # on record when the work is told
                return True

        found = Containment(self.state)
        found.developer = Developer()
        self.assertEqual(found.stop_holder("job:v-0000beef", "a hold reaches it")["state"], "requested")
        self.assertEqual(seen, ["requested"])
        with self.assertRaises(ValueError):
            found.stop_holder("concept:CL-001", "not work in flight")  # a stop is never lifted: only work is stopped
        self.state.close()
        again = StateStore(self.data / "state.sqlite")
        self.addCleanup(again.close)
        self.assertEqual(again.stop_of("job:v-0000beef")["state"], "requested")
        restarted = Containment(again)
        self.assertEqual(restarted.at_start(), 0)  # its container may have outlived the process: not confirmed
        self.assertEqual(restarted.at_start(lambda: True), 1)  # confirmed once Aura's containers are known to be gone
        self.assertEqual(again.stop_of("job:v-0000beef")["state"], "confirmed")
        self.assertTrue(restarted.stopped("job:v-0000beef"))

    def test_stopped_work_is_refused_its_next_read_write_and_send(self) -> None:
        job, other = holder("job", "v-0000beef"), holder("job", "v-11111111")
        for who in (job, other):
            self.records.begin(who)
        found = Containment(self.state)
        self.records.stopped = found.stopped_now
        found.stop_holder(job, "a hold reaches it")
        made = self.vault / "made.md"
        made.write_text("what the stopped job made\n")
        for record in (lambda: self.records.read(job, self.input, sha(self.input)),
                       lambda: self.records.wrote(job, made, sha(made)),
                       lambda: self.records.outbound(job, "model:mock"),
                       lambda: self.records.passes(job, holder("job", "v-22222222"))):
            with self.assertRaises(Stopped):
                record()
        self.records.read(other, self.input, sha(self.input))  # other work is untouched
        self.assertEqual(self.records.outbound_of(job), [])


if __name__ == "__main__":
    unittest.main()
