"""Benchmarks: run the factory on a fixed idea, then score the release with an
independent probe the agents never see. Also the `doctor` setup check."""

import json
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from runtime import ROOT, encoded, git, safe_path, sandbox

BENCH = ROOT / "benchmarks"


def load(name):
    spec = json.loads((BENCH / name / "benchmark.json").read_text(encoding="utf8"))
    spec["dir"] = BENCH / name
    return spec


def score(cfg, repo, spec, out_dir):
    """Run the probe and a long smoke test in the Godot sandbox. Returns the report."""
    checks = {}
    with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
        snap = Path(tmp)
        for name in git(repo, "ls-files").splitlines():
            dest = snap / safe_path(name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(repo / name, dest)
        shutil.copyfile(ROOT / "worker/check.py", snap / "_factory_check.py")
        shutil.copyfile(spec["dir"] / spec["probe"], snap / "_factory_probe.gd")
        image = cfg["godot_image"]
        runs = {
            "probe": [["godot", "--headless", "--import"], ["godot", "--headless", "--script", "_factory_probe.gd"]],
            "smoke": [["godot", "--headless", "--import"], ["godot", "--headless", "--fixed-fps", "60", "--quit-after", "1800"]],
        }
        for label, commands in runs.items():
            (snap / "_factory_commands.json").write_text(encoded(commands), encoding="utf8")
            try:
                text, ok = sandbox(cfg, snap, commands, image, cfg["test_seconds"] * 2, 200_000), True
            except RuntimeError as e:
                text, ok = str(e), False
            if label == "probe":
                line = [l for l in text.splitlines() if l.startswith("FACTORY_PROBE ")]
                if line:
                    checks.update(json.loads(line[-1][len("FACTORY_PROBE "):]))
                else:
                    checks["probe_completed"] = {"ok": False, "detail": text[-600:]}
                checks["no_script_errors_during_probe"] = {"ok": ok, "detail": "" if ok else text[-600:]}
            else:
                checks["runs_30s_without_errors"] = {"ok": ok, "detail": "" if ok else text[-600:]}
    passed = sum(c["ok"] for c in checks.values())
    return dict(score=round(passed / max(1, len(checks)), 3), passed=passed, total=len(checks), checks=checks)


def run(cfg, runs_dir, name, run_id=None, probe_only=False):
    from pipeline import Factory

    spec = load(name)
    cfg = dict(cfg, **spec.get("budgets", {}))
    run_id = run_id or f"bench-{name}-{time.strftime('%Y%m%d-%H%M%S')}"
    factory = Factory(cfg, runs_dir / run_id)
    started = time.time()
    status = "released"
    print(f"Benchmark {name}: run {run_id}\nWatch it: factory.py lab {run_id}", flush=True)
    if not probe_only:
        try:
            factory.run(spec["idea"], spec["playbook"])
        except (RuntimeError, ValueError, OSError) as e:
            status = "incomplete: " + str(e)[:500]
    if not (factory.repo / ".git").exists():
        report = dict(score=0.0, passed=0, total=0, checks={})
    else:
        report = score(cfg, factory.repo, spec, factory.root)
    log = factory.log
    report.update(
        benchmark=name, run=run_id, status=status,
        passed_benchmark=report["score"] >= spec["pass_score"] and status == "released",
        tokens_in=log.get("tokens_in", 0), tokens_out=log.get("tokens_out", 0),
        model_calls=log.get("calls", 0), bench_seconds=round(time.time() - started),
    )
    (factory.root / "bench.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    return report


def doctor(cfg):
    """Check the inference server, model tags, sandbox images, skills and MCP servers."""
    from tools import Toolbox

    rows = []
    base = cfg["endpoint"].rstrip("/")
    ollama = cfg.get("api", "openai") == "ollama"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(base + ("/api/tags" if ollama else "/models"), timeout=10) as r:
            data = json.loads(r.read())
        have = {m["name"] for m in data.get("models", [])} if ollama else {m["id"] for m in data.get("data", [])}
        have |= {h.removesuffix(":latest") for h in have}
        rows.append((True, f"inference server {base} ({len(have)} models)"))
        for alias, spec in cfg["models"].items():
            tag = spec["name"] if isinstance(spec, dict) else spec
            ok = tag in have
            rows.append((ok, f"model {alias} -> {tag}" + ("" if ok else f"  (try: ollama pull {tag}, or edit factory.yaml)")))
    except Exception as e:
        rows.append((False, f"inference server {base}: {e}"))
    for key in ("image", "godot_image"):
        try:
            ok = subprocess.run([cfg["engine"], "image", "inspect", cfg[key]], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        rows.append((ok, f"{cfg['engine']} image {cfg[key]}" + ("" if ok else "  (build it: see README)")))
    box = Toolbox(cfg, ROOT)
    rows.append((bool(box.skills.items), f"skills: {', '.join(box.skills.items) or 'none'}"))
    for name, server in box.servers.items():
        try:
            rows.append((True, f"MCP {name}: {len(server.tools())} tools"))
        except Exception as e:
            rows.append((False, f"MCP {name}: {e}"))
    box.close()
    return rows
