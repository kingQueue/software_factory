import json
import tempfile
import unittest
from pathlib import Path

from contracts import SCHEMAS, validate
from pipeline import validate_plan
from runtime import ROOT, Ledger, config, safe_path


class Contracts(unittest.TestCase):
    def test_paths(self):
        for bad in (
            "../out",
            "a\\b",
            "X:/foo",
            ".git/config",
            "CON.txt",
            "a//b",
            "nul",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                safe_path(bad)
        self.assertEqual(safe_path("src/my-app.py"), "src/my-app.py")

    def test_schema(self):
        validate({"approved": True, "feedback": "ok"}, SCHEMAS["reviewer"])
        with self.assertRaises(ValueError):
            validate({"approved": "yes", "feedback": "ok"}, SCHEMAS["reviewer"])

    def test_dag(self):
        t = {"files": ["README.md"], "depends": []}
        validate_plan({"tasks": [t]})
        for bad in ([t, t], [{"files": ["README.md"], "depends": [0]}]):
            with self.assertRaises(ValueError):
                validate_plan({"tasks": bad})

    def test_event_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Ledger(tmp)
            a.emit("task_state", "qa", "1", {"state": "done"}, {"state:1": "done"})
            a.db.close()
            b = Ledger(tmp)
            self.assertEqual(b.get("state:1"), "done")
            self.assertEqual(b.events(0)[0]["detail"]["state"], "done")
            self.assertFalse(b.events(1))
            b.db.close()

    def test_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = json.loads((ROOT / "factory.yaml").read_text())
            cfg["endpoint"] = "https://example.com/v1"
            p = Path(tmp) / "cfg"
            p.write_text(json.dumps(cfg))
            with self.assertRaises(ValueError):
                config(p)
