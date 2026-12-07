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
import urllib.error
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

    def loopback(host):
        try:
            return host == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    if u.scheme not in ("https", "http") or u.username or u.password:
        raise ValueError("Inference endpoint must be http(s) without credentials")
    if not loopback(u.hostname) and not (
        cfg.get("allow_remote_endpoint") and u.scheme == "https"
    ):
        raise ValueError(
            "Inference endpoint must use a loopback address "
            "(set allow_remote_endpoint for an https API)"
        )
    if cfg.get("api", "openai") not in ("openai", "ollama"):
        raise ValueError("api must be openai or ollama")
    for name, route in cfg["roles"].items():
        for alias in [route["model"], *route.get("escalate", [])]:
            if alias not in cfg["models"]:
                raise ValueError(f"Role {name} uses unknown model alias {alias}")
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


THINK = re.compile(r"<think>.*?</think>", re.S)
TRIM = "\n...[trimmed]...\n"
# Fields that may be shortened to fit the context window, most expendable first.
EXPENDABLE = ("playbook", "notes", "evidence", "interfaces", "source", "tests", "feedback", "spec", "diff", "failure", "slices")


def shape(schema):
    """Compact type sketch of a schema; constrained decoding enforces the exact form."""
    if "enum" in schema:
        return "|".join(map(str, schema["enum"]))
    t = schema["type"]
    t = t if isinstance(t, str) else next(k for k in t if k != "null") + "?"
    if t == "object":
        return "{" + ",".join(f'"{k}":{shape(v)}' for k, v in schema["properties"].items()) + "}"
    if t == "array":
        return "[" + shape(schema["items"]) + ",...]"
    return t


