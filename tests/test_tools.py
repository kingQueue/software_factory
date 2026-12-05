import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from runtime import ROOT, Ledger, Model, config
from tools import Skills, Toolbox

SERVER = r'''
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    m = msg["method"]
    if m == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "t", "version": "1"}}
    elif m == "tools/list":
        if msg.get("params", {}).get("cursor"):
            res = {"tools": [{"name": "add", "description": "Add", "inputSchema": {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}}}]}
        else:
            res = {"tools": [{"name": "docs", "description": "Godot docs", "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}}}], "nextCursor": "2"}
    elif m == "tools/call":
        a = msg["params"]["arguments"]
        if msg["params"]["name"] == "add":
            res = {"content": [{"type": "text", "text": str(a["a"] + a["b"])}]}
        else:
            res = {"content": [{"type": "text", "text": "CharacterBody2D.move_and_slide() takes no arguments"}]}
    print("log line that is not json", flush=True)
    print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}), flush=True)
'''


class SkillLibrary(unittest.TestCase):
    def test_selects_by_playbook_and_role(self):
        skills = Skills([ROOT / "skills"])
        skills.kind = "godot"
        text = skills.select("qa", "test the player shooting", 4000)
        self.assertIn("godot-testing", text)
        self.assertNotIn("python-project", text)
        skills.kind = "generic"
        self.assertIn("python-project", skills.select("implementer", "python cli", 4000))
        self.assertEqual(skills.select("orchestrator", "anything", 4000), "")


class McpAndResearch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "server.py").write_text(SERVER)
        (root / "ws").mkdir()
        (root / "ws/player.gd").write_text("extends CharacterBody2D\nfunc shoot(direction: Vector2) -> Node:\n\treturn null\n")
        self.cfg = config(ROOT / "factory.yaml")
        self.cfg["mcp_servers"] = {"godot": {"command": [sys.executable, str(root / "server.py")]}}
        self.box = Toolbox(self.cfg, ROOT)
        self.ws = root / "ws"
        self.root = root

    def tearDown(self):
        self.box.close()
        self.tmp.cleanup()

    def test_mcp_paging_and_calls(self):
        names = [s["function"]["name"] for s in self.box.specs(["mcp:*", "project", "skills"], self.ws)]
        self.assertIn("mcp__godot__docs", names)
        self.assertIn("mcp__godot__add", names)  # second page
        self.assertIn("read_file", names)
        self.assertEqual(self.box.call("mcp__godot__add", {"a": 2, "b": 3}, self.ws), "5")
        self.assertIn("func shoot", self.box.call("search_project", {"pattern": "shoot"}, self.ws))
        self.assertIn("ERROR", self.box.call("read_file", {"path": "../server.py"}, self.ws))

    def test_research_phase_feeds_final_answer(self):
        log = Ledger(self.root / "run")
        log.emit("run_started", "o", "run", {}, {"start": time.time()})
        (self.root / "run/memory.md").write_text("")
        model = Model(self.cfg, log)
        model.toolbox = self.box
        self.box.skills.kind = "godot"
        replies = iter([
            {"message": {"content": "", "tool_calls": [{"function": {"name": "mcp__godot__docs", "arguments": {"q": "move"}}}]}, "done_reason": "stop"},
            {"message": {"content": "use move_and_slide()"}, "done_reason": "stop"},
            {"message": {"content": '{"files":[{"path":"player.gd","content":"extends Node"}]}'}, "done_reason": "stop"},
        ])
        sent = []

        class Http:
            def open(self, req, timeout):
                sent.append(json.loads(req.data))
                return io.BytesIO(json.dumps(next(replies)).encode())

        model.http = Http()
        task = dict(title="P", role="implementer", files=["player.gd"], depends=[], criteria=["c"], interface="i")
        model.ask("implementer", "impl", 0, dict(task=task, source={}, feedback="", playbook="", tests=""), bump=1, workspace=self.ws)
        self.assertIn("tools", sent[0])
        self.assertEqual(sent[1]["messages"][-1]["role"], "tool")
        self.assertIn("takes no arguments", sent[2]["messages"][0]["content"])
        self.assertIn("godot-gdscript", sent[2]["messages"][0]["content"])  # skill injected
        self.assertNotIn("tools", sent[2])
        log.db.close()


if __name__ == "__main__":
    unittest.main()
