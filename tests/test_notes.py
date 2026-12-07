"""Notebook: vault layout, role-scoped briefs, attempt history, tools and archiving."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from notes import Notebook
from tools import Toolbox

PLAN = dict(
    conventions="Positions are (x, y). Grid is 20x20.",
    tasks=[
        dict(title="Logic", files=["snake/logic.py"], depends=[], criteria=["moves"], interface="Game.step()"),
        dict(title="UI", files=["snake/app.py"], depends=[0], criteria=["draws"], interface="main()"),
        dict(title="Docs", files=["README.md"], depends=[1], criteria=["documents"], interface="README"),
    ],
)
SPEC = dict(goals=["play"], features=["move"], criteria=["moves"], assumptions=["stdlib"])


class NotebookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp.name) / "vault"
        self.vault.mkdir()
        self.run = Path(self.tmp.name) / "runs" / "abc123"
        self.run.mkdir(parents=True)
        os.environ.pop("FACTORY_VAULT", None)
        self.cfg = dict(vault=str(self.vault))

    def tearDown(self):
        self.tmp.cleanup()

    def test_layout_brief_history_and_archive(self):
        nb = Notebook(self.cfg, self.run)
        nb.start("Make Snake", "generic")
        nb.plan(SPEC, PLAN)
        home = self.vault / "AI/software_factory/abc123"
        self.assertTrue((home / "abc123 slice-1.md").is_file())
        self.assertIn("[[abc123 slice-0]]", (home / "abc123 plan.md").read_text(encoding="utf8"))
        self.assertIn("[[abc123 index]] building", (self.vault / "AI/software_factory/_runs.md").read_text(encoding="utf8"))

        brief = nb.brief(PLAN, 1)
        self.assertIn("slice 1 (this one): UI", brief)
        self.assertIn("slice 0: Logic", brief)
        self.assertNotIn("Docs", brief)
        self.assertIn("1 other slices", brief)

        nb.attempt(1, 1, 0, ["snake/app.py"], "Used a Canvas of 400px.")
        nb.result(1, 1, "Failed.", ["tests/s1/test_app.py::test_draw"])
        history = nb.history(1)
        self.assertIn("Used a Canvas of 400px.", history)
        self.assertIn("test_draw", history)

        nb.handoff(1, "0123456789abcdef", ["snake/app.py"], "def main():", "done")
        self.assertIn("status: done", (home / "abc123 slice-1.md").read_text(encoding="utf8"))

        nb.lesson("slice 1: dropped test_x: contradicts criteria")
        tools = Toolbox({}, Path(self.tmp.name))
        tools.notebook = nb
        self.assertIn("abc123 plan", tools.call("list_notes", {"filter": "*"}, None))
        self.assertIn("Positions are (x, y)", tools.call("read_note", {"name": "plan"}, None))
        self.assertIn("dropped test_x", tools.call("read_note", {"name": "lessons"}, None))
        self.assertIn("No such note", tools.call("read_note", {"name": "../secrets"}, None))

        nb.finish("released")
        self.assertFalse(home.exists())
        archived = self.vault / "Archive/software_factory/abc123"
        self.assertTrue((archived / "abc123 index.md").is_file())
        self.assertIn("status: released", (archived / "abc123 index.md").read_text(encoding="utf8"))
        # A later process (resume, replay) finds the archived notes.
        self.assertEqual(Notebook(self.cfg, self.run).folder, archived)

    def test_without_vault_notes_stay_in_run_folder(self):
        nb = Notebook(dict(vault="off"), self.run)
        nb.start("Make Snake", "generic")
        self.assertTrue((self.run / "notes" / "abc123 index.md").is_file())
        self.assertFalse(any(self.vault.iterdir()))


if __name__ == "__main__":
    unittest.main()