def parse_reply(text):
    text = THINK.sub("", text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    start = text.find("{")
    return json.loads(text[start:] if start > 0 else text)


def shorten(text, size):
    if len(text) <= size:
        return text
    head = int(size * 0.6)
    return text[:head] + TRIM + text[len(text) - (size - head - len(TRIM)) :]


class Model:
    """Typed, budgeted gateway to the inference server.

    Roles start on their configured (cheapest adequate) model and move up the
    route's escalation ladder only when the pipeline asks for it (bump > 0)."""

    def __init__(self, cfg, log):
        self.cfg, self.log = cfg, log
        self.slots = threading.BoundedSemaphore(cfg["concurrency"])
        self.http = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect()
        )
        self.toolbox = None
        self.no_think = set()

    def remaining(self):
        t = self.log.get("start") + self.cfg["wall_seconds"] - time.time()
        if t < 1:
            raise RuntimeError("Run wall-clock budget reached")
        return t

    def route(self, role, bump=0):
        roles = self.cfg["roles"]
        # Judgement roles may have their own route; otherwise they borrow their parent's.
        route = dict(roles[role] if role in roles else roles[{"rescope": "architect", "triage": "architect", "doc_qa": "qa"}.get(role, role)])
        ladder = [route["model"], *route.get("escalate", [])]
        route["alias"] = ladder[min(bump, len(ladder) - 1)]
        route["tier"] = min(bump, len(ladder) - 1)
        route["context"] = min(self.cfg["context"], route.get("context", self.cfg["context"]))
        route["output"] = min(self.cfg["output"], route.get("output", self.cfg["output"]))
        return route

    def tokens(self, text):
        # Conservative bytes-per-token estimate; calibrate() only ever lowers it.
        return int(len(text.encode()) / self.log.get("bytes_per_token", 3.0)) + 8

    def calibrate(self, sent_bytes, prompt_tokens):
        if prompt_tokens and prompt_tokens > 64:
            ratio = max(2.0, 0.95 * sent_bytes / prompt_tokens)
            with self.log.lock:
                if ratio < self.log.get("bytes_per_token", 3.0):
                    self.log.emit("calibrated", "orchestrator", "model", {"bytes_per_token": ratio}, {"bytes_per_token": ratio})

    def fit(self, system, fields, budget):
        """Shorten expendable fields (head and tail kept) until the prompt fits."""
        fields = dict(fields)
        while self.tokens(system) + self.tokens(encoded(fields)) > budget:
            over = (self.tokens(system) + self.tokens(encoded(fields)) - budget) * 4
            names = [k for k in EXPENDABLE if k in fields and len(fields[k]) > 240]
            if not names:
                raise ValueError("Prompt cannot fit the context window; split this slice or raise context")
            k = max(names, key=lambda n: len(fields[n]))
            fields[k] = shorten(fields[k], max(200, min(len(fields[k]) - over, int(len(fields[k]) * 0.7))))
        return fields

    def ask(self, role, agent, task, fields, image=None, bump=0, workspace=None, extra="", brief=None):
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
        route = self.route(role, bump)
        # A role-scoped brief from the notebook replaces the whole project memory.
        memory = brief if brief is not None else (self.log.folder / "memory.md").read_text(encoding="utf8")
        system = PROMPTS[role] + "\nReply with ONE JSON object shaped " + shape(schema) + "\nProject memory:\n" + memory
        budget = route["context"] - route["output"] - 96 - (700 if image else 0)
        if self.toolbox and route.get("skill_bytes", 0):
            text = encoded(fields)
            skill = self.toolbox.skills.select(role, text, route["skill_bytes"])
            if skill and self.tokens(system + skill) + self.tokens(text) < budget:
                system += "\n" + skill
        if extra:
            system += "\n" + extra
        if (
            self.toolbox
            and route.get("tools")
            and bump >= route.get("tools_from_level", 0)
            and role not in ("orchestrator", "doc_qa")
        ):
            notes = self.toolbox.gather(self, route, agent, task, PROMPTS[role], fields, workspace)
            if notes:
                system += "\nResearch notes from tools:\n" + notes[: route.get("notes_bytes", 2400)]
        fields = self.fit(system, fields, budget)
        messages = [
            dict(role="system", content=system),
            dict(role="user", content=encoded(fields)),
        ]
        output = route["output"]
        for attempt in range(3):
            reply = self.chat(route, agent, task, role, messages, output, schema=schema, image=image)
            try:
                if reply["done"] == "length":
                    grown = min(route.get("output_max", output), 2 * output)
                    if grown > output and self.tokens(encoded(messages)) + grown + 96 <= route["context"]:
                        output = grown
                    raise ValueError(
                        "the reply was cut off at the output limit. Be more concise: shorter code, fewer comments"
                    )
                value = parse_reply(reply["content"])
                validate(value, schema)
                return value
            except (KeyError, TypeError, ValueError, IndexError) as exc:
                self.log.emit("schema_error", agent, task, {"message": str(exc)[:300]})
                messages = messages[:2] + [
                    dict(role="user", content="Regenerate the complete response. Validation failed: " + str(exc)[:300])
                ]
        raise ValueError("Structured output failed three validation attempts")

    def request(self, url, body, headers, ollama):
        """POST once. Ollama replies are streamed, so the timeout bounds silence
        (model loading, a stalled server) rather than the length of a long answer."""
        deadline = time.time() + self.remaining()
        with self.http.open(
            urllib.request.Request(url, data=body, headers=headers),
            timeout=min(self.cfg["request_seconds"], self.remaining()),
        ) as r:
            if not ollama:
                return json.loads(r.read(4_000_000))
            parts, calls, last, size = [], [], {}, 0
            for line in r:
                if not line.strip():
                    continue
                last = json.loads(line)
                if last.get("error"):
                    raise RuntimeError("Inference server error: " + str(last["error"])[:400])
                msg = last.get("message") or {}
                parts.append(msg.get("content") or "")
                calls.extend(msg.get("tool_calls") or [])
                size += len(line)
                if size > 4_000_000 or time.time() > deadline:
                    raise RuntimeError("Inference reply exceeded the size or wall-clock budget")
                if last.get("done"):
                    break
            return dict(last, message=dict(role="assistant", content="".join(parts), tool_calls=calls))

    def chat(self, route, agent, task, role, messages, output, schema=None, image=None, tools=None):
        """One budgeted request. Returns content, tool calls, stop reason and usage."""
        self.log.emit("queued", agent, task, {"role": role, "model": route["alias"]})
        with self.slots:
            bound = self.tokens(encoded(messages)) + output + (700 if image else 0)
            if bound > route["context"]:
                raise ValueError(f"{role} prompt exceeds context ({bound} > {route['context']})")
            with self.log.lock:
                used = self.log.get("charged", 0) + bound
                calls = self.log.get("calls", 0) + 1
                if used > self.cfg["token_budget"] or calls > self.cfg["iterations"]:
                    raise RuntimeError("Global inference budget reached")
                self.log.emit(
                    "model_started", agent, task,
                    {"role": role, "model": route["alias"], "tier": route["tier"]},
                    {"charged": used, "calls": calls},
                )
            spec = self.cfg["models"][route["alias"]]
            spec = spec if isinstance(spec, dict) else dict(name=spec)
            name = spec["name"]
            ollama = self.cfg.get("api", "openai") == "ollama"
            base = self.cfg["endpoint"].rstrip("/")
            if ollama:
                msgs = [dict(m) for m in messages]
                if image:
                    msgs.append(dict(role="user", content="Inspect this frame.", images=[image]))
                data = dict(
                    model=name, messages=msgs, stream=True,
                    options=dict(num_ctx=route["context"], num_predict=output, temperature=route["temperature"]),
                )
                if name not in self.no_think:
                    data["think"] = bool(spec.get("think", route.get("think", False)))
                if schema:
                    data["format"] = schema
                if tools:
                    data["tools"] = tools
                url = base + "/api/chat"
            else:
                msgs = list(messages)
                if image:
                    msgs.append(dict(role="user", content=[dict(type="image_url", image_url=dict(url="data:image/png;base64," + image))]))
                data = dict(model=name, messages=msgs, temperature=route["temperature"], max_tokens=output, stream=False)
                if schema:
                    data["response_format"] = (
                        {"type": "json_schema", "json_schema": {"name": role + "_response", "schema": schema}}
                        if self.cfg.get("structured_mode", "json_schema") == "json_schema"
                        else {"type": "json_object"}
                    )
                if tools:
                    data["tools"] = tools
                url = base + "/chat/completions"
            headers = {"Content-Type": "application/json"}
            if self.cfg.get("api_key_env") and os.environ.get(self.cfg["api_key_env"]):
                headers["Authorization"] = "Bearer " + os.environ[self.cfg["api_key_env"]]
            body = encoded(data).encode()
            for attempt in range(3):
                try:
                    raw = self.request(url, body, headers, ollama)
                    break
                except urllib.error.HTTPError as e:
                    detail = e.read(2000).decode("utf8", "replace")
                    if ollama and "think" in detail and name not in self.no_think:
                        self.no_think.add(name)
                        return self.chat(route, agent, task, role, messages, output, schema, image, tools)
                    if e.code < 500 or attempt == 2:
                        raise RuntimeError(f"Inference server error {e.code}: {detail[:400]}") from None
                except (TimeoutError, ConnectionError, urllib.error.URLError) as e:
                    # A stalled or restarting server (for example while swapping models)
                    # is transient: retry before giving up on this request.
                    self.log.emit("inference_retry", agent, task, {"message": str(e)[:200], "attempt": attempt + 1})
                    if attempt == 2:
                        raise RuntimeError(f"Inference request failed: {e}") from None
                    time.sleep(5)
            if ollama:
                msg = raw.get("message", {})
                usage = dict(prompt_tokens=raw.get("prompt_eval_count", 0), completion_tokens=raw.get("eval_count", 0))
                done = raw.get("done_reason", "stop")
                calls_ = [
                    dict(id=str(i), name=c["function"]["name"], arguments=c["function"].get("arguments") or {})
                    for i, c in enumerate(msg.get("tool_calls") or [])
                ]
            else:
                choice = raw["choices"][0]
                msg = choice["message"]
                usage = raw.get("usage", {})
                done = choice.get("finish_reason") or "stop"
                calls_ = []
                for c in msg.get("tool_calls") or []:
                    args = c["function"].get("arguments") or "{}"
                    calls_.append(dict(id=c.get("id", ""), name=c["function"]["name"], arguments=json.loads(args) if isinstance(args, str) else args))
            actual = (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)
            with self.log.lock:
                self.log.emit(
                    "model_finished", agent, task, {"usage": usage, "model": route["alias"], "done": done},
                    {
                        "charged": self.log.get("charged", 0) - bound + (actual or bound),
                        "tokens_in": self.log.get("tokens_in", 0) + (usage.get("prompt_tokens") or 0),
                        "tokens_out": self.log.get("tokens_out", 0) + (usage.get("completion_tokens") or 0),
                    },
                )
            self.calibrate(len(encoded(messages).encode()), usage.get("prompt_tokens"))
            return dict(content=msg.get("content") or "", tool_calls=calls_, done=done, usage=usage, message=msg)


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
        if name.casefold() in seen:
            raise ValueError(f"Duplicate file path in one reply: {name}")
        if not allowed(name):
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
