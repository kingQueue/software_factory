import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from runtime import ROOT, Ledger, Model, config


class Replies:
    def __init__(self, items):
        self.items = iter(items)
        self.calls = []

    def open(self, request, timeout):
        self.calls.append(json.loads(request.data))
        return io.BytesIO(
            json.dumps(
                {"choices": [{"message": {"content": next(self.items)}}]}
            ).encode()
        )


class ModelBoundary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = Ledger(root)
        self.cfg = config(ROOT / "factory.yaml")
        self.log.emit(
            "run_started",
            "orchestrator",
            "run",
            {"message": "test"},
            {"start": time.time()},
        )
        (root / "memory.md").write_text("Use simple modules.")
        self.model = Model(self.cfg, self.log)

    def tearDown(self):
        self.log.db.close()
        self.tmp.cleanup()

    def test_malformed_response_repaired_and_billed(self):
        replies = Replies(["{", '{"playbook":"generic","reason":"Local CLI"}'])
        self.model.http = replies
        result = self.model.ask(
            "orchestrator", "orchestrator", "route", dict(idea="Tiny CLI")
        )
        self.assertEqual(result["playbook"], "generic")
        self.assertEqual(self.log.get("calls"), 2)
        self.assertIn("Validation failed", replies.calls[-1]["messages"][-1]["content"])
        self.assertEqual(replies.calls[0]["response_format"]["type"], "json_schema")

    def test_global_token_limit(self):
        self.cfg["token_budget"] = 10
        self.model.http = Replies([])
        with self.assertRaisesRegex(RuntimeError, "budget"):
            self.model.ask(
                "orchestrator", "orchestrator", "route", dict(idea="Tiny CLI")
            )
        self.assertEqual(self.model.http.calls, [])

    def test_context_limit(self):
        self.model.http = Replies([])
        with self.assertRaisesRegex(ValueError, "context limit"):
            self.model.ask(
                "orchestrator", "orchestrator", "route", dict(idea="x" * 9000)
            )
        self.assertEqual(self.model.http.calls, [])
