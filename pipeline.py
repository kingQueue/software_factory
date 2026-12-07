import concurrent.futures
import contextlib
import hashlib
import json
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path

from playbooks import BOOKS
from runtime import ROOT, Ledger, Model, encoded, git, safe_path, sandbox, write_files
from notes import Notebook
from tools import Toolbox

STEP = re.compile(r"FACTORY_FAILED_STEP \d+ (\[.*\])")
FAILED_TEST = re.compile(r"^(?:FAILED|ERROR) (\S+::\S+)", re.M)
SIG = {
    ".gd": re.compile(r"^(extends|class_name|signal|const|var|@export|@onready|func|static func|enum)\b.*"),
    ".py": re.compile(r"^(\s{0,4})(class|def|async def)\s.*|^[A-Z_][A-Z0-9_]*\s*=.*"),
    ".js": re.compile(r"^(export|function|class|const|module\.exports).*"),
    ".ts": re.compile(r"^(export|function|class|interface|type|const).*"),
}


def signatures(name, text):
    """Public surface of a source file: declarations only, for dependent slices."""
    rx = SIG.get(Path(name).suffix)
    if not rx:
        return text[:600]
    return "\n".join(line.rstrip() for line in text.splitlines() if rx.match(line))[:1500]


KEY_LINE = re.compile(
    r"^(E\s|>\s|FAILED|ERROR|SCRIPT ERROR|\S+\.(py|js|ts|gd):\d+|.*(Error|Exception|assert|Assertion|not ok)\b)"
)


def failure_brief(output, limit=1500):
    """Put the lines that explain a failure first, then the raw tail for context."""
    lines = [
        line.rstrip()
        for line in str(output).splitlines()
        if KEY_LINE.match(line.strip()) and not line.startswith("+ [")
    ]
    seen, key = set(), []
    for line in lines:
        if line not in seen:
            seen.add(line)
            key.append(line)
    kept, size = [], 0
    for line in reversed(key):  # newest lines matter most; keep whole lines
        line = line[:300]
        if size + len(line) > 900:
            break
        kept.append(line)
        size += len(line) + 1
    brief = "\n".join(reversed(kept))
    if not brief:
        return str(output)[-limit:]
    tail = str(output)[-(limit - len(brief) - 40):]
    return "Key failure lines:\n" + brief + "\nOutput tail:\n" + tail


def test_spans(text):
    """Map 'name' and 'Class::name' of pytest functions to their (start, end) lines."""
    import ast

    spans = {}

    def visit(nodes, prefix):
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                start = min([d.lineno for d in node.decorator_list] + [node.lineno])
                spans[prefix + node.name] = (start, node.end_lineno)
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                visit(node.body, prefix + node.name + "::")

    visit(ast.parse(text).body, "")
    return spans


def drop_tests(text, names):
    """Remove the named pytest functions from a test module."""
    spans = test_spans(text)
    lines = text.splitlines(keepends=True)
    for name in sorted(names, key=lambda n: -spans[n][0]):
        start, end = spans[name]
        del lines[start - 1 : end]
    return "".join(lines)


def failed_command(error):
    found = STEP.findall(str(error))
    return json.loads(found[-1]) if found else None


def validate_plan(plan, reserved=()):
    owned = {f.casefold() for t in plan["tasks"] for f in t["files"]}
    if "readme.md" not in owned and len(plan["tasks"]) < 16:
        # Models often forget the README; add the documentation slice instead of re-asking.
        plan["tasks"].append(
            dict(
                title="README with usage",
                role="asset",
                files=["README.md"],
                depends=list(range(len(plan["tasks"]))),
                criteria=["README.md explains what the project does, how to run it and how to run the tests"],
                interface="README.md at the project root documenting the commands and public interfaces of the other slices",
            )
        )
    owners = set()
    for i, t in enumerate(plan["tasks"]):
        if any(d >= i for d in t["depends"]):
            raise ValueError("Dependencies must refer to earlier task indices")
        for f in t["files"]:
            name = safe_path(f).casefold()
            if name == "__main__.py":
                raise ValueError(
                    "A root-level __main__.py cannot be imported or tested (inside a test runner "
                    "__main__ is the runner itself). Use a package entry point such as pkg/__main__.py "
                    "run with python -m pkg, or a named script such as main.py"
                )
            if name in reserved:
                raise ValueError(f"{f} is provided by the scaffold; do not assign it")
            if name.startswith(("tests/", "_factory_", "node_modules/")) or any(
                name == old or old.startswith(name + "/") or name.startswith(old + "/")
                for old in owners
            ):
                raise ValueError(f"Overlapping or reserved ownership: {f}")
            owners.add(name)
    if "readme.md" not in owners:
        raise ValueError("Architect must assign README.md")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@contextlib.contextmanager
def exclusive(folder):
    lock = (folder / "controller.lock").open("a+b")
    try:
        if __import__("os").name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        lock.close()


