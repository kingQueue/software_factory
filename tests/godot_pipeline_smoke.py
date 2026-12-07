"""Godot path end to end with scripted roles and the real engine: QA baseline
with load(), autoload-aware compile check, leak-tolerant error scan, repair of a
broken first attempt, merge and the 600-frame release smoke run."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import os

os.environ["FACTORY_VAULT"] = "off"  # keep test notes out of the real vault
import bench
import pipeline
from local_sandbox import docker_ready, install
from pipeline import Factory
from runtime import ROOT, config

REF = ROOT / "benchmarks/cowboy/reference"
CFG = config(ROOT / "factory.yaml")
ENGINE = install(pipeline, CFG["godot_image"])
install(bench, CFG["godot_image"])

TEST = '''extends SceneTree
func _initialize() -> void:
	_run()


func _run() -> void:
	var S = load("res://%s")
	if S == null:
		printerr("FAIL: missing")
		quit(1)
		return
	var n = %s
	root.add_child(n)
	await physics_frame
	await physics_frame
	var ok = %s
	if not ok:
		printerr("FAIL: %s")
	quit(0 if ok else 1)
'''
SUITES = {
    0: ("scripts/player.gd", "S.new()", 'n.is_in_group("player") and n.shoot(Vector2.RIGHT) != null', "player shoots"),
    1: ("scripts/enemy.gd", "S.new()", 'n.is_in_group("enemy") and n.health > 0', "enemy has health"),
    2: ("scenes/main.tscn", "S.instantiate()", 'get_nodes_in_group("npc").size() >= 2 and get_nodes_in_group("pickup").size() >= 2', "town populated"),
}
TASKS = [
    dict(title="Player", role="implementer", files=["autoload/game_state.gd", "scripts/player.gd", "scripts/bullet.gd"], depends=[], criteria=["player shoots"], interface="player.shoot(direction)"),
    dict(title="Enemy", role="implementer", files=["scripts/enemy.gd"], depends=[0], criteria=["enemy has health"], interface="enemy.take_damage(amount)"),
    dict(title="Town", role="implementer", files=["scripts/pickup.gd", "scripts/npc.gd", "scripts/main.gd"], depends=[0, 1], criteria=["town populated"], interface="main builds the town"),
    dict(title="Readme", role="asset", files=["README.md"], depends=[], criteria=["README explains controls"], interface="README.md"),
]


class Roles:
    def __init__(self):
        self.calls = []

    def remaining(self):
        return 900

    def ask(self, role, agent, task, fields, **kw):
        self.calls.append((role, task, kw.get("bump", 0)))
        if role == "planner":
            return dict(goals=["cowboy game"], non_goals=[], features=["town"], criteria=["playable"], assumptions=[], question=None)
        if role == "architect":
            return dict(conventions="Build nodes in code.", tasks=TASKS)
        if role == "doc_qa":
            return dict(checks=[dict(criterion="controls", pattern="WASD")])
        if role == "qa":
            i = int(task.split(":")[1])
            path, make, cond, why = SUITES[i]
            name = f"tests/s{i}/test_slice.gd"
            return dict(files=[dict(path=name, content=TEST % (path, make, cond, why))], command=["godot", "--script", name])
        if role == "asset":
            return dict(files=[dict(path="README.md", content="# Cowboy\nMove with WASD, shoot with Space.\n")])
        if role == "implementer":
            f = fields["task"]["files"][0]
            assert "tests/s" in fields["tests"], "implementer must see the QA suite"
            body = (REF / f).read_text()
            if f == "scripts/player.gd" and not fields["feedback"]:
                body = body.replace("return b", "return null")  # first attempt is wrong
            return dict(files=[dict(path=f, content=body)])
        if role in ("reviewer", "integrator"):
            return dict(approved=True, feedback="ok")
        raise AssertionError(role)


@unittest.skipUnless(shutil.which("godot") or docker_ready(CFG["godot_image"]), "needs godot or the worker image")
class GodotPipeline(unittest.TestCase):
    def test_cowboy_slices(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = dict(CFG, capture=False)
            factory = Factory(cfg, Path(tmp) / "run")
            factory.model = Roles()
            factory.run("Cowboy roguelike", "godot")
            self.assertTrue(factory.log.get("complete"))
            self.assertEqual(factory.log.get("tries:0"), 2)  # repaired after real failure
            self.assertTrue((factory.repo / "scripts/main.gd").read_text().startswith("extends Node2D\nconst Player"))
            asked = [r for r, t, b in factory.model.calls if r == "implementer"]
            self.assertEqual(len(asked), 3 + 3 + 1 + 3)  # per-file; unnamed failure regenerates the slice
            factory.log.db.close()

    def test_benchmark_probe_scores_reference_and_broken_games(self):
        from playbooks import godot
        from runtime import git, write_files

        spec = bench.load("cowboy")
        for broken in (False, True):
            with tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp) / "project"
                repo.mkdir()
                git(repo, "init", "-b", "main")
                files = dict(godot.scaffold("godot"))
                for f in REF.rglob("*.gd"):
                    files[f.relative_to(REF).as_posix()] = f.read_text()
                if broken:  # no shooting, items never collected
                    files["scripts/player.gd"] = files["scripts/player.gd"].replace("get_parent().add_child(b)", "pass")
                    files["scripts/pickup.gd"] = files["scripts/pickup.gd"].replace("body.collect(item_name)", "pass")
                write_files(repo, [dict(path=k, content=v) for k, v in files.items()], lambda p: True)
                git(repo, "add", "--all")
                git(repo, "commit", "-m", "game")
                report = bench.score(dict(CFG, test_seconds=120), repo, spec, Path(tmp))
                failed = sorted(k for k, v in report["checks"].items() if not v["ok"])
                if broken:
                    self.assertIn("shooting_spawns_projectiles", failed)
                    self.assertIn("items_collectable", failed)
                    self.assertLess(report["score"], spec["pass_score"])
                else:
                    self.assertEqual(failed, [], report)
                    self.assertEqual(report["total"], 17)


if __name__ == "__main__":
    unittest.main()
