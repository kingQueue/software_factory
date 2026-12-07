# Software Factory

Turn a plain-language idea into a local Git project with independent acceptance tests, reviewed commits and a live pixel-art lab. The controller runs on the host. Ollama (or another OpenAI-compatible server) supplies inference. Generated programs and tests run inside disposable, network-less Linux containers.

## Quick start (Windows, PowerShell)

1. Start Docker Desktop and Ollama, and pull the models named in **factory.yaml** (see [Models](#models-and-cost-routing)).
2. Build the worker images once (needs internet):
   ```powershell
   docker build -t software-factory-worker:2 -f worker/Dockerfile worker
   docker build -t software-factory-godot:1 -f worker/Godot.Dockerfile worker
   ```
3. Check the setup, then run something:
   ```powershell
   .\factory.ps1 doctor
   .\factory.ps1 run 'Make a Python CLI that counts words in a UTF-8 file and reports the five most frequent words.'
   .\factory.ps1 lab RUN_ID        # live floor in the browser, in a second terminal
   ```

The finished repository is under `runs/RUN_ID/project`. Each slice has its own branch, QA suite and milestone tag. On other platforms use `python factory.py` with the same arguments. Global flags such as `--runs DIRECTORY` and `--config FILE` go before the command.

```powershell
.\factory.ps1 replay RUN_ID                     # full event log, including test output
.\factory.ps1 resume RUN_ID                     # continue after an interruption or a blocked slice
.\factory.ps1 resume RUN_ID --answer 'Use Python and SQLite.'
.\factory.ps1 resume RUN_ID --repair 0 --feedback 'Use the documented signature.' [--redo-qa]
.\factory.ps1 publish RUN_ID --remote git@github.com:YOU/REPO.git
```

## The benchmark: a cowboy roguelike in Godot

```powershell
.\factory.ps1 bench cowboy
.\factory.ps1 bench cowboy --id RUN_ID --probe-only   # re-score an existing run
```

`bench` feeds the factory the idea in **benchmarks/cowboy/benchmark.json**: a top-down pixel-art roguelike in which a cowboy walks a procedurally generated western town, collects items, shoots outlaws, and chats with townsfolk who give him quests. When the run ends, an independent probe (**benchmarks/cowboy/probe.gd**, never shown to the agents) loads the released game headless and checks 17 behaviours. They cover the player, NPCs, enemies and items existing; movement through real input actions; shooting; damage and death; bullets hitting enemies; picking items up; NPC chat; quests in `GameState`; different layouts for different seeds; and no script errors over 30 seconds of play. The report is written to `runs/RUN_ID/bench.json` with the score, token counts, model calls and wall time. The benchmark passes at 85% with a clean release.

A hand-written reference game in **benchmarks/cowboy/reference** scores 17/17 and is used only by the tests to keep the probe honest.

## Models and cost routing

**factory.yaml** maps short aliases to model tags and gives every role the cheapest model that can usually do the job:

| Alias | Default tag | Used by |
|---|---|---|
| `small` | `qwen3-coder:30b` | orchestrator, reviewer, integrator, README/asset writing |
| `coder` | `qwen3-coder:30b` | architect, QA, implementers |
| `general` | `qwen3-coder:30b` | product planner |
| `reasoner` | `qwen3:30b-a3b-instruct-2507-q4_K_M` | first escalation rung for architect, QA and implementers |
| `judge` | `qwen4:latest` with thinking on | test triage and re-scoping; last rung for QA and implementers |

The cheap roles share one model so Ollama never has to hold two large models at once. The `judge` is slow (several minutes per call on a single consumer GPU) but it is only called when a slice is stuck, and it is the one that reliably tells a wrong test from wrong code. `triage` and `rescope` have their own entries under `roles`; a judgement role without one borrows the architect's route.

A role moves up its `escalate` ladder only when it is struggling: after `escalate_after` failed attempts, on a repeated identical failure or empty patch, and on each retry of a rejected QA or plan contract. Escalated attempts also unlock tool research (see below). Set the tags to whatever `ollama list` shows on your machine. `doctor` flags any tag the server doesn't have. A model entry can be a plain tag or `{"name": TAG, "think": true}`.

`"api": "ollama"` talks to Ollama's native `/api/chat`. Each request sets `num_ctx` (so no custom Modelfile alias is needed), `num_predict`, the JSON schema as `format` and `think`. Use `"api": "openai"` with an `/v1` endpoint for llama.cpp, LM Studio, vLLM and similar. The endpoint must be loopback unless you set `"allow_remote_endpoint": true` with an `https` URL. Then `api_key_env` names the environment variable holding the key.

Context defaults to 16,384 tokens with a 4,096-token reply. Prompts are measured with a conservative bytes-per-token estimate that tightens automatically from the server's reported usage. When a prompt is too big, the least important fields (playbook text, evidence, dependency source, old feedback) are trimmed, keeping head and tail, instead of failing the run. A reply cut off at the output limit is retried with a larger allowance up to `output_max`. The token budget is charged with actual usage reported by the server.

## Skills and MCP tools

**Skills** live in **skills/NAME/SKILL.md**, with front matter giving `name`, `description` and optional `playbooks` / `roles` lists. They use the same layout as Claude skills, so you can add your own or point `skills_dirs` at more folders. Before each request, the most relevant applicable skills are put into the prompt, up to the role's `skill_bytes`. The bundled skills cover Godot 4 GDScript pitfalls, headless Godot tests, a top-down game architecture, Python, Node and MCP servers. The Godot patterns in them are exercised by the test suite on Godot 4.4.1.

**Tools.** A role whose route lists `tools` gets a bounded research phase (`tool_rounds`, default 3) before it answers. Research starts at `tools_from_level`, by default only after escalation. Available tools:

- `skills`: `read_skill`
- `project`: read-only `list_files`, `read_file` and `search_project` over the slice worktree
- `mcp:NAME` or `mcp:*`: every tool of MCP servers configured under `mcp_servers`

The MCP client is built in (stdio, standard library only). Example:

```json
"mcp_servers": {
  "godot-docs": {"command": ["npx.cmd", "-y", "some-godot-docs-mcp"], "tools": ["search_docs"], "timeout": 60}
}
```

MCP servers run on the host with your permissions, so only configure ones you trust. Generated code still never runs outside the sandbox.

## Work and verification

| Agent | Deliverable |
|---|---|
| Orchestrator | Chooses the playbook, schedules ready slices, records blocks |
| Product Planner | Goals, exclusions, assumptions and measurable criteria |
| Architect | Slices with disjoint file ownership, exact interfaces and dependencies |
| QA | Independent tests written before implementation, proven to fail on the baseline |
| Implementers | One file per request, written against the QA tests and dependency signatures |
| Reviewer | Blocks only on concrete defects, once per slice; afterwards its notes are recorded |
| Integrator | Runs every suite together and releases; its verdict is advisory unless `release_review` is `blocking` |

How a slice is driven:

1. QA's suite must fail on the pre-change tree at the suite itself, not at a lint step. Each failed sandbox step is marked, so this check doesn't depend on log output surviving truncation.
2. Implementers see the actual tests, the current text of the file being written, and the declarations (functions, classes, signals, vars) of dependency files and sibling files.
3. Multi-file slices are generated one file per request, which avoids truncated JSON. On repair, only the files named in the failure are regenerated; if none are named, the whole slice is.
4. Failures go back as feedback, with the assertion and error lines pulled to the top of the test output. A malformed or truncated model reply, or a resubmitted identical patch, counts as a failed attempt with feedback instead of blocking the slice. Repeated identical failures escalate the model.
5. When the same tests fail against `stuck_after` (default 3) different patches, the `triage` judge reviews each of those tests against the criteria and interface. Tests that no correct implementation could pass (self-contradictory, tracing mistakes, assumptions about random values, private members) are removed, never more than half of the original suite, and the slice continues. If nothing is removed, the Architect re-scopes (up to `rescopes`, default 2): it repairs the tests or the implementation, or asks the operator.
6. A slice that is still stuck is marked blocked, but independent slices keep going. The run then stops with a summary, and `resume --repair` gives the slice a new attempt with your guidance.

Model requests to Ollama are streamed, so `request_seconds` bounds silence (a model loading or a stalled server), not the length of a long answer. Timeouts and connection errors are retried.

Every checkpoint and event share a SQLite transaction, so `resume` continues exactly where a run stopped. Worker containers get a read-only snapshot, no network, no capabilities, a non-root user and CPU, memory, process and time limits. The controller owns all Git writes and the optional push.

## Agent notes (Obsidian vault)

Agents keep their working memory as Markdown notes, so prompts carry a short brief rather than everything so far. Set `vault` in `factory.yaml` (default `~/OneDrive/Desktop/me_vault`), or set the `FACTORY_VAULT` environment variable to a path, or to `off` to keep notes in `runs/<id>/notes` instead.

| Where | What |
|---|---|
| `AI/software_factory/<run>/` | Run index, spec, plan and one note per slice. Note names start with the run ID, so Obsidian links stay unique. |
| `AI/software_factory/_runs.md` | One line per run, newest first. |
| `Resources/software_factory/lessons.md` | Durable lessons recorded when tests are pruned or slices are re-scoped. |
| `Archive/software_factory/<run>/` | Where a run's notes move once it is released. |

- **Agent notes:** implementer and QA replies carry an optional `notes` field. It is written into the slice note, beside each attempt's result, triage verdicts, re-scopes and the final hand-off (public signatures and commit).
- **Brief:** slice agents get the conventions plus only their own slice and its dependencies, not the whole project layout.
- **Retries:** a retry gets the last three attempts and results from the slice note, so the model doesn't repeat an approach that already failed.
- **On demand:** from tool level 1, agents can call `list_notes` and `read_note` (plan, spec, slice-N, lessons) instead of receiving those inline.

## Playbooks

- **generic**: empty repository. Python (standard library and pytest), Node and TypeScript are available; nothing can be installed. Python gets compile and Ruff fatal-error checks, JavaScript syntax checks, TypeScript a compiler pass. Games and other interactive programs are steered to a pure, headlessly tested logic module plus a separate `tkinter` window module (`curses` does not exist on Windows; `pygame` is not installed). The worker image includes Tk so the window module can be imported in tests.
- **godot**: Godot 4.4 project scaffold with:
  - a 320×180 pixel-art viewport with nearest filtering
  - input actions `move_*`, `shoot` and `interact`, registered by the `InputSetup` autoload
  - a `GameState` autoload stub (`run_seed`, `rng`, `gold`, `quests`)
  - a main scene running `scripts/main.gd`

  Scaffold files the game depends on (`project.godot`, `scenes/main.tscn`, input setup, export preset) can't be assigned to slices. Every candidate goes through headless import, an in-engine compile of every script (autoloads included), a 180-frame smoke run and the slice's tests. Harmless exit-time leak messages are ignored; any other `ERROR`/`SCRIPT ERROR` fails. The release runs 600 frames and captures a PNG frame under Xvfb (`capture: false` to skip). Add a `vision` role route to have a vision model review that frame.
- **mcp-python / mcp-typescript**: official SDK scaffold. The final check is a scripted stdio client that lists every tool and calls each one with QA's valid and invalid fixtures.

Each module in **playbooks/** exposes `GUIDE`, `scaffold(kind)`, `checks(kind, root, final)` and optionally `RESERVED`.

## Why earlier runs failed on simple prompts

- **Generic prompts.** The prompt-size gate counted bytes as tokens. The first repair attempt of even a small CLI (task, source excerpts and 1.5 KB of test failure) exceeded the 8K context, raised an error and ended the run. Prompts are now measured realistically and trimmed instead.
- **Godot QA suites never got accepted.** Tests were parse-checked on the baseline, so a test that `preload`s a not-yet-written script was rejected as a lint error every time.
- **Godot code using autoloads always failed "lint".** `godot --check-only` cannot resolve autoload names such as `GameState`.
- **Correct Godot code failed its tests.** Godot prints `ERROR: ... resources still in use at exit` for harmless leaks, and the error scanner treated that as a failure.
- **Implementers had too little to go on.** They never saw the tests, got only the first 500–900 characters of the files they depended on, and had to fit every file of a slice into one 2,400-token reply.
- **One failure stopped everything.** A single nit from the reviewer or integrator, or one blocked slice, stopped the whole run.

Later, getting a plain prompt (`Make the classic Snake game.`) through to a release on a single local GPU turned up these blockers:

- **Configured models didn't exist** (`qwen4:4b`, `qwen4-coder`), so every role fell over or was remapped by hand to one huge model.
- **One malformed reply blocked a slice.** A repeated path in an implementer reply (reported as "File outside assignment"), a truncated reply or an unchanged patch ended the slice at once. These are now retried with feedback.
- **Long requests timed out.** Non-streamed requests had to finish within `request_seconds`; a slow GPU plus a model swap blew that and blocked the slice. Requests now stream and transient errors are retried.
- **Games had no viable UI target.** The sandbox had `curses` but no Tk, while Windows has Tk but no `curses`, and nothing told the agents. Plans also split a tiny game into ten single-function files with no entry point.
- **QA suites were self-contradictory**, and the pipeline could only regenerate the whole suite, which produced new contradictions. Persistent failures now go to per-test triage by a thinking model, which in testing correctly separated 5 invalid tests from 1 valid one where the coder model kept all of them.
- **Empty test files were accepted.** A cut-off reply produced a suite with no tests, which "failed" the baseline as required and then could never pass.

## Check the installation

```powershell
python -m unittest discover -s tests -v          # contracts, model gateway, skills, MCP client
python tests/pipeline_smoke.py -v                # generic pipeline: parallel slices, repair, escalation, blocking, push
python tests/godot_pipeline_smoke.py -v          # Godot pipeline and benchmark probe on the reference game
python tests/worker_smoke.py -v                  # Docker worker images: Godot, MCP SDKs
```

The pipeline tests use the real worker images when they exist. Otherwise they run the same checker on the host (Godot must then be on `PATH`). A blocked run is not a release: inspect it with `replay`.
