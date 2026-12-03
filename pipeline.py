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


def validate_plan(plan):
    owners = set()
    for i, t in enumerate(plan["tasks"]):
        if any(d >= i for d in t["depends"]):
            raise ValueError("Dependencies must refer to earlier task indices")
        for f in t["files"]:
            name = safe_path(f).casefold()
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
        self.merge_lock = threading.Lock()

    def checkpoint(self, key, role, fields, check=None, agent=None):
        prior = self.log.get(key)
        if prior is not None:
            return prior
        for attempt in range(3):
            doc_only = role == "qa" and fields["task"]["files"] == ["README.md"]
            value = self.model.ask(
                "doc_qa" if doc_only else role, agent or role, key, fields
            )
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

    def rescope(self, i, problem):
        if self.log.get(f"rescoped:{i}"):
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
                failure=self.log.get(f"feedback:{i}", str(problem))[-1200:],
            ),
        )
        updates = {
            f"rescoped:{i}": True,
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
                        if "+ " + json.dumps(cmd) not in str(e):
                            if "+ [" in str(e):
                                raise ValueError(
                                    "Repair QA build/lint errors before testing: "
                                    + str(e)[-900:]
                                ) from e
                            raise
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
            )
            write_files(ws, qa["files"], lambda p: p.startswith(prefix))
            base = self.log.get(f"base:{i}") or git(ws, "rev-parse", "HEAD")
            self.log.emit(
                "assigned", agent, i, {"message": t["title"]}, {f"base:{i}": base}
            )
            approved = self.log.get(f"approved:{i}")
            while not approved:
                attempt = self.log.get(f"tries:{i}", 0)
                if attempt > self.cfg["retries"]:
                    raise RuntimeError(
                        "Retry cap reached. Inspect the slice and re-scope."
                    )
                feedback = self.log.get(f"feedback:{i}", "")
                source = {
                    f: (ws / f).read_text(encoding="utf8")[:900]
                    for f in t["files"]
                    if (ws / f).is_file()
                }
                for dependency in interfaces:
                    for filename in dependency["files"]:
                        if (ws / filename).is_file() and len(encoded(source)) < 1700:
                            source[filename] = (ws / filename).read_text(
                                encoding="utf8"
                            )[:500]
                self.log.emit(
                    "attempt",
                    agent,
                    i,
                    {"attempt": attempt + 1},
                    {f"tries:{i}": attempt + 1},
                )
                candidate = self.model.ask(
                    role,
                    agent,
                    i,
                    dict(task=t, source=source, feedback=feedback, playbook=self.guide),
                )
                owned = [f for f in candidate["files"] if f["path"] in t["files"]]
                omitted = [
                    f["path"] for f in candidate["files"] if f["path"] not in t["files"]
                ]
                if omitted:
                    self.log.emit("scope_filtered", agent, i, {"ignored": omitted})
                if not owned:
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
                write_files(ws, owned, lambda p: p in t["files"])
                git(ws, "add", "--all")
                diff = git(ws, "diff", "--cached", base, "--", *t["files"])
                signature = digest(diff)
                if not diff or signature == self.log.get(f"diff:{i}"):
                    raise RuntimeError("Repeated or empty patch. Re-scope this slice.")
                try:
                    evidence = self.verify(ws, [qa["command"]], "qa", i)
                    self.state(i, "reviewer", "in_review", t["title"])
                    # Review every hunk, in bounded pieces; all chunks must pass.
                    for j in range(0, len(diff), 2000):
                        review = self.model.ask(
                            "reviewer",
                            "reviewer",
                            i,
                            dict(task=t, diff=diff[j : j + 2000], evidence=evidence),
                        )
                        self.log.emit("review_verdict", "reviewer", i, review)
                        if not review["approved"]:
                            raise RuntimeError(review["feedback"])
                except RuntimeError as e:
                    error = str(e)[-1500:]
                    if self.log.get(f"error:{i}") == digest(error):
                        raise RuntimeError("Repeated failure: " + error)
                    self.state(
                        i,
                        agent,
                        "in_progress",
                        "Repair requested",
                        **{
                            f"feedback:{i}": error,
                            f"error:{i}": digest(error),
                            f"diff:{i}": signature,
                        },
                    )
                    continue
                if git(ws, "diff", "--cached", "--name-only"):
                    git(ws, "commit", "-m", t["title"])
                approved = git(ws, "rev-parse", "HEAD")
                self.log.emit(
                    "commit", agent, i, {"sha": approved}, {f"approved:{i}": approved}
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
                    validate_plan,
                )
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
                    memory.write_text(
                        (
                            plan["conventions"]
                            + "\nAssumptions: "
                            + encoded(spec["assumptions"])
                        )[:700],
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
                    if not ready:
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
                            except RuntimeError as problem:
                                if not any(
                                    s in str(problem)
                                    for s in ("Repeated", "Retry cap", "empty patch")
                                ) or not self.rescope(index, problem):
                                    raise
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
                    raise RuntimeError(verdict["feedback"])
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
                return self.repo
            except Exception as e:
                self.log.emit("error", "orchestrator", "run", {"message": str(e)})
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
