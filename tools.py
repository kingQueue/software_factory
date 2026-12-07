"""Skills library, project lookup tools and a minimal stdio MCP client.

Agents get tools only when their role route lists them (``"tools": [...]``):
``skills`` (read_skill), ``project`` (list/read/search files of the slice
worktree, read-only) and ``mcp:NAME`` or ``mcp:*`` for servers configured
under ``mcp_servers``. Tool use is a bounded research phase that runs before
the structured answer, so constrained JSON decoding is never mixed with tool
calls. Everything here is standard library only."""

import atexit
import json
import os
import queue
import re
import subprocess
import threading
from pathlib import Path

WORD = re.compile(r"[a-z][a-z0-9_]{3,}")


def words(text):
    return set(WORD.findall(text.lower()))


class Skills:
    """Folders holding SKILL.md with front matter: name, description and optional
    comma lists ``playbooks`` and ``roles`` that restrict where it applies."""

    def __init__(self, dirs):
        self.items = {}
        self.kind = None
        for d in dirs:
            for md in sorted(Path(d).glob("*/SKILL.md")):
                text = md.read_text(encoding="utf8")
                meta, body = {}, text
                if text.startswith("---"):
                    head, _, body = text[3:].partition("\n---")
                    for line in head.strip().splitlines():
                        k, _, v = line.partition(":")
                        meta[k.strip()] = v.strip()
                name = meta.get("name") or md.parent.name
                split = lambda k: [x.strip() for x in meta.get(k, "").split(",") if x.strip()]
                self.items[name] = dict(
                    name=name,
                    description=meta.get("description", ""),
                    playbooks=split("playbooks"),
                    roles=split("roles"),
                    body=body.strip(),
                )

    def applicable(self, role):
        base = {"doc_qa": "qa", "rescope": "architect", "triage": "architect"}.get(role, role)
        for s in self.items.values():
            if s["playbooks"] and self.kind not in s["playbooks"]:
                continue
            if s["roles"] and base not in s["roles"]:
                continue
            yield s

    def select(self, role, text, budget):
        """Bodies of the most relevant skills that fit in ``budget`` bytes."""
        terms = words(text)
        ranked = sorted(
            self.applicable(role),
            key=lambda s: -(
                len(terms & words(s["name"] + " " + s["description"]))
                + (4 if self.kind in s["playbooks"] else 0)
            ),
        )
        out, used, rest = [], 0, []
        for s in ranked:
            block = f"## Skill: {s['name']}\n{s['body']}"
            if used + len(block.encode()) <= budget:
                out.append(block)
                used += len(block.encode())
            else:
                rest.append(f"{s['name']} ({s['description'][:80]})")
        if rest and out:
            out.append("More skills (read_skill tool if available): " + "; ".join(rest[:8]))
        return "\n".join(out)

    def read(self, name):
        s = self.items.get(name)
        return s["body"] if s else "Unknown skill. Available: " + ", ".join(self.items)


