"""Integration tests using built Docker images. Run from the factory directory."""

import contextlib
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import os

os.environ["FACTORY_VAULT"] = "off"  # keep test notes out of the real vault
from pipeline import Factory
from playbooks import BOOKS
from runtime import ROOT, config, git, write_files


class SandboxChecks(unittest.TestCase):
    @contextlib.contextmanager
    def project(self, kind, extra):
        with tempfile.TemporaryDirectory() as tmp:
            f = Factory(config(ROOT / "factory.yaml"), Path(tmp))
            f.log.emit("run_started", "orchestrator", "run", {}, {"start": time.time()})
            f.kind = kind
            f.repo.mkdir()
            git(f.repo, "init", "-b", "main")
            files = {**BOOKS[kind].scaffold(kind), **extra}
            write_files(
                f.repo,
                [{"path": k, "content": v} for k, v in files.items()],
                lambda p: True,
            )
            git(f.repo, "add", "--all")
            try:
                yield f
            finally:
                f.log.db.close()

    def test_mcp_python(self):
        files = {
            "server.py": 'from mcp.server.fastmcp import FastMCP\nm=FastMCP("probe")\n@m.tool()\ndef twice(n:int)->int: return n*2\nif __name__=="__main__": m.run()\n',
            "tests/cases.json": '{"twice":{"valid":{"n":3},"invalid":{"n":"oops"}}}',
        }
        with self.project("mcp-python", files) as f:
            f.verify(f.repo, [["python", "-V"]], "qa", "probe", True)

    def test_mcp_typescript(self):
        files = {
            "server.ts": 'import {McpServer} from "@modelcontextprotocol/sdk/server/mcp.js";\nimport {StdioServerTransport} from "@modelcontextprotocol/sdk/server/stdio.js";\nimport {z} from "zod";\nconst m=new McpServer({name:"probe",version:"1"});\nm.tool("twice",{n:z.number()},async ({n})=>({content:[{type:"text",text:String(2*n)}]}));\nawait m.connect(new StdioServerTransport());\n',
            "tests/cases.json": '{"twice":{"valid":{"n":3},"invalid":{"n":"oops"}}}',
        }
        with self.project("mcp-typescript", files) as f:
            f.verify(f.repo, [["node", "-v"]], "qa", "probe", True)

    def test_godot(self):
        with self.project(
            "godot",
            {"tests/probe.gd": "extends SceneTree\nfunc _initialize():\n    quit(0)\n"},
        ) as f:
            f.verify(
                f.repo,
                [["godot", "--headless", "--script", "tests/probe.gd"]],
                "qa",
                "probe",
                True,
            )

    def test_real_failure(self):
        with self.project(
            "generic", {"tests/test_probe.py": "def test_probe():\n    assert 2 == 3\n"}
        ) as f:
            with self.assertRaisesRegex(RuntimeError, "assert 2 == 3"):
                f.verify(f.repo, [["pytest", "-q", "tests"]], "qa", "probe")


if __name__ == "__main__":
    unittest.main()
