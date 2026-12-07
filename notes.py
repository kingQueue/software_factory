"""Agent notebook: Obsidian-compatible Markdown notes that replace bulk prompt context.

Each run gets one folder of notes. Agents write their own entries (the optional
``notes`` field of their replies) and the controller files spec, plan, attempt
results and hand-offs beside them. Prompts then carry a short, role-scoped brief
plus the few lines that matter, and agents read anything else on demand with the
``list_notes`` / ``read_note`` tools instead of receiving it inline.

Layout inside the vault (folders follow the vault's AGENTS.md):

    AI/software_factory/<run>/        active run: index, spec, plan, one note per slice
    AI/software_factory/_runs.md      one line per run, newest first
    Resources/software_factory/      durable cross-run knowledge (lessons.md)
    Archive/software_factory/<run>/   finished runs, moved out of the active path

Without a configured vault the same notes live in ``runs/<run>/notes``."""

import os
import re
import shutil
import threading
import time
from pathlib import Path

SAFE = re.compile(r"[^A-Za-z0-9 _.-]+")


def stamp():
    return time.strftime("%Y-%m-%d %H:%M")


class Notebook:
    def __init__(self, cfg, run_folder):
        self.run = Path(run_folder).name
        self.lock = threading.RLock()
        vault = os.environ.get("FACTORY_VAULT") or cfg.get("vault")
        if str(vault).lower() in ("off", "none", "false", ""):
            vault = None
        self.vault = Path(vault).expanduser() if vault else None
        if self.vault and not self.vault.is_dir():
            print(f"Vault {self.vault} not found; keeping notes in the run folder", flush=True)
            self.vault = None
        if self.vault:
            sub = cfg.get("vault_folder", "AI/software_factory")
            self.home = self.vault / sub
            self.folder = self.home / self.run
            self.context = self.vault / cfg.get("vault_context", "Resources/software_factory")
            self.archive = self.vault / cfg.get("vault_archive", "Archive/software_factory")
            if not self.folder.exists() and (self.archive / self.run).is_dir():
                self.folder = self.archive / self.run  # resuming an archived run
        else:
            self.home = Path(run_folder) / "notes"
            self.folder = self.home
            self.context = self.home / "context"
            self.archive = None

    # -- files ---------------------------------------------------------------
    def name(self, key):
        """Vault-unique note names, so wikilinks never collide across runs."""
        return f"{self.run} {SAFE.sub('-', key)}"

    def path(self, key):
        return self.folder / (self.name(key) + ".md")

    def link(self, key):
        return f"[[{self.name(key)}]]"

    def write(self, key, title, body, **meta):
        """Replace a note: front matter, title, body."""
        head = {"run": self.run, "updated": stamp(), **meta}
        text = "---\n" + "".join(f"{k}: {v}\n" for k, v in head.items()) + "---\n"
        text += f"# {title}\n\n{body.strip()}\n"
        with self.lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            self.path(key).write_text(text, encoding="utf8")

    def append(self, key, heading, body):
        with self.lock:
            p = self.path(key)
            if not p.exists():
                self.write(key, key, "")
            with p.open("a", encoding="utf8") as f:
                f.write(f"\n## {heading}\n{body.strip()}\n")

    def read(self, key, limit=None):
        p = self.path(key)
        if not p.exists():
            return ""
        text = p.read_text(encoding="utf8")
        return text if limit is None else text[-limit:]

    def section(self, key, heading):
        """Body of the latest ``## heading`` section of a note."""
        text = self.read(key)
        parts = re.split(r"^## ", text, flags=re.M)
        for part in reversed(parts[1:]):
            head, _, body = part.partition("\n")
            if head.strip().startswith(heading):
                return body.strip()
        return ""

    def entries(self, key, prefix, count):
        """The last ``count`` sections whose heading starts with ``prefix``."""
        parts = re.split(r"^## ", self.read(key), flags=re.M)[1:]
        found = [p for p in parts if p.startswith(prefix)]
        return ["## " + p.strip() for p in found[-count:]]

    # -- run notes -------------------------------------------------------------
    def start(self, idea, kind):
        if self.path("index").exists():
            return
        self.write(
            "index",
            f"Factory run {self.run}",
            f"**Idea:** {idea.strip()[:500]}\n\n**Playbook:** {kind}\n\n"
            f"Status: planning\n\nNotes: {self.link('spec')} · {self.link('plan')}\n",
            type="factory-run", status="planning",
        )
        self.register(idea, "planning")

    def register(self, idea, status):
        """Keep one line per run in the home folder's _runs.md, newest first."""
        if not self.vault:
            return
        with self.lock:
            index = self.home / "_runs.md"
            lines = index.read_text(encoding="utf8").splitlines() if index.exists() else [
                "# Software factory runs", "", "Newest first. Finished runs move to Archive/.", ""
            ]
            body = [l for l in lines[4:] if f"[[{self.name('index')}" not in l]
            entry = f"- {stamp()} {self.link('index')} {status}: {idea.strip()[:90]}"
            index.write_text("\n".join(lines[:4] + [entry] + body) + "\n", encoding="utf8")

    def status(self, status):
        with self.lock:
            p = self.path("index")
            if not p.exists():
                return
            text = p.read_text(encoding="utf8")
            text = re.sub(r"^status: .*$", f"status: {status}", text, count=1, flags=re.M)
            text = re.sub(r"^Status: .*$", f"Status: {status}", text, count=1, flags=re.M)
            p.write_text(text, encoding="utf8")
            idea = re.search(r"\*\*Idea:\*\* (.*)", text)
        self.register(idea.group(1) if idea else "", status)

    def plan(self, spec, plan):
        bullets = lambda xs: "\n".join(f"- {x}" for x in xs) or "- none"
        self.write(
            "spec", "Spec",
            "## Goals\n" + bullets(spec.get("goals", []))
            + "\n\n## Features\n" + bullets(spec.get("features", []))
            + "\n\n## Acceptance criteria\n" + bullets(spec.get("criteria", []))
            + "\n\n## Assumptions\n" + bullets(spec.get("assumptions", [])),
            type="spec",
        )
        rows = []
        for i, t in enumerate(plan["tasks"]):
            deps = ", ".join(self.link(f"slice-{d}") for d in t["depends"]) or "none"
            rows.append(f"- {self.link(f'slice-{i}')} {t['title']}: `{'`, `'.join(t['files'])}` (needs {deps})")
            if not self.path(f"slice-{i}").exists():
                self.write(
                    f"slice-{i}", f"Slice {i}: {t['title']}",
                    f"Files: `{'`, `'.join(t['files'])}`\nDepends on: {deps}\n\n"
                    "## Criteria\n" + bullets(t["criteria"]) + "\n\n## Interface\n" + t["interface"],
                    type="slice", slice=i, status="pending",
                )
        self.write(
            "plan", "Plan",
            "## Conventions\n" + plan["conventions"] + "\n\n## Slices\n" + "\n".join(rows),
            type="plan",
        )
        self.status("building")

    def brief(self, plan, i=None):
        """Role-scoped project memory: conventions plus only the slices that matter.

        The architect sees every slice; a slice's agents see their own slice and
        its direct dependencies, with links to the rest of the notes."""
        tasks = plan["tasks"]
        keep = range(len(tasks)) if i is None else [i, *tasks[i]["depends"]]
        lines = [
            f"- slice {n}{' (this one)' if n == i else ''}: {tasks[n]['title']} -> {', '.join(tasks[n]['files'])}"
            for n in keep
        ]
        rest = len(tasks) - len(lines)
        text = "Conventions: " + plan["conventions"][:700] + "\nSlices:\n" + "\n".join(lines)
        if rest > 0:
            text += f"\n({rest} other slices own other files; read_note plan for the full layout)"
        return text

    def attempt(self, i, n, level, written, notes):
        body = f"Model rung {level}. Wrote: {', '.join(written) or 'nothing'}."
        if notes:
            body += "\nAgent notes: " + notes.strip()[:600]
        self.append(f"slice-{i}", f"Attempt {n} ({stamp()})", body)

    def result(self, i, n, outcome, failing=(), detail=""):
        body = outcome
        if failing:
            body += "\nFailing: " + ", ".join(failing)[:400]
        if detail:
            body += "\n" + detail.strip()[:300]
        self.append(f"slice-{i}", f"Result {n}", body)

    def history(self, i, count=3, limit=900):
        """Recent attempts and results of a slice, newest last, for the next attempt."""
        parts = re.split(r"^## ", self.read(f"slice-{i}"), flags=re.M)[1:]
        found = [p.strip() for p in parts if p.startswith(("Attempt", "Result", "Triage", "Rescope"))]
        text = "\n".join("- " + p.replace("\n", " | ") for p in found[-2 * count:])
        return text[-limit:]

    def handoff(self, i, sha, files, surface, notes):
        body = f"Commit `{sha[:10]}`. Public surface:\n```\n{surface.strip()[:1500]}\n```"
        if notes:
            body += "\nImplementer notes: " + notes.strip()[:500]
        self.append(f"slice-{i}", "Handoff", body)
        with self.lock:
            p = self.path(f"slice-{i}")
            p.write_text(re.sub(r"^status: .*$", "status: done", p.read_text(encoding="utf8"), count=1, flags=re.M), encoding="utf8")

    def lesson(self, text):
        """Durable cross-run knowledge; read on demand, never sent inline."""
        with self.lock:
            self.context.mkdir(parents=True, exist_ok=True)
            p = self.context / "lessons.md"
            if not p.exists():
                p.write_text(
                    "---\ntype: lessons\n---\n# Software factory lessons\n\n"
                    "Written by factory agents when tests are pruned or slices re-scoped. "
                    "Agents read this with read_note lessons.\n",
                    encoding="utf8",
                )
            with p.open("a", encoding="utf8") as f:
                f.write(f"- {stamp()} {self.link('index')}: {' '.join(text.split())[:400]}\n")

    def finish(self, status):
        """Mark the run and move it out of the active folder when it shipped."""
        self.status(status)
        if not self.archive or status != "released":
            return
        with self.lock:
            target = self.archive / self.run
            if self.folder != target and self.folder.exists():
                self.archive.mkdir(parents=True, exist_ok=True)
                shutil.move(str(self.folder), str(target))
                self.folder = target

    # -- agent tools -----------------------------------------------------------
    def listing(self):
        own = sorted(p.stem for p in self.folder.glob("*.md")) if self.folder.is_dir() else []
        extra = sorted(p.stem for p in self.context.glob("*.md")) if self.context.is_dir() else []
        return "\n".join(own + extra) or "No notes yet"

    def lookup(self, name):
        """Read a note by full name, or by short key such as plan, slice-1, lessons."""
        name = str(name).strip().removesuffix(".md").strip("[]")
        for folder in (self.folder, self.context):
            for candidate in (name, self.name(name)):
                p = folder / (candidate + ".md")
                if p.is_file() and p.resolve().is_relative_to(folder.resolve()):
                    return p.read_text(encoding="utf8")[-6000:]
        return "No such note. Available:\n" + self.listing()