class Factory:
    def __init__(self, cfg, folder):
        self.cfg = cfg
        self.log = Ledger(folder)
        self.root = self.log.folder.resolve()
        self.repo = self.root / "project"
        self.model = Model(cfg, self.log)
        self.model.toolbox = self.toolbox = Toolbox(cfg, ROOT)
        # Agents keep their working memory as Markdown notes (the Obsidian vault when
        # configured), so prompts carry a short brief instead of the whole history.
        self.notes = self.toolbox.notebook = Notebook(cfg, self.root)
        self.merge_lock = threading.Lock()

    def checkpoint(self, key, role, fields, check=None, agent=None, brief=None):
        prior = self.log.get(key)
        if prior is not None:
            return prior
        for attempt in range(3):
            doc_only = role == "qa" and fields["task"]["files"] == ["README.md"]
            try:
                value = self.model.ask(
                    "doc_qa" if doc_only else role, agent or role, key, fields, bump=attempt,
                    brief=brief,
                )
            except ValueError as e:
                # Unparseable or oversized replies: retry on the next rung.
                self.log.emit("reply_rejected", agent or role, key, {"message": str(e)[:300]})
                if attempt == 2:
                    raise
                continue
            if value.get("notes") and str(key).startswith("qa:"):
                self.notes.append("slice-" + key.split(":")[1], "QA notes", value["notes"])
            if doc_only:
                name = "tests/s" + key.split(":")[1] + "/test_readme.py"
                body = (
                    "import re\nfrom pathlib import Path\n\n"
                    "def test_readme_contract():\n"
                    "    text = Path('README.md').read_text(encoding='utf8')\n"
                    "    assert text.strip()\n"
                    "    for check in " + repr(value["checks"]) + ":\n"
                    "        assert re.search(check['pattern'], text, re.I | re.M | re.S), check['criterion']\n"
                )
                value = dict(
                    files=[dict(path=name, content=body)], command=["pytest", name]
                )
            try:
                if check:
                    check(value)
                break
            except ValueError as e:
                self.log.emit(
                    "contract_error",
                    agent or role,
                    key,
                    {"message": str(e), "response": value},
                )
                if attempt == 2:
                    raise
                k = next(reversed(fields))
                fields[k] = (
                    str(fields[k])[:1800] + "\nCorrect this contract error: " + str(e)
                )
        self.log.emit(
            "step_finished",
            agent or role,
            key,
            {"message": key + " ready"},
            {key: value},
        )
        return value

    def state(self, i, agent, state, message, **updates):
        plan = self.log.get("plan", {}).get("tasks", [])
        depends = plan[i]["depends"] if isinstance(i, int) and i < len(plan) else []
        self.log.emit(
            "task_state",
            agent,
            i,
            {"state": state, "message": message, "depends": depends},
            {f"state:{i}": state, **updates},
        )

    def verify(self, repo, commands, agent, task, final=False):
        self.model.remaining()
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            snap = Path(tmp)
            for name in git(repo, "ls-files").splitlines():
                dest = snap / safe_path(name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(repo / name, dest)
            checks = BOOKS[self.kind].checks(self.kind, snap, final) + commands
            if not commands:
                raise ValueError("Missing independent QA commands")
            shutil.copyfile(ROOT / "worker/check.py", snap / "_factory_check.py")
            shutil.copyfile(ROOT / "worker/mcp_probe.py", snap / "_factory_mcp.py")
            shutil.copyfile(ROOT / "worker/parse.gd", snap / "_factory_parse.gd")
            (snap / "_factory_commands.json").write_text(
                encoded(checks), encoding="utf8"
            )
            self.log.emit("test_started", agent, task, {"commands": checks})
            try:
                text = sandbox(
                    self.cfg,
                    snap,
                    checks,
                    self.cfg["godot_image" if self.kind == "godot" else "image"],
                    min(self.model.remaining(), self.cfg["test_seconds"]),
                )
            except RuntimeError as e:
                self.log.emit(
                    "test_result", agent, task, {"passed": False, "output": str(e)}
                )
                raise
            if final and self.kind == "godot" and self.cfg.get("capture", True):
                import base64

                shutil.copyfile(
                    ROOT / "worker/capture.py", snap / "_factory_capture.py"
                )
                (snap / "_factory_commands.json").write_text(
                    encoded([["python", "/source/_factory_capture.py"]]),
                    encoding="utf8",
                )
                frame = sandbox(
                    self.cfg,
                    snap,
                    [],
                    self.cfg["godot_image"],
                    min(self.model.remaining(), self.cfg["test_seconds"]),
                    650000,
                )
                payload = frame.rsplit("FACTORY_FRAME ", 1)[-1].strip()
                png = base64.b64decode(payload, validate=True)
                if not png.startswith(bytes.fromhex("89504e470d0a1a0a")):
                    raise ValueError("Invalid captured frame")
                (self.root / "game-frame.png").write_bytes(png)
                self.log.emit("frame_captured", agent, task, {"file": "game-frame.png"})
                if "vision" in self.cfg["roles"]:
                    verdict = self.model.ask(
                        "vision",
                        "reviewer",
                        task,
                        {"description": "Frame captured from the release candidate."},
                        image=payload,
                    )
                    self.log.emit("vision_verdict", "reviewer", task, verdict)
                    if not verdict["approved"]:
                        raise RuntimeError(verdict["feedback"])
            self.log.emit("test_result", agent, task, {"passed": True, "output": text})
            return text[-800:]

    def escalate(self, i):
        """Move a struggling slice one rung up its model ladder (once per rung)."""
        level = self.log.get(f"level:{i}", 0)
        route = self.cfg["roles"]["implementer"]
        if level >= len(route.get("escalate", [])):
            return False
        self.log.emit(
            "escalated", "orchestrator", i, {"level": level + 1},
            {f"level:{i}": level + 1, f"diff:{i}": None, f"error:{i}": None},
        )
        return True

    def triage(self, i, t, qa, failing, error):
        """Drop persistently failing tests the Architect judges unsatisfiable.

        Returns the pruned QA suite, or None when nothing was dropped. At most half
        of a suite's tests can go, so the slice keeps a real acceptance contract."""
        count = self.log.get(f"triaged:{i}", 0)
        if count >= self.cfg.get("triages", 2):
            return None
        files = {f["path"]: f for f in qa["files"]}
        sources, spans, total = [], {}, 0
        for test_id in failing:
            path, _, name = test_id.partition("::")
            f = files.get(path)
            if not f or not path.endswith(".py"):
                continue
            try:
                found = spans.setdefault(path, test_spans(f["content"]))
            except SyntaxError:
                return None
            if name in found:
                a, b = found[name]
                sources.append(f"# {test_id}\n" + "".join(f["content"].splitlines(keepends=True)[a - 1 : b]))
        if not sources:
            return None
        for path, f in files.items():
            if path.endswith(".py"):
                try:
                    total += len(test_spans(f["content"]))
                except SyntaxError:
                    return None
        verdict = self.model.ask(
            "triage",
            "architect",
            i,
            dict(
                task=dict(criteria=t["criteria"], interface=t["interface"], conventions=self.log.get("plan")["conventions"]),
                tests="\n".join(sources)[:6000],
                failure=error,
            ),
            brief=self.notes.brief(self.log.get("plan"), i),
        )
        known = set(failing)
        drop = [
            v["name"] if v["name"] in known else next((k for k in known if k.endswith("::" + v["name"])), None)
            for v in verdict["tests"]
            if v["verdict"] == "drop"
        ]
        original = self.log.get(f"qa_total:{i}") or total
        drop = [d for d in dict.fromkeys(drop) if d][: max(0, total - (original + 1) // 2)]
        self.log.emit(
            "triage", "architect", i, {**verdict, "dropped": drop},
            {f"triaged:{i}": count + 1, f"qa_total:{i}": original},
        )
        self.notes.append(
            f"slice-{i}", "Triage",
            "\n".join(f"- {v['name']}: {v['verdict']}. {v['reason']}" for v in verdict["tests"])
            + f"\nDropped: {', '.join(drop) or 'none'}",
        )
        if not drop:
            return None
        self.notes.lesson(
            f"slice {i} ({t['title']}): QA wrote unsatisfiable tests; dropped "
            + "; ".join(f"{v['name']}: {v['reason']}" for v in verdict["tests"] if v["verdict"] == "drop")
        )
        pruned = dict(qa, files=[dict(f) for f in qa["files"]])
        for f in pruned["files"]:
            names = [d.partition("::")[2] for d in drop if d.partition("::")[0] == f["path"]]
            if names:
                f["content"] = drop_tests(f["content"], names)
        reasons = "; ".join(f"{v['name']}: {v['reason']}" for v in verdict["tests"] if v["verdict"] == "drop")
        self.log.emit(
            "tests_pruned",
            "architect",
            i,
            {"dropped": drop, "message": reasons[:600]},
            {f"qa:{i}": pruned, f"failing:{i}": None, f"fail_streak:{i}": 0, f"tries:{i}": 0,
             f"diff:{i}": None, f"error:{i}": None,
             f"feedback:{i}": "Removed tests that contradicted the spec: " + reasons[:800]},
        )
        return pruned

    def rescope(self, i, problem):
        rescoped = int(self.log.get(f"rescoped:{i}") or 0)
        if rescoped >= self.cfg.get("rescopes", 2):
            return False
        tests = self.log.get(f"qa:{i}")
        if not tests:
            return False
        verdict = self.model.ask(
            "rescope",
            "architect",
            i,
            dict(
                task=self.log.get("plan")["tasks"][i],
                tests=encoded(tests)[:1700],
                failure=(str(problem)[:700] + "\n" + self.log.get(f"feedback:{i}", ""))[:1100]
                + "\nSlice history:\n" + self.notes.history(i, 3, 600),
            ),
            brief=self.notes.brief(self.log.get("plan"), i),
        )
        self.notes.append(f"slice-{i}", "Rescope", f"{verdict['action']}: {verdict['rationale']}")
        if verdict["action"] != "repair_implementation":
            self.notes.lesson(f"slice {i}: re-scoped ({verdict['action']}): {verdict['rationale']}")
        updates = {
            f"rescoped:{i}": rescoped + 1,
            f"failing:{i}": None,
            f"fail_streak:{i}": 0,
            f"qa_total:{i}": None,
            f"feedback:{i}": verdict["rationale"],
            f"tries:{i}": 0,
            f"diff:{i}": None,
            f"error:{i}": None,
        }
        if verdict["action"] == "repair_test":
            updates[f"qa:{i}"] = None
            updates[f"qa_guidance:{i}"] = verdict["rationale"]
            for f in tests["files"]:
                name = safe_path(f["path"])
                if name.startswith(f"tests/s{i}/"):
                    (self.root / f"slice-{i}" / name).unlink(missing_ok=True)
        self.log.emit("rescope", "architect", i, verdict, updates)
        return verdict["action"] != "operator"

    def slice(self, i, t, worker):
        role = t["role"]
        agent = "asset" if role == "asset" else "implementer-" + str(worker)
        branch = f"slice-{i}"
        ws = self.root / branch
        state = self.log.get(f"state:{i}")
        if state == "done":
            return
        self.state(i, agent, "in_progress", t["title"])
        try:
            with self.merge_lock:
                if not (ws / ".git").exists():
                    if ws.exists() and any(ws.iterdir()):
                        raise RuntimeError("Incomplete worktree needs inspection")
                    git(self.repo, "worktree", "add", "-b", branch, str(ws), "main")
            prefix = f"tests/s{i}/"

            def qa_check(q):
                # Keep each QA suite independently addressable even when the model
                # uses the conventional tests/ prefix instead of its slice directory.
                for f in q["files"]:
                    old = safe_path(f["path"])
                    if not old.startswith(prefix):
                        name = prefix + old.removeprefix("tests/")
                        f["path"] = name
                        q["command"] = [a.replace(old, name) for a in q["command"]]
                q["command"] = [
                    prefix.rstrip("/") if a in ("tests", "tests/") else a
                    for a in q["command"]
                ]
                if q["command"][:1] == ["pytest"] and not any(
                    prefix in a for a in q["command"]
                ):
                    q["command"].append(prefix)
                for f in q["files"]:
                    if not safe_path(f["path"]).startswith(prefix):
                        raise ValueError("Use test paths under " + prefix)
                cmd = q["command"]
                q["files"] = [
                    f
                    for f in q["files"]
                    if Path(f["path"]).name.lower().startswith("test_")
                    or f["path"].endswith(".json")
                ]
                # Models sometimes repeat a path; keep the copy with the most test functions.
                unique = {}
                for f in q["files"]:
                    key = f["path"].casefold()
                    score = f["content"].count("def test")
                    if key not in unique or score > unique[key]["content"].count("def test"):
                        unique[key] = f
                q["files"] = list(unique.values())
                for f in q["files"]:
                    if f["path"].endswith(".py"):
                        # pytest collects test functions itself; a module-level call turns
                        # every failure into an opaque collection error.
                        f["content"] = re.sub(
                            r"(?m)^test_\w+\(\)[ \t]*$\n?", "", f["content"]
                        )
                        # A forgotten import is the most common QA lint failure.
                        if "pytest." in f["content"] and not re.search(
                            r"(?m)^\s*(import pytest|from pytest import)", f["content"]
                        ):
                            f["content"] = "import pytest\n" + f["content"]
                later = {
                    name
                    for j, other in enumerate(self.log.get("plan")["tasks"])
                    if j != i and j not in t["depends"]
                    for name in other["files"]
                    if not (ws / name).exists()
                }
                for f in q["files"]:
                    if any(
                        name.casefold() in f["content"].casefold() for name in later
                    ):
                        raise ValueError(
                            "Test only this slice's acceptance criteria. Unavailable files: "
                            + encoded(sorted(later))
                        )
                files = [f["path"] for f in q["files"]]
                if not any(Path(n).name.startswith("test_") for n in files):
                    raise ValueError("Return at least one runnable test_* file")
                kept = []
                for f in q["files"]:
                    if f["path"].endswith(".py"):
                        try:
                            found = test_spans(f["content"])
                        except SyntaxError as e:
                            raise ValueError(f"{f['path']} is not valid Python: {e}") from None
                        if not found:
                            continue  # an empty or helper-only file adds nothing
                    kept.append(f)
                q["files"] = kept
                if not any(f["path"].endswith(".py") for f in kept) and any(
                    p.endswith(".py") for p in files
                ):
                    raise ValueError("The test files have no test_* functions; write real tests")
                names = {f["path"] for f in kept}
                q["command"] = [
                    a for a in q["command"] if not (a.endswith(".py") and a.startswith(prefix) and a not in names)
                ]
                files = [f["path"] for f in q["files"]]
                if all(
                    n.endswith((".py", ".json", ".txt", ".md")) for n in files
                ) and any(n.endswith(".py") for n in files):
                    # Pytest collects both unittest and pytest suites, including nonstandard filenames.
                    scripts = [
                        n
                        for n in files
                        if n.endswith(".py") and Path(n).name.startswith("test")
                    ]
                    if scripts:
                        cmd = q["command"] = [
                            "python",
                            "-m",
                            "pytest",
                            "--import-mode=importlib",
                            "-q",
                            *scripts,
                        ]
                if cmd[0] not in (
                    "python",
                    "pytest",
                    "node",
                    "godot",
                    "npm",
                ) or not any(prefix in a for a in cmd):
                    raise ValueError(
                        "Invoke an actual test file/directory under "
                        + prefix
                        + " with python, pytest, node or godot"
                    )
                if cmd[0] == "godot" and "--headless" not in cmd:
                    cmd.insert(1, "--headless")
                if any(arg in ("-c", "-e", "--eval", "-Command") for arg in cmd):
                    raise ValueError("Invoke test files directly")
                # Exercise QA against a pristine pre-change tree before saving its suite.
                with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                    baseline = Path(tmp)
                    git(baseline, "init", "-b", "main")
                    for name in git(
                        ws, "ls-tree", "-r", "--name-only", "HEAD"
                    ).splitlines():
                        path = baseline / safe_path(name)
                        path.parent.mkdir(parents=True, exist_ok=True)
                        import subprocess

                        path.write_bytes(
                            subprocess.check_output(
                                [
                                    "git",
                                    "-C",
                                    str(ws),
                                    "cat-file",
                                    "blob",
                                    "HEAD:" + name,
                                ],
                                timeout=15,
                            )
                        )
                    write_files(baseline, q["files"], lambda p: p.startswith(prefix))
                    git(baseline, "add", "--all")
                    try:
                        self.verify(baseline, [cmd], "qa", f"baseline:{i}")
                    except RuntimeError as e:
                        failed = failed_command(e)
                        if failed is None:
                            raise
                        if failed != cmd:
                            # A build/lint step failed before the suite ran.
                            raise ValueError(
                                "Repair QA build/lint errors before testing: "
                                + str(e)[-900:]
                            ) from e
                        if re.search(r"no tests ran|collected 0 items", str(e)):
                            raise ValueError(
                                "The runner found no tests. Write test_* functions in the files the command runs."
                            ) from e
                    else:
                        raise ValueError(
                            "Tests already pass before implementation. Assert the missing acceptance behavior."
                        )

            interfaces = [
                {
                    "files": self.log.get("plan")["tasks"][d]["files"],
                    "interface": self.log.get("plan")["tasks"][d]["interface"],
                }
                for d in t["depends"]
            ]
            qa = self.checkpoint(
                f"qa:{i}",
                "qa",
                dict(
                    task=t,
                    playbook=self.guide,
                    interfaces=self.log.get(f"qa_guidance:{i}", "")
                    + "\n"
                    + encoded(interfaces)
                    + "\n"
                    + t["interface"]
                    + "\nWrite tests in "
                    + prefix
                    + " and use that path in the runner argv. Place any cases.json there.",
                ),
                qa_check,
                brief=self.notes.brief(self.log.get("plan"), i),
            )
            write_files(ws, qa["files"], lambda p: p.startswith(prefix))
            base = self.log.get(f"base:{i}") or git(ws, "rev-parse", "HEAD")
            self.log.emit(
                "assigned", agent, i, {"message": t["title"]}, {f"base:{i}": base}
            )
            approved = self.log.get(f"approved:{i}")
            tests = "\n".join(
                f"--- {f['path']}\n{f['content']}" for f in qa["files"]
            ) + "\nRunner: " + encoded(qa["command"])
            deps = {}
            for dependency in interfaces:
                for filename in dependency["files"]:
                    if (ws / filename).is_file():
                        text = (ws / filename).read_text(encoding="utf8")
                        deps[filename] = text if len(text) < 1500 else signatures(filename, text)
            project = [
                n for n in git(ws, "ls-files").splitlines() if not n.startswith("tests/")
            ]
            while not approved:
                attempt = self.log.get(f"tries:{i}", 0)
                if attempt > self.cfg["retries"]:
                    # Out of attempts: first ask whether the remaining failures are bad tests.
                    failing = self.log.get(f"failing:{i}") or []
                    pruned = failing and self.triage(
                        i, t, qa, failing, self.log.get(f"feedback:{i}", "")
                    )
                    if pruned:
                        qa = pruned
                        write_files(ws, qa["files"], lambda p: p.startswith(prefix))
                        tests = "\n".join(
                            f"--- {f['path']}\n{f['content']}" for f in qa["files"]
                        ) + "\nRunner: " + encoded(qa["command"])
                        continue
                    raise RuntimeError(
                        "Retry cap reached. Inspect the slice and re-scope."
                    )
                feedback = self.log.get(f"feedback:{i}", "")
                history = self.notes.history(i)
                if history and attempt:
                    feedback += "\nEarlier attempts (from the slice note):\n" + history
                brief = self.notes.brief(self.log.get("plan"), i)
                # Cheapest adequate model first; climb the role's ladder after failures.
                level = self.log.get(f"level:{i}", 0) + (
                    1 if attempt >= self.cfg.get("escalate_after", 2) else 0
                )
                self.log.emit(
                    "attempt",
                    agent,
                    i,
                    {"attempt": attempt + 1, "level": level},
                    {f"tries:{i}": attempt + 1},
                )
                targets = list(t["files"])
                if feedback and attempt and len(targets) > 1:
                    named = [
                        f for f in targets
                        if f in feedback or Path(f).name in feedback
                    ]
                    targets = named or targets
                per_file = len(targets) > 1 and self.cfg.get("per_file", True)
                groups = [[f] for f in targets] if per_file else [targets]
                written, agent_notes = {}, []
                for group in groups:
                    source = dict(deps)
                    for f in t["files"]:
                        if (ws / f).is_file():
                            text = (ws / f).read_text(encoding="utf8")
                            source[f] = text if f in group else signatures(f, text)
                    source["_project_files"] = ", ".join(project)[:600]
                    extra = ""
                    if per_file:
                        extra = (
                            f"This request writes ONLY {group[0]}. The slice's other files: "
                            + ", ".join(x for x in t["files"] if x not in group)
                            + ". Keep names consistent with them and with the tests."
                        )
                    try:
                        candidate = self.model.ask(
                            role,
                            agent,
                            i,
                            dict(
                                task={**t, "files": group},
                                source=source,
                                feedback=feedback,
                                playbook=self.guide,
                                tests=tests,
                            ),
                            bump=level,
                            workspace=ws,
                            extra=extra,
                            brief=brief,
                        )
                        if candidate.get("notes"):
                            agent_notes.append(candidate["notes"])
                    except ValueError as e:
                        # A malformed or oversized reply is a repairable attempt, not a blocker.
                        self.log.emit("reply_rejected", agent, i, {"message": str(e)[:300]})
                        continue
                    # Keep the last non-empty version of each owned path; models sometimes
                    # repeat a path or emit an empty placeholder before the real file.
                    owned = {}
                    for f in candidate["files"]:
                        if f["path"] in group and (f["content"].strip() or f["path"] not in owned):
                            owned[f["path"]] = f
                    owned = [f for f in owned.values() if f["content"].strip() or f["path"].endswith("__init__.py")]
                    if owned:
                        write_files(ws, owned, lambda p: p in group)
                        written.update({f["path"]: True for f in owned})
                self.notes.attempt(i, attempt + 1, level, list(written), "\n".join(agent_notes))
                if not written:
                    self.state(
                        i,
                        agent,
                        "in_progress",
                        "Repair file ownership",
                        **{
                            f"feedback:{i}": "Return files with these exact paths: "
                            + encoded(t["files"])
                        },
                    )
                    continue
                git(ws, "add", "--all")
                diff = git(ws, "diff", "--cached", base, "--", *t["files"])
                signature = digest(diff)
                if not diff or signature == self.log.get(f"diff:{i}"):
                    self.notes.result(i, attempt + 1, "No change: the patch repeated an earlier one.")
                    if self.escalate(i):
                        continue
                    if attempt >= self.cfg["retries"]:
                        raise RuntimeError("Repeated or empty patch. Re-scope this slice.")
                    # Out of model rungs: say plainly that nothing changed and retry.
                    previous = self.log.get(f"feedback:{i}", "")
                    note = (
                        "Your last reply did not change the code"
                        + (" and the same failure remains. " if previous else ". ")
                        + "Edit the code so that the failing assertion passes; do not resend the same file.\n"
                    )
                    self.state(
                        i, agent, "in_progress", "Repeated patch",
                        **{f"feedback:{i}": note + previous.removeprefix(note)[-1300:]},
                    )
                    continue
                try:
                    evidence = self.verify(ws, [qa["command"]], "qa", i)
                    if role != "asset" and self.cfg.get("review", "on") != "off":
                        self.state(i, "reviewer", "in_review", t["title"])
                        review = self.model.ask(
                            "reviewer",
                            "reviewer",
                            i,
                            dict(task=t, diff=diff[:12000], evidence=evidence),
                            brief=brief,
                        )
                        self.log.emit("review_verdict", "reviewer", i, review)
                        rejected = self.log.get(f"rejections:{i}", 0)
                        if not review["approved"]:
                            if rejected < self.cfg.get("review_rejections", 1):
                                self.log.emit(
                                    "review_rejected", "reviewer", i, review,
                                    {f"rejections:{i}": rejected + 1},
                                )
                                raise RuntimeError(
                                    "Tests passed but review requested changes: "
                                    + review["feedback"]
                                )
                            # Tests are the gate; further style objections are notes.
                            self.log.emit("review_noted", "reviewer", i, review)
                except RuntimeError as e:
                    error = failure_brief(e)
                    repeated = self.log.get(f"error:{i}") == digest(error)
                    # The same failing tests across different patches suggest the tests,
                    # not the code, are wrong: hand them to the Architect sooner.
                    failing = sorted(set(FAILED_TEST.findall(str(e))))
                    same = failing and failing == self.log.get(f"failing:{i}")
                    streak = self.log.get(f"fail_streak:{i}", 0) + 1 if same else 1
                    self.notes.result(i, attempt + 1, "Failed.", failing, "" if failing else error)
                    self.state(
                        i,
                        agent,
                        "in_progress",
                        "Repair requested",
                        **{
                            f"feedback:{i}": error,
                            f"error:{i}": digest(error),
                            f"diff:{i}": signature,
                            f"failing:{i}": failing,
                            f"fail_streak:{i}": streak,
                        },
                    )
                    if streak >= self.cfg.get("stuck_after", 3):
                        pruned = self.triage(i, t, qa, failing, error)
                        if pruned:
                            qa = pruned
                            write_files(ws, qa["files"], lambda p: p.startswith(prefix))
                            tests = "\n".join(
                                f"--- {f['path']}\n{f['content']}" for f in qa["files"]
                            ) + "\nRunner: " + encoded(qa["command"])
                            continue
                        raise RuntimeError(
                            f"Repeated failure: the same tests failed in {streak} different patches: "
                            + ", ".join(failing)[:600] + "\n" + error
                        )
                    if repeated and not self.escalate(i):
                        raise RuntimeError("Repeated failure: " + error)
                    continue
                if git(ws, "diff", "--cached", "--name-only"):
                    git(ws, "commit", "-m", t["title"])
                approved = git(ws, "rev-parse", "HEAD")
                self.log.emit(
                    "commit", agent, i, {"sha": approved}, {f"approved:{i}": approved}
                )
                self.notes.result(i, attempt + 1, "Passed: tests green" + ("" if role == "asset" else ", review done") + ".")
                self.notes.handoff(
                    i, approved, t["files"],
                    "\n".join(
                        f"# {f}\n" + signatures(f, (ws / f).read_text(encoding="utf8"))
                        for f in t["files"] if (ws / f).is_file()
                    ),
                    "\n".join(agent_notes),
                )
            with self.merge_lock:
                git(self.repo, "merge", "--no-edit", approved)
                git(self.repo, "tag", "-f", f"milestone-{i + 1}", approved)
                self.state(i, "integrator", "done", t["title"])
        except Exception as e:
            state = (
                "blocked"
                if isinstance(e, (ValueError, RuntimeError, OSError))
                else "failed"
            )
            self.state(i, agent, state, str(e))
            raise

    def run(self, idea=None, kind=None, remote=None):
        with exclusive(self.root):
            if self.log.get("complete"):
                return self.repo
            if self.log.get("start") is None:
                if not idea:
                    raise ValueError("New run requires an idea")
                self.log.emit(
                    "run_started",
                    "orchestrator",
                    "run",
                    {"message": idea},
                    {
                        "idea": idea,
                        "start": time.time(),
                        "kind": kind,
                        "remote": remote,
                    },
                )
            idea = self.log.get("idea")
            memory = self.root / "memory.md"
            if not memory.exists():
                memory.write_text("User idea: " + idea[:500], encoding="utf8")
            try:
                self.kind = (
                    self.log.get("kind")
                    or self.checkpoint("route", "orchestrator", dict(idea=idea))[
                        "playbook"
                    ]
                )
                if (
                    not self.log.get("kind")
                    and self.kind.startswith("mcp-")
                    and not re.search(r"\bmcp\b|model context protocol", idea, re.I)
                ):
                    self.kind = "generic"
                self.guide = BOOKS[self.kind].GUIDE
                self.notes.start(idea, self.kind)
                self.toolbox.skills.kind = self.kind
                spec = self.checkpoint(
                    "spec", "planner", dict(idea=idea, playbook=self.guide)
                )
                if spec.get("question"):
                    answer = self.log.get("answer")
                    if not answer:
                        self.log.emit(
                            "clarification",
                            "planner",
                            "spec",
                            {"message": spec["question"]},
                        )
                        raise RuntimeError(
                            spec["question"] + " Reply with resume ID --answer TEXT."
                        )
                    spec = self.checkpoint(
                        "clarified_spec",
                        "planner",
                        dict(
                            idea=idea + "\nClarification: " + answer,
                            playbook=self.guide,
                        ),
                    )
                    if spec.get("question"):
                        raise RuntimeError(spec["question"])
                scaffold = BOOKS[self.kind].scaffold(self.kind)
                plan = self.checkpoint(
                    "plan",
                    "architect",
                    dict(spec=spec, playbook=self.guide, scaffold=list(scaffold)),
                    lambda p: validate_plan(p, getattr(BOOKS[self.kind], "RESERVED", ())),
                )
                self.notes.plan(spec, plan)
                if not self.log.get("initialized"):
                    self.repo.mkdir(exist_ok=True)
                    git(self.repo, "init", "-b", "main")
                    write_files(
                        self.repo,
                        [dict(path=k, content=v) for k, v in scaffold.items()],
                        lambda p: True,
                    )
                    git(self.repo, "add", "--all")
                    if not git(self.repo, "rev-list", "--all"):
                        git(
                            self.repo,
                            "commit",
                            "--allow-empty",
                            "-m",
                            "Initialize project scaffold",
                        )
                    layout = "\n".join(
                        f"- slice {n}: {t['title']} -> {', '.join(t['files'])}"
                        for n, t in enumerate(plan["tasks"])
                    )
                    memory.write_text(
                        (plan["conventions"] + "\nAssumptions: " + encoded(spec["assumptions"]))[:700]
                        + "\nSlices (each owns only its files):\n"
                        + layout[:1200],
                        encoding="utf8",
                    )
                    for i, t in enumerate(plan["tasks"]):
                        self.state(i, "orchestrator", "pending", t["title"])
                    self.log.emit(
                        "scaffolded",
                        "architect",
                        "run",
                        {"files": list(scaffold)},
                        {"initialized": True, "kind": self.kind},
                    )
                tasks = plan["tasks"]
                stuck = {}
                while True:
                    self.model.remaining()
                    done = {
                        i
                        for i in range(len(tasks))
                        if self.log.get(f"state:{i}") == "done"
                    }
                    if len(done) == len(tasks):
                        break
                    ready = [
                        i
                        for i, t in enumerate(tasks)
                        if i not in done and set(t["depends"]) <= done
                    ]
                    ready = [i for i in ready if i not in stuck]
                    if not ready:
                        if stuck:
                            raise RuntimeError(
                                "Blocked slices "
                                + ", ".join(f"{k} ({tasks[k]['title']}): {v[:300]}" for k, v in stuck.items())
                                + ". Inspect with replay, then resume with --repair N --feedback TEXT."
                            )
                        raise RuntimeError("Task graph stalled")
                    with concurrent.futures.ThreadPoolExecutor(
                        self.cfg["workers"]
                    ) as pool:
                        batch = [
                            pool.submit(self.slice, i, tasks[i], n + 1)
                            for n, i in enumerate(ready[: self.cfg["workers"]])
                        ]
                        for index, future in zip(ready, batch):
                            try:
                                future.result()
                            except (RuntimeError, ValueError, OSError) as problem:
                                if "budget reached" in str(problem):
                                    raise
                                if not (
                                    any(
                                        s in str(problem)
                                        for s in ("Repeated", "Retry cap", "empty patch")
                                    )
                                    and self.rescope(index, problem)
                                ):
                                    # Keep building independent slices; report at the end.
                                    stuck[index] = str(problem)
                evidence = self.verify(
                    self.repo,
                    [self.log.get(f"qa:{i}")["command"] for i in range(len(tasks))],
                    "integrator",
                    "release",
                    True,
                )
                if not (self.repo / "README.md").read_text(encoding="utf8").strip():
                    raise ValueError("Missing README")
                verdict = self.checkpoint(
                    "release",
                    "integrator",
                    dict(
                        spec=spec, slices=[t["title"] for t in tasks], evidence=evidence
                    ),
                )
                if not verdict["approved"]:
                    # All acceptance suites passed together; the verdict is advisory
                    # unless the operator asks for a blocking release review.
                    if self.cfg.get("release_review", "advisory") == "blocking":
                        raise RuntimeError(verdict["feedback"])
                    self.log.emit("release_notes", "integrator", "release", verdict)
                sha = git(self.repo, "rev-parse", "HEAD")
                remote = self.log.get("remote")
                if remote:
                    self.publish(remote, sha)
                self.log.emit(
                    "completed",
                    "integrator",
                    "run",
                    {"sha": sha},
                    {"complete": True, "release_sha": sha},
                )
                self.notes.append("index", "Release", f"Commit `{sha[:10]}`. All acceptance suites passed together.\n"
                                  + ("Release review: " + verdict["feedback"][:400]))
                self.notes.finish("released")
                return self.repo
            except Exception as e:
                self.log.emit("error", "orchestrator", "run", {"message": str(e)})
                try:
                    self.notes.append("index", "Stopped", str(e)[:800])
                    self.notes.status("blocked")
                except OSError:
                    pass
                raise

    def publish(self, remote, sha):
        if not re.fullmatch(
            r"(https://[\w.-]+(?::\d+)?/[\w./-]+|git@[\w.-]+:[\w./-]+)", remote
        ):
            raise ValueError(
                "Use an HTTPS or SSH Git remote without credentials in the URL"
            )
        ref = "refs/heads/factory/" + self.root.name
        git(self.repo, "push", remote, sha + ":" + ref)
        self.log.emit("published", "publisher", "run", {"ref": ref, "sha": sha})