class MCPServer:
    """Newline-delimited JSON-RPC 2.0 client for one stdio MCP server."""

    def __init__(self, name, spec):
        self.name, self.spec = name, spec
        self.proc = None
        self.next_id = 0
        self.lock = threading.Lock()

    def start(self):
        if self.proc and self.proc.poll() is None:
            return
        self.proc = subprocess.Popen(
            self.spec["command"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, **self.spec.get("env", {})},
            cwd=self.spec.get("cwd"),
            text=True,
            encoding="utf8",
            bufsize=1,
        )
        self.inbox = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        self._request(
            "initialize",
            dict(
                protocolVersion="2025-06-18",
                capabilities={},
                clientInfo=dict(name="software-factory", version="2"),
            ),
        )
        self._send(dict(jsonrpc="2.0", method="notifications/initialized"))

    def _pump(self):
        for line in self.proc.stdout:
            self.inbox.put(line)
        self.inbox.put(None)

    def _send(self, msg):
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def _request(self, method, params, timeout=None):
        timeout = timeout or self.spec.get("timeout", 60)
        self.next_id += 1
        mine = self.next_id
        self._send(dict(jsonrpc="2.0", id=mine, method=method, params=params))
        while True:
            line = self.inbox.get(timeout=timeout)
            if line is None:
                raise RuntimeError(f"MCP server {self.name} exited")
            try:
                msg = json.loads(line)
            except ValueError:
                continue  # stray log output on stdout
            if "method" in msg and "id" in msg:  # server-initiated request
                reply = {"result": {}} if msg["method"] == "ping" else {
                    "error": dict(code=-32601, message="Not supported by this client")
                }
                self._send(dict(jsonrpc="2.0", id=msg["id"], **reply))
            elif msg.get("id") == mine:
                if "error" in msg:
                    raise RuntimeError(msg["error"].get("message", "MCP error"))
                return msg.get("result", {})

    def tools(self):
        with self.lock:
            self.start()
            found, cursor = [], None
            while True:
                page = self._request("tools/list", {"cursor": cursor} if cursor else {})
                found.extend(page.get("tools", []))
                cursor = page.get("nextCursor")
                if not cursor:
                    break
        allow = self.spec.get("tools")
        return [t for t in found if not allow or t["name"] in allow]

    def call(self, tool, arguments):
        with self.lock:
            self.start()
            result = self._request("tools/call", dict(name=tool, arguments=arguments))
        parts = []
        for c in result.get("content", []):
            parts.append(c.get("text") if c.get("type") == "text" else f"[{c.get('type')} content]")
        text = "\n".join(p for p in parts if p) or json.dumps(result.get("structuredContent", ""))
        return ("ERROR: " if result.get("isError") else "") + text

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


def spec(tool, description, **props):
    return dict(
        type="function",
        function=dict(
            name=tool,
            description=description,
            parameters=dict(
                type="object",
                properties={k: dict(type="string", description=v) for k, v in props.items()},
                required=list(props),
            ),
        ),
    )


