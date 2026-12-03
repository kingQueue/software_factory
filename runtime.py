"""Trusted controller. Workers receive snapshots and have no access to this process."""

import ipaddress
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from contracts import PROMPTS, SCHEMAS, input_schema, validate

ROOT = Path(__file__).resolve().parent


def encoded(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def config(path):
    source = Path(path).read_text(encoding="utf-8")
    try:
        cfg = json.loads(source)
    except json.JSONDecodeError:
        import yaml

        cfg = yaml.safe_load(source)
    u = urlsplit(cfg["endpoint"])
    if (
        u.scheme not in ("https", "http")
        or u.username
        or u.password
        or not (
            u.hostname == "localhost" or ipaddress.ip_address(u.hostname).is_loopback
        )
    ):
        raise ValueError("Inference endpoint must use a loopback address")
    for k in (
        "concurrency",
        "workers",
        "iterations",
        "token_budget",
        "context",
        "output",
        "request_seconds",
        "wall_seconds",
        "test_seconds",
    ):
        if type(cfg[k]) != int or cfg[k] < 1:
            raise ValueError(k)
    if cfg["engine"] not in ("docker", "podman"):
        raise ValueError("Unknown sandbox engine")
    if cfg["output"] + 512 >= cfg["context"]:
        raise ValueError("Insufficient input context")
    return cfg


class Ledger:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(
            self.folder / "run.sqlite", check_same_thread=False, timeout=15
        )
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, agent TEXT, task TEXT, detail TEXT);
        CREATE TRIGGER IF NOT EXISTS keep_events BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'append-only events'); END;
        CREATE TRIGGER IF NOT EXISTS preserve_events BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'append-only events'); END;
        CREATE TABLE IF NOT EXISTS checkpoints(key TEXT PRIMARY KEY, value TEXT);
        """)

    def get(self, k, default=None):
        with self.lock:
            row = self.db.execute(
                "SELECT value FROM checkpoints WHERE key=?", (k,)
            ).fetchone()
            return json.loads(row[0]) if row else default

    def emit(self, kind, agent, task, detail, updates=None):
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO events(ts,kind,agent,task,detail) VALUES(?,?,?,?,?)",
                (time.time(), kind, agent, str(task), encoded(detail)),
            )
            self.db.executemany(
                "INSERT OR REPLACE INTO checkpoints VALUES(?,?)",
                [(k, encoded(v)) for k, v in (updates or {}).items()],
            )

    def events(self, after):
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM events WHERE id>? ORDER BY id LIMIT 256", (after,)
            ).fetchall()
        return [
            dict(id=i, ts=t, kind=k, agent=a, task=s, detail=json.loads(d))
            for i, t, k, a, s, d in rows
        ]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("Endpoint redirects disabled")


class Model:
    def __init__(self, cfg, log):
        self.cfg, self.log = cfg, log
        self.slots = threading.BoundedSemaphore(cfg["concurrency"])
        self.http = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect()
        )

    def remaining(self):
        t = self.log.get("start") + self.cfg["wall_seconds"] - time.time()
        if t < 1:
            raise RuntimeError("Run wall-clock budget reached")
        return t

    def ask(self, role, agent, task, fields, image=None):
        fields = {k: v if isinstance(v, str) else encoded(v) for k, v in fields.items()}
        validate(fields, input_schema(role))
        import copy

        schema = copy.deepcopy(SCHEMAS[role])
        if role in ("implementer", "asset"):
            schema["properties"]["files"]["items"]["properties"]["path"] = {
                "enum": json.loads(fields["task"])["files"]
            }
        if role == "qa" and str(task).startswith("qa:"):
            index = str(task).split(":")[-1]
            schema["properties"]["files"]["items"]["properties"]["path"].update(
                pattern=rf"^tests/s{index}/(test_[A-Za-z0-9_]+[.](py|js|ts|gd)|cases[.]json)$"
            )
        memory = (self.log.folder / "memory.md").read_text(encoding="utf8")
        system = (
            PROMPTS[role]
            + " Return exactly one JSON object matching "
            + encoded(schema)
            + "\nProject memory:\n"
            + memory
        )
        library = Path(self.cfg.get("docs", ROOT / "docs"))
        if not library.is_absolute():
            library = ROOT / library
        terms = set(re.findall(r"[a-z]{4,}", encoded(fields).lower()))
        matches = []
        if role not in ("orchestrator", "planner") and library.is_dir():
            for path in sorted(library.glob("*.md")):
                if path.stat().st_size > 262144:
                    continue
                for paragraph in path.read_text(encoding="utf8").split("\n\n"):
                    score = len(
                        terms.intersection(re.findall(r"[a-z]{4,}", paragraph.lower()))
                    )
                    if score:
                        matches.append((score, path.name, paragraph))
        if matches:
            _, name, excerpt = max(matches)
            system += "\nLocal reference (" + name + "): " + excerpt[:380]
        messages = [
            dict(role="system", content=system),
            dict(role="user", content=encoded(fields)),
        ]
        route = self.cfg["roles"][
            {"rescope": "architect", "doc_qa": "qa"}.get(role, role)
        ]
        context = min(self.cfg["context"], route.get("context", self.cfg["context"]))
        output = min(self.cfg["output"], route.get("output", self.cfg["output"]))
        for attempt in range(3):
            self.log.emit("queued", agent, task, {"role": role})
            with self.slots:
                # Byte fallback is conservative for byte-level Qwen tokenizers. Reserve template overhead.
                bound = (
                    sum(len(m["content"].encode()) + 32 for m in messages)
                    + 128
                    + output
                )
                if image:
                    bound += 2048
                if bound > context:
                    raise ValueError(
                        f"{role} needs a smaller slice: context limit exceeded ({bound})"
                    )
                with self.log.lock:
                    total = self.log.get("charged", 0) + bound
                    calls = self.log.get("calls", 0) + 1
                    if (
                        total > self.cfg["token_budget"]
                        or calls > self.cfg["iterations"]
                    ):
                        raise RuntimeError("Global inference budget reached")
                    self.log.emit(
                        "model_started",
                        agent,
                        task,
                        {"role": role},
                        {"charged": total, "calls": calls},
                    )
                data = dict(
                    model=self.cfg["models"][route["model"]],
                    messages=messages,
                    temperature=route["temperature"],
                    max_tokens=output,
                    stream=False,
                    response_format={"type": "json_object"},
                )
                if self.cfg.get("structured_mode", "json_schema") == "json_schema":
                    data["response_format"] = {
                        "type": "json_schema",
                        "json_schema": {"name": role + "_response", "schema": schema},
                    }
                if image:
                    data["messages"] = [
                        *messages,
                        dict(
                            role="user",
                            content=[
                                dict(
                                    type="image_url",
                                    image_url=dict(
                                        url="data:image/png;base64," + image
                                    ),
                                )
                            ],
                        ),
                    ]
                req = urllib.request.Request(
                    self.cfg["endpoint"].rstrip("/") + "/chat/completions",
                    data=encoded(data).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with self.http.open(
                    req, timeout=min(self.cfg["request_seconds"], self.remaining())
                ) as r:
                    reply = json.loads(r.read(2_000_000))
                self.log.emit(
                    "model_finished", agent, task, {"usage": reply.get("usage", {})}
                )
            try:
                value = json.loads(reply["choices"][0]["message"]["content"])
                validate(value, schema)
                return value
            except (KeyError, TypeError, ValueError, IndexError) as exc:
                self.log.emit("schema_error", agent, task, {"message": str(exc)})
                messages = messages[:2] + [
                    dict(
                        role="user",
                        content="Regenerate the complete response. Validation failed: "
                        + str(exc)[:300],
                    )
                ]
        raise ValueError("Structured output failed three validation attempts")


def safe_path(name):
    if not isinstance(name, str) or len(name) > 200:
        raise ValueError("Invalid project path")
    for part in name.split("/"):
        if (
            not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part)
            or part.endswith(".")
            or part.split(".")[0].upper()
            in {
                "CON",
                "PRN",
                "AUX",
                "NUL",
                *(f"COM{i}" for i in range(10)),
                *(f"LPT{i}" for i in range(10)),
            }
        ):
            raise ValueError(f"Invalid project path {name!r}")
    return name


def write_files(root, files, allowed):
    seen = set()
    for f in files:
        name = safe_path(f["path"])
        if not allowed(name) or name.casefold() in seen:
            raise ValueError(f"File outside assignment: {name}")
        seen.add(name.casefold())
        p = root / name
        if not p.resolve().is_relative_to(root.resolve()):
            raise ValueError("Path escapes repository")
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".factory-tmp")
        tmp.write_text(f["content"], encoding="utf8")
        tmp.replace(p)


def git(repo, *args):
    p = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Software Factory",
            "-c",
            "user.email=factory@localhost",
            "-c",
            "core.hooksPath=" + os.devnull,
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            "-C",
            str(repo),
            *args,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=120,
    )
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout)[-2400:])
    return p.stdout.strip()


def sandbox(cfg, snapshot, commands, image, timeout, tail_bytes=4800):
    name = "factory-" + uuid.uuid4().hex
    # Worker gets only versioned project files. Git metadata and model credentials stay on host.
    argv = [
        cfg["engine"],
        "run",
        "--pull=never",
        "--rm",
        "--name",
        name,
        "--network=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--read-only",
        "--user",
        "65534:65534",
        "--pids-limit",
        "128",
        "--memory",
        cfg["memory"],
        "--cpus",
        str(cfg["cpus"]),
        "--tmpfs",
        "/job:rw,exec,mode=1777,size=256m",
        "--tmpfs",
        "/tmp:rw,exec,mode=1777,size=128m",
        "-e",
        "HOME=/tmp",
        "-e",
        "PYTHONPATH=/job",
        "--mount",
        f"type=bind,source={snapshot.resolve()},target=/source,readonly",
        image,
        "sh",
        "-ec",
        "cp -R /source/. /job/; chmod -R u+w /job/*; ln -s /opt/sdk/node_modules /job/node_modules; exec python /source/_factory_check.py",
    ]
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run(
                argv, stdout=output, stderr=subprocess.STDOUT, timeout=timeout
            )
        except subprocess.TimeoutExpired:
            subprocess.run(
                [cfg["engine"], "rm", "-f", name], capture_output=True, timeout=20
            )
            raise RuntimeError("Worker timed out")
        output.seek(0, 2)
        output.seek(max(0, output.tell() - tail_bytes))
        tail = output.read().decode("utf8", "replace")
    if result.returncode:
        raise RuntimeError(tail or "Worker exited " + str(result.returncode))
    return tail
