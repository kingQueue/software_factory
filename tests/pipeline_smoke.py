"""Deterministic concurrent workflow with real Git, offline workers and a bare receiving remote."""

import tempfile
import threading
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import os

os.environ["FACTORY_VAULT"] = "off"  # keep test notes out of the real vault
from pipeline import Factory
import pipeline
from local_sandbox import install
from runtime import ROOT, config, git

ENGINE = install(pipeline, config(ROOT / "factory.yaml")["image"])


class ScriptedRoles:
    def __init__(self):
        self.barrier = threading.Barrier(2)

    def remaining(self):
        return 90

    def ask(self, role, agent, task, fields, **kw):
        if role == "planner":
            return dict(
                goals=["greet"],
                non_goals=[],
                features=["greeting"],
                criteria=["greet works"],
                assumptions=[],
            )
        if role == "architect":
            return dict(
                conventions="Use project-root modules.",
                tasks=[
                    dict(
                        title="Greeting",
                        role="implementer",
                        files=["hello.py"],
                        depends=[],
                        criteria=["greeting returns hello"],
                        interface="hello.greet()",
                    ),
                    dict(
                        title="Readme",
                        role="asset",
                        files=["README.md"],
                        depends=[],
                        criteria=["README has usage"],
                        interface="README.md",
                    ),
                ],
            )
        if role == "doc_qa":
            return dict(checks=[dict(criterion="Document usage", pattern="Usage")])
        if role == "qa":
            i = task.split(":")[1]
            name = f"tests/s{i}/test_slice.py"
            body = (
                "from hello import greet\ndef test_result(): assert greet() == 'hello'\n"
                if i == "0"
                else "from pathlib import Path\ndef test_readme(): assert 'Usage' in Path('README.md').read_text()\n"
            )
            return dict(files=[dict(path=name, content=body)], command=["pytest", name])
        if role in ("implementer", "asset"):
            if not fields["feedback"]:
                self.barrier.wait(timeout=60)
            if role == "asset":
                return dict(
                    files=[
                        dict(path="README.md", content="# Usage\nCall hello.greet().\n")
                    ]
                )
            answer = "hello" if fields["feedback"] else "bye"
            return dict(
                files=[
                    dict(path="hello.py", content=f"def greet(): return {answer!r}\n")
                ]
            )
        if role in ("integrator", "reviewer"):
            return dict(approved=True, feedback="Verified")
        raise AssertionError(role)


class Pipeline(unittest.TestCase):
    def test_parallel_retry_resume_and_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            factory = Factory(config(ROOT / "factory.yaml"), root / "run")
            factory.model = ScriptedRoles()
            factory.run("Tiny greeting", "generic")
            self.assertTrue(factory.log.get("complete"))
            self.assertEqual(factory.log.get("tries:0"), 2)
            history = factory.log.events(0)
            self.assertTrue(
                any(
                    e["kind"] == "test_result"
                    and e["task"] == "0"
                    and not e["detail"]["passed"]
                    for e in history
                )
            )
            self.assertEqual(factory.log.get("state:1"), "done")
            target = root / "remote.git"
            target.mkdir()
            git(target, "init", "--bare")
            alias = "https://factory.invalid/test.git"
            git(factory.repo, "config", "url." + target.as_uri() + ".insteadOf", alias)
            factory.publish(alias, factory.log.get("release_sha"))
            self.assertEqual(
                git(target, "rev-parse", "refs/heads/factory/run"),
                git(factory.repo, "rev-parse", "HEAD"),
            )
            factory.log.db.close()
            resumed = Factory(config(ROOT / "factory.yaml"), root / "run")
            self.assertEqual(resumed.run(), factory.repo)
            resumed.log.db.close()


class Stubborn(ScriptedRoles):
    """Implementer never fixes slice 0; the README slice must still finish."""

    def __init__(self):
        self.levels = []

    def ask(self, role, agent, task, fields, **kw):
        if role == "rescope":
            return dict(action="operator", rationale="needs a human")
        if role == "triage":
            return dict(tests=[dict(name="test_result", verdict="keep", reason="the code is wrong")])
        if role == "implementer":
            self.levels.append(kw.get("bump", 0))
            return dict(files=[dict(path="hello.py", content=f"def greet(): return 'bye{len(self.levels)}'\n")])
        if role == "asset":
            return dict(files=[dict(path="README.md", content="# Usage\nCall hello.greet().\n")])
        return super().ask(role, agent, task, fields, **kw)


class Contradictory(ScriptedRoles):
    """QA writes one sound test and one that contradicts it; triage must drop the bad one."""

    def __init__(self):
        self.triaged = []

    def ask(self, role, agent, task, fields, **kw):
        if role == "qa" and task == "qa:0":
            body = (
                "from hello import greet\n\n"
                "def test_result():\n    assert greet() == 'hello'\n\n"
                "def test_contradiction():\n    assert greet() == 'bye'\n"
            )
            return dict(files=[dict(path="tests/s0/test_slice.py", content=body)], command=["pytest", "tests/s0/test_slice.py"])
        if role == "triage":
            self.triaged.append(fields["tests"])
            return dict(tests=[dict(name="tests/s0/test_slice.py::test_contradiction", verdict="drop",
                                    reason="expects 'bye' while test_result expects 'hello'")])
        if role == "implementer":
            self.levels.append(kw.get("bump", 0))  # a different patch every attempt
            return dict(files=[dict(path="hello.py", content=f"def greet():  # attempt {len(self.levels)}\n    return 'hello'\n")])
        if role == "asset":
            return dict(files=[dict(path="README.md", content="# Usage\nCall hello.greet().\n")])
        return super().ask(role, agent, task, fields, **kw)


class Triage(unittest.TestCase):
    def test_contradictory_test_is_pruned_and_slice_ships(self):
        with tempfile.TemporaryDirectory() as tmp:
            factory = Factory(config(ROOT / "factory.yaml"), Path(tmp) / "run")
            factory.model = Contradictory()
            factory.model.levels = []
            factory.run("Tiny greeting", "generic")
            self.assertTrue(factory.log.get("complete"))
            self.assertIn("test_contradiction", factory.model.triaged[0])
            suite = factory.log.get("qa:0")["files"][0]["content"]
            self.assertNotIn("test_contradiction", suite)
            self.assertIn("test_result", suite)
            factory.log.db.close()


class Blocking(unittest.TestCase):
    def test_escalates_then_blocks_without_stopping_siblings(self):
        with tempfile.TemporaryDirectory() as tmp:
            factory = Factory(config(ROOT / "factory.yaml"), Path(tmp) / "run")
            factory.model = Stubborn()
            with self.assertRaisesRegex(RuntimeError, "Blocked slices 0"):
                factory.run("Tiny greeting", "generic")
            self.assertEqual(factory.log.get("state:1"), "done")
            self.assertEqual(factory.log.get("state:0"), "blocked")
            self.assertEqual(factory.model.levels[0], 0)  # cheapest model first
            self.assertEqual(max(factory.model.levels), 1)  # then one rung up
            factory.log.db.close()


if __name__ == "__main__":
    unittest.main()