class Toolbox:
    def __init__(self, cfg, root):
        dirs = [root / "skills", *(Path(d) for d in cfg.get("skills_dirs", []))]
        self.skills = Skills([d for d in dirs if d.is_dir()])
        self.servers = {n: MCPServer(n, s) for n, s in cfg.get("mcp_servers", {}).items()}
        self.mcp_specs = {}
        self.notebook = None  # set by the Factory: the run's Obsidian notes
        atexit.register(self.close)

    def close(self):
        for s in self.servers.values():
            s.close()

    def specs(self, wanted, workspace):
        out = []
        if "skills" in wanted and self.skills.items:
            names = ", ".join(s["name"] for s in self.skills.applicable("implementer"))
            out.append(spec("read_skill", "Read a how-to skill. Available: " + names, name="skill name"))
        if "project" in wanted and workspace:
            out += [
                spec("list_files", "List project files.", glob="glob such as scripts/*.gd or *"),
                spec("read_file", "Read a project file (read-only).", path="relative path"),
                spec("search_project", "Regex search in project text files.", pattern="regular expression"),
            ]
        if "notes" in wanted and self.notebook:
            out += [
                spec("list_notes", "List this run's notes (spec, plan, slice notes) and durable lessons.", filter="substring or *"),
                spec("read_note", "Read a note: plan, spec, index, slice-N or lessons.", name="note name"),
            ]
        for server in self.servers:
            if "mcp:*" not in wanted and f"mcp:{server}" not in wanted:
                continue
            if server not in self.mcp_specs:
                try:
                    self.mcp_specs[server] = self.servers[server].tools()
                except Exception as e:  # unavailable server: continue without it
                    self.mcp_specs[server] = []
                    print(f"MCP server {server} unavailable: {e}", flush=True)
            for t in self.mcp_specs[server]:
                out.append(
                    dict(
                        type="function",
                        function=dict(
                            name=f"mcp__{server}__{t['name']}"[:64],
                            description=(t.get("description") or "")[:300],
                            parameters=t.get("inputSchema") or dict(type="object", properties={}),
                        ),
                    )
                )
        return out

    def call(self, name, args, workspace):
        try:
            if name == "read_skill":
                return self.skills.read(str(args.get("name", "")))
            if name in ("list_notes", "read_note"):
                if not self.notebook:
                    return "ERROR: no notebook"
                if name == "read_note":
                    return self.notebook.lookup(args.get("name", ""))
                want = str(args.get("filter") or "*").strip("*").lower()
                return "\n".join(l for l in self.notebook.listing().splitlines() if want in l.lower())
            if name.startswith("mcp__"):
                _, server, tool = name.split("__", 2)
                return self.servers[server].call(tool, args)
            root = Path(workspace).resolve()
            files = [
                p for p in sorted(root.rglob("*"))
                if p.is_file() and ".git" not in p.parts and ".godot" not in p.parts
            ]
            if name == "list_files":
                pattern = str(args.get("glob") or "*")
                rel = [p.relative_to(root).as_posix() for p in files]
                return "\n".join(r for r in rel if Path(r).match(pattern) or pattern == "*")[:3000]
            if name == "read_file":
                p = (root / str(args.get("path", ""))).resolve()
                if not p.is_relative_to(root) or not p.is_file():
                    return "ERROR: no such project file"
                return p.read_text(encoding="utf8", errors="replace")[:6000]
            if name == "search_project":
                rx = re.compile(str(args.get("pattern", "")))
                hits = []
                for p in files:
                    if p.stat().st_size > 200_000:
                        continue
                    for n, line in enumerate(p.read_text(encoding="utf8", errors="replace").splitlines(), 1):
                        if rx.search(line):
                            hits.append(f"{p.relative_to(root).as_posix()}:{n}: {line.strip()[:160]}")
                    if len(hits) > 40:
                        break
                return "\n".join(hits[:40]) or "No matches"
            return "ERROR: unknown tool"
        except Exception as e:
            return f"ERROR: {e}"[:500]

    def gather(self, model, route, agent, task, role_prompt, fields, workspace):
        """Bounded research phase: the model may call tools, then writes notes."""
        tools = self.specs(route["tools"], workspace)
        if not tools:
            return ""
        from runtime import encoded, shorten

        ollama = model.cfg.get("api", "openai") == "ollama"
        spec = model.cfg["models"].get(route.get("alias"), "")
        thinking = isinstance(spec, dict) and spec.get("think")
        # Thinking tokens count against the reply limit, so give thinking models room.
        out = route["output"] if thinking else min(700, route["output"])
        messages = [
            dict(
                role="system",
                content=role_prompt
                + "\nResearch step: call tools only for facts you need (skills, existing files, docs)."
                " When done, reply with terse notes: exact signatures, rules, excerpts. No final answer yet.",
            ),
            dict(role="user", content=shorten(encoded(fields), 3000)),
        ]
        notes = []
        for _ in range(route.get("tool_rounds", 3)):
            if model.tokens(encoded(messages)) + out + 200 > route["context"]:
                break
            reply = model.chat(route, agent, task, "tools", messages, out, tools=tools)
            if not reply["tool_calls"]:
                return "\n".join([*notes, reply["content"][:1200]])
            msg = dict(reply["message"])
            msg.pop("thinking", None)
            messages.append(msg)
            for c in reply["tool_calls"][:4]:
                result = self.call(c["name"], c["arguments"], workspace)
                model.log.emit("tool_call", agent, task, {"tool": c["name"], "bytes": len(result)})
                notes.append(f"[{c['name']} {json.dumps(c['arguments'])[:80]}]\n{result[:900]}")
                if ollama:
                    messages.append(dict(role="tool", content=result[:1500], tool_name=c["name"]))
                else:
                    messages.append(dict(role="tool", tool_call_id=c["id"], content=result[:1500]))
        return "\n".join(notes)
