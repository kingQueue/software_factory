# Software Factory

Turn a plain-language idea into a local Git project with independent acceptance tests, reviewed commits and a live pixel-art lab. The controller runs on the host. Ollama or another loopback OpenAI-compatible service supplies inference. Generated programs and test commands run inside disposable Linux containers.

## Start on this Windows machine

Open PowerShell in this folder. Start Docker Desktop and the local Ollama service. The worker images were built during setup.

```powershell
.\factory.ps1 run 'Make a Python CLI that counts words in a UTF-8 file and reports the five most frequent words.'
```

The command prints a run ID. Use a second terminal to open the live floor. Open the localhost address printed by the command.

```powershell
.\factory.ps1 lab RUN_ID
```

The completed repository is under `runs/RUN_ID/project`. Each slice has its own branch, QA suite and milestone tag. The controller prints the repository path after release. Running the lab for a finished run rebuilds the floor from its recorded events. The feed includes real test output and review verdicts.

```powershell
.\factory.ps1 replay RUN_ID
.\factory.ps1 resume RUN_ID
.\factory.ps1 resume RUN_ID --answer 'Use Python and a local SQLite database.'
.\factory.ps1 resume RUN_ID --repair 0 --feedback 'Use the documented function signature and handle the empty input case.'
```

Use `--answer` for a blocking planner question. Use `--repair` after inspecting a blocked slice's feedback. It grants that slice a fresh retry allowance. Add `--redo-qa` to regenerate the QA suite after correcting an acceptance-contract issue. Global budgets still apply. Increase a budget deliberately in the supplied configuration before resuming a run that exhausted it. The wall-clock budget includes downtime.

### Git delivery

Supply an existing remote you can push to. Configure Git credentials on the host. The publisher pushes only the verified release SHA to `refs/heads/factory/RUN_ID`. A repeated push of the same commit is idempotent. Publication uses ordinary fast-forward rules. Milestone tags are local.

```powershell
.\factory.ps1 run 'Build a searchable notes MCP server in TypeScript.' --playbook mcp-typescript --remote https://github.com/YOUR-ACCOUNT/YOUR-REPO.git
.\factory.ps1 publish RUN_ID --remote git@github.com:YOUR-ACCOUNT/YOUR-REPO.git
```

### Runtime and model setup

Python 3.10+, Git, a local inference server and Docker or Podman are required. The default configuration is JSON-form YAML and reads with the Python standard library. Install PyYAML in the controller environment to use conventional indented YAML. The Windows launcher detects the Python installation used for acceptance testing. On another platform use `python factory.py` with the same arguments. Global flags such as `--runs DIRECTORY` and `--config FILE` go before the command.

The discovered Windows 11 Pro machine has a Ryzen 7 5800X, about 63.9 GiB of physical RAM and a Radeon RX 9060 XT with about 15.9 GiB reported by the display driver. Both installed model tags and their role aliases are in **factory.yaml**. Ollama reported 30.5B parameters and Q4_K_M for both. Each local weights layer is 18.56 GB, about 17.28 GiB. All experts occupy storage even though each token uses a subset.

Setup created a dedicated Ollama serving alias that reuses the installed coding weights and requests an 8,192-token context. On a different installation either select your existing serving tag in the config or create the alias from the installed coding tag with `PARAMETER num_ctx 8192` in an Ollama Modelfile.

