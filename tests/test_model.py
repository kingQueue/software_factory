import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from runtime import ROOT, Ledger, Model, config


class Replies:
    """Fake inference server speaking either wire format."""

    def __init__(self, items, api="openai"):
        self.items = iter(items)
        self.calls = []
        self.api = api

    def open(self, request, timeout):
        self.calls.append(json.loads(request.data))
        item = next(self.items)
        content, done = item if isinstance(item, tuple) else (item, "stop")
        if self.api == "ollama":
            body = {"message": {"content": content}, "done_reason": done,
                    "prompt_eval_count": 500, "eval_count": 20}
        else:
            body = {"choices": [{"message": {"content": content}, "finish_reason": done}],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 20}}
        return io.BytesIO(json.dumps(body).encode())


TASK = dict(title="Core", role="implementer", files=["core.py"], depends=[],
            criteria=["works"], interface="core.run()")


class ModelBoundary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.log = Ledger(root)
        self.cfg = config(ROOT / "factory.yaml")
        self.log.emit("run_started", "orchestrator", "run", {"message": "test"}, {"start": time.time()})
        (root / "memory.md").write_text("Use simple modules.")
        self.model = Model(self.cfg, self.log)

    def tearDown(self):
        self.log.db.close()
        self.tmp.cleanup()

    def use(self, items, api):
        self.cfg["api"] = api
        self.model.http = Replies(items, api)
        return self.model.http

    def test_malformed_response_repaired_and_billed(self):
        replies = self.use(["{", '{"playbook":"generic","reason":"Local CLI"}'], "openai")
        result = self.model.ask("orchestrator", "orchestrator", "route", dict(idea="Tiny CLI"))
        self.assertEqual(result["playbook"], "generic")
        self.assertEqual(self.log.get("calls"), 2)
        self.assertEqual(self.log.get("tokens_in"), 1000)
        self.assertIn("Validation failed", replies.calls[-1]["messages"][-1]["content"])
        self.assertEqual(replies.calls[0]["response_format"]["type"], "json_schema")

    def test_ollama_native_request(self):
        replies = self.use(['<think>hmm</think>{"playbook":"godot","reason":"game"}'], "ollama")
        result = self.model.ask("orchestrator", "orchestrator", "route", dict(idea="A game"))
        self.assertEqual(result["playbook"], "godot")
        sent = replies.calls[0]
        self.assertEqual(sent["model"], self.cfg["models"]["small"])
        self.assertEqual(sent["options"]["num_ctx"], self.cfg["context"])
        self.assertEqual(sent["options"]["num_predict"], 256)
        self.assertIs(sent["think"], False)
        self.assertEqual(sent["format"]["required"], ["playbook", "reason"])

    def test_escalation_uses_reasoner(self):
        replies = self.use(['{"files":[{"path":"core.py","content":"x=1"}]}'], "ollama")
        fields = dict(task=TASK, source={}, feedback="", playbook="", tests="")
        self.model.ask("implementer", "impl", 0, fields, bump=1)
        spec = self.cfg["models"]["reasoner"]
        spec = spec if isinstance(spec, dict) else dict(name=spec)
        self.assertEqual(replies.calls[0]["model"], spec["name"])
        self.assertIs(replies.calls[0]["think"], bool(spec.get("think", False)))

    def test_truncated_reply_retried(self):
        replies = self.use([('{"files":[{"path":"core.py","content":"x', "length"),
                            '{"files":[{"path":"core.py","content":"x=1"}]}'], "ollama")
        fields = dict(task=TASK, source={}, feedback="", playbook="", tests="")
        value = self.model.ask("implementer", "impl", 0, fields)
        self.assertEqual(value["files"][0]["content"], "x=1")
        self.assertIn("cut off", replies.calls[1]["messages"][-1]["content"])
        self.assertGreater(replies.calls[1]["options"]["num_predict"], 4096)

    def test_large_fields_trimmed_to_fit(self):
        replies = self.use(['{"files":[{"path":"core.py","content":"x=1"}]}'], "ollama")
        fields = dict(task=TASK, source={"core.py": "y" * 90000}, feedback="E" * 30000,
                      playbook="", tests="def test_x(): pass\n" * 200)
        self.model.ask("implementer", "impl", 0, fields)
        sent = json.dumps(replies.calls[0]["messages"]).encode()
        self.assertLess(len(sent) / 3.0 + 4096, self.cfg["context"])
        self.assertIn("trimmed", replies.calls[0]["messages"][1]["content"])

    def test_global_token_limit(self):
        self.cfg["token_budget"] = 10
        replies = self.use([], "openai")
        with self.assertRaisesRegex(RuntimeError, "budget"):
            self.model.ask("orchestrator", "orchestrator", "route", dict(idea="Tiny CLI"))
        self.assertEqual(replies.calls, [])

    def test_context_limit(self):
        replies = self.use([], "openai")
        with self.assertRaisesRegex(ValueError, "context"):
            self.model.ask("orchestrator", "orchestrator", "route", dict(idea="x" * 90000))
        self.assertEqual(replies.calls, [])


if __name__ == "__main__":
    unittest.main()
