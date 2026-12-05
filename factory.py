"""Software Factory CLI."""

import argparse
import json
import re
import sys
import uuid
from pathlib import Path

from pipeline import Factory, exclusive
from runtime import ROOT, Ledger, config


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--config", default=str(ROOT / "factory.yaml"))
    cli.add_argument("--runs", type=Path, default=ROOT / "runs")
    cmds = cli.add_subparsers(dest="cmd", required=True)
    run = cmds.add_parser("run")
    run.add_argument("idea")
    run.add_argument(
        "--playbook", choices=["generic", "mcp-python", "mcp-typescript", "godot"]
    )
    run.add_argument("--remote")
    bench = cmds.add_parser("bench", help="Run a benchmark idea and score the release")
    bench.add_argument("name", nargs="?", default="cowboy")
    bench.add_argument("--id", help="Reuse or name the run folder")
    bench.add_argument("--probe-only", action="store_true", help="Only score an existing run")
    cmds.add_parser("doctor", help="Check models, sandbox images, skills and MCP servers")
    for name in ("resume", "replay", "lab", "publish"):
        p = cmds.add_parser(name)
        p.add_argument("id")
        if name == "publish":
            p.add_argument("--remote", required=True)
        if name == "resume":
            p.add_argument("--answer", help="Answer the planner's clarification")
            p.add_argument(
                "--redo-qa",
                action="store_true",
                help="Regenerate the blocked slice acceptance suite",
            )
            p.add_argument(
                "--repair",
                type=int,
                help="Retry a blocked slice with operator feedback",
            )
            p.add_argument("--feedback", help="Specific guidance for the blocked slice")
        if name == "lab":
            p.add_argument("--port", type=int, default=8765)
    args = cli.parse_args()
    if args.cmd == "doctor":
        from bench import doctor

        rows = doctor(config(args.config))
        for ok, text in rows:
            print(("[ok]   " if ok else "[FAIL] ") + text)
        sys.exit(0 if all(ok for ok, _ in rows) else 1)
    if args.cmd == "bench":
        from bench import run as bench

        report = bench(config(args.config), args.runs, args.name, args.id, args.probe_only)
        for name, check in report["checks"].items():
            print(("[ok]   " if check["ok"] else "[FAIL] ") + name)
        print(json.dumps({k: v for k, v in report.items() if k != "checks"}, indent=2))
        sys.exit(0 if report["passed_benchmark"] else 1)
    id = getattr(args, "id", None) or uuid.uuid4().hex[:12]
    if not re.fullmatch("[a-zA-Z0-9_-]{1,64}", id):
        cli.error("Invalid run ID")
    folder = args.runs / id
    if args.cmd != "run" and not (folder / "run.sqlite").is_file():
        cli.error("Unknown run ID")
    if args.cmd == "lab":
        from lab import serve

        serve(Ledger(folder), args.port)
    elif args.cmd == "publish":
        engine = Factory(config(args.config), folder)
        sha = engine.log.get("release_sha")
        if not engine.log.get("complete") or not sha:
            cli.error("Only a completed and verified release can be published")
        engine.publish(args.remote, sha)
        print("Published " + sha)
    elif args.cmd == "replay":
        log = Ledger(folder)
        cursor = 0
        while batch := log.events(cursor):
            for event in batch:
                print(json.dumps(event, ensure_ascii=True))
            cursor = batch[-1]["id"]
    else:
        print(f"Run {id}\nLive lab: factory.py lab {id}", flush=True)
        engine = Factory(config(args.config), folder)
        with exclusive(engine.root):
            if getattr(args, "answer", None):
                engine.log.emit(
                    "operator_input",
                    "orchestrator",
                    "spec",
                    {"message": args.answer},
                    {"answer": args.answer, "clarified_spec": None},
                )
            if getattr(args, "repair", None) is not None:
                i = args.repair
                if (
                    engine.log.get(f"state:{i}") not in ("blocked", "failed")
                    or not args.feedback
                ):
                    cli.error("--repair requires a blocked slice and --feedback")
                if args.redo_qa:
                    old = engine.log.get(f"qa:{i}", {})
                    from runtime import safe_path

                    for file in old.get("files", []):
                        name = safe_path(file["path"])
                        if name.startswith(f"tests/s{i}/"):
                            (engine.root / f"slice-{i}" / name).unlink(missing_ok=True)
                    engine.log.emit(
                        "qa_reopened",
                        "qa",
                        i,
                        {"message": args.feedback},
                        {f"qa:{i}": None},
                    )
                engine.log.emit(
                    "operator_input",
                    "architect",
                    i,
                    {"message": args.feedback},
                    {
                        f"tries:{i}": 0,
                        f"feedback:{i}": args.feedback,
                        f"error:{i}": None,
                        f"diff:{i}": None,
                    },
                )
        print(
            engine.run(
                getattr(args, "idea", None),
                getattr(args, "playbook", None),
                getattr(args, "remote", None),
            )
        )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as e:
        sys.exit(str(e))