The default shares the coding model across roles, uses 8,192 tokens per context, caps each response at 2,400 tokens and admits one inference request at a time. Two independent slices can still overlap Git, QA and review work. The approximate FP16 key/value cache per active sequence is 2 × 48 layers × 4 KV heads × 128 values × 2 bytes × 8,192 tokens = 768 MiB. Weights plus one cache need roughly 18.0 GiB before computation buffers and allocator overhead. Allow RAM offload on this machine. GPU placement and actual context allocation are backend settings. During verification `ollama ps` reported an 8,192-token context and 1% CPU / 99% GPU placement for the serving alias. [Model configuration](https://huggingface.co/Qwen/Qwen3-Coder-30B-A3B-Instruct/blob/main/config.json)

Change `endpoint` and the model aliases in **factory.yaml** to switch backends. Set the serving context to at least 8,192 per sequence. For Ollama this is the server's `OLLAMA_CONTEXT_LENGTH` setting. An existing service must restart to adopt a changed environment. The factory does not change global server settings. For two-model operation change the planner, architect and reviewer routes to the planning alias. For a small routing model, add its local tag under `models` and select its alias for `orchestrator`. To allow parallel inference, increase both the backend's parallel slots and the factory concurrency limit after checking memory. The default requests native JSON Schema decoding. Set `structured_mode` to `json_object` for backends offering JSON mode only. Both paths validate replies locally. Individual role routes can lower `context` and `output`. Role prompts and typed envelopes are in **contracts.py**.

### Installation on another machine

Build the runtime images once with internet access. The Dockerfiles are the package allowlist. Build-time downloads include the base OS, SDKs and Godot binary. A run always requests an existing local image with pulling disabled. Extend an image for an additional toolchain or locally mirrored package, then select its tag in the configuration.

```powershell
docker build -t software-factory-worker:1 -f worker/Dockerfile worker
docker build -t software-factory-godot:1 -f worker/Godot.Dockerfile worker
```

## Work and verification

| Agent | Input and authority | Deliverable |
|---|---|---|
| Orchestrator | Idea, DAG, budgets and checkpoints | Selects playbook, schedules ready slices and records blocks |
| Product Planner | Idea, playbook and operator clarification | Goals, exclusions, assumptions and measurable criteria |
| Architect | Spec and scaffold | Disjoint file ownership, interfaces and dependencies |
| Implementers | Owned files, dependency excerpts, tests' failure output | Candidate changes in individual Git worktrees |
| QA | Acceptance criteria and interface contracts before implementation | Independent test scripts, fixtures and runner argv |
| Reviewer | Actual patch chunks, criteria and observed test results | Approval or specific repair feedback |
| Asset / Content | Assigned paths and conventions | Original procedural content or project documentation |
| Integrator | Approved commits, suite output and release criteria | Merged repository, milestone tags and verified release SHA |

The controller checks each structured input and output. Schema errors trigger up to two regenerations. Every model request includes shared project memory and a bounded relevant excerpt from the local Markdown library under **docs/**. Limit planning and implementation to compact slices. The prompt gate uses a conservative UTF-8 byte bound plus template headroom and reserves the full response allowance before dispatch. Context overflow blocks the request. SQLite serializes global token reservations and iteration charges before requests begin.

QA runs its tests on the baseline to establish a failing acceptance condition. Implementers cannot submit changes to tests. The worker checks compilation, applicable lint rules and the acceptance command. Real failures and rejected reviews return to the implementer. The default allows one initial patch and three retries. Repeated errors or diffs trigger Architect diagnosis earlier. The Architect can issue one bounded re-scope for an implementation or test-contract defect. A replacement QA suite must independently fail against the baseline before work resumes. Further unresolved failures block the slice for operator input. The integrator serializes merges and runs all accepted suites together before release. Path overlap is rejected at planning time. Unexpected Git conflicts are recorded for operator inspection.

Every durable checkpoint and corresponding event share a SQLite transaction. Checkpoints recover the plan, approved commits, attempts, QA suites, usage and release decision. The dashboard and JSON-lines replay read the same append-only event table. An OS file lock prevents two run controllers from integrating the same run simultaneously. A terminated model request may be repeated and consumes its reserved budget. The shared **memory.md** file can also carry operator decisions and known issues between attempts.

Worker mounts contain only staged project files and the verification harness. Jobs get a read-only source snapshot, private writable temporary filesystems, no network, no Linux capabilities, numerical non-root IDs and configured CPU, memory, process and time limits. The controller owns all Git writes and the optional remote push. Local file reads, scoped writes, shell/test execution, lint, Git and local documentation retrieval are mediated by the controller. The tool transport is internal Python.

## Playbooks

Select `--playbook generic`, `godot`, `mcp-python` or `mcp-typescript`, or let the orchestrator route the idea.

- **Generic** starts an empty repository and derives the project from the spec. The supplied image includes Python, Node and TypeScript. Python projects receive compilation and Ruff fatal-error checks. JavaScript gets syntax checks and TypeScript projects with a tsconfig receive a compiler pass. Acceptance and integration checks are executable tests.
- **Godot** starts with a Godot 4 project, main scene, scripts directory, autoload directory and Linux export preset. Each candidate undergoes headless import, script checks, a 180-frame smoke test and independent GDScript or Python acceptance tests. Engine error logs fail verification even when Godot exits zero. The release captures a real PNG with a software renderer under Xvfb. Set `capture` to false to skip capture. To enable visual review, add a local vision model alias and a `vision` role route with model and temperature. The screenshot is stored as `runs/RUN_ID/game-frame.png`. Exporting a distributable binary additionally requires matching export templates.
- **MCP** scaffolds the official Python or TypeScript SDK. QA supplies per-tool valid and invalid fixtures under its slice directory. The final scripted stdio client initializes a real session, enumerates every page of tools, checks fixture coverage and schemas, calls every tool, and requires invalid inputs to fail. Independent tests check semantics, resources and prompts as applicable. Review includes input validation, path traversal, command injection, secrets and least privilege. Client configuration and usage belong in the generated README. [Official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)

Each module in **playbooks/** exposes `GUIDE`, `scaffold(kind)` and `checks(kind, root, final)`. Register a new playbook in the mapping, routing schema and CLI choices. Give the worker image any dependencies needed for offline verification.

## Check the installation

```powershell
python -m unittest discover -s tests -v
python tests/worker_smoke.py -v
python tests/pipeline_smoke.py -v
```

The first suite checks local contracts, filesystem scope, task graphs, endpoint restrictions and persistent state. The second uses Docker to exercise Godot import, script parsing, runtime and frame capture, both official MCP SDKs over stdio, and propagation of a deliberately failing test. The pipeline integration suite executes parallel worktrees, an intentional implementation failure and repair, re-entry after completion, and a real Git push to a disposable local bare repository. Never interpret a blocked run as a finished release. Inspect its last error and the verification transcript with `replay`.

#   s o f t w a r e _ f a c t o r y  
 