"""Small closed JSON Schema vocabulary shared by prompts and receipt validation."""

import re


def obj(**props):
    return dict(
        type="object",
        properties=props,
        required=list(props),
        additionalProperties=False,
    )


def arr(items, minimum=0, maximum=32):
    return dict(type="array", items=items, minItems=minimum, maxItems=maximum)


S = dict(type="string", minLength=1)
STRINGS = arr(S)
FILE = obj(path=S, content=dict(type="string"))
FILES = obj(files=arr(FILE, 1, 16))
TASK = obj(
    title=S,
    role=dict(enum=["implementer", "asset"]),
    files=arr(S, 1, 12),
    depends=arr(dict(type="integer", minimum=0)),
    criteria=arr(S, 1),
    interface=S,
)
SCHEMAS = {
    "orchestrator": obj(
        playbook=dict(enum=["generic", "godot", "mcp-python", "mcp-typescript"]),
        reason=S,
    ),
    "planner": obj(
        goals=arr(S, 1),
        non_goals=STRINGS,
        features=arr(S, 1),
        criteria=arr(S, 1),
        assumptions=STRINGS,
    ),
    "architect": obj(conventions=S, tasks=arr(TASK, 1, 16)),
    "qa": obj(files=arr(FILE, 1), command=arr(S, 1, 16)),
    "implementer": FILES,
    "asset": FILES,
    "reviewer": obj(approved=dict(type="boolean"), feedback=S),
    "integrator": obj(approved=dict(type="boolean"), feedback=S),
}
# Optional field: the agent's own notes, filed in its slice note for later attempts.
NOTE = dict(type="string", description="1-3 short lines for your next attempt: what you changed and why, open doubts")
SCHEMAS["implementer"] = dict(FILES, properties={**FILES["properties"], "notes": NOTE})
SCHEMAS["qa"]["properties"]["notes"] = dict(NOTE, description="1-3 short lines: what the tests assume")
SCHEMAS["rescope"] = obj(
    action=dict(enum=["repair_test", "repair_implementation", "operator"]), rationale=S
)
SCHEMAS["triage"] = obj(
    tests=arr(obj(name=S, verdict=dict(enum=["keep", "drop"]), reason=S), 1, 32)
)
SCHEMAS["doc_qa"] =obj(checks=arr(obj(criterion=S, pattern=S), 1, 8))
SCHEMAS["vision"] = SCHEMAS["reviewer"]
SCHEMAS["planner"]["properties"]["question"] = dict(type=["string", "null"])
PROMPTS = {
    "triage": "Act as the Architect. These acceptance tests kept failing against several different implementations. Judge each listed test against the task's criteria and interface. Verdict drop ONLY if the test cannot be satisfied by any correct implementation: it contradicts the criteria, the interface or another test, makes an arithmetic or tracing mistake in its own expected values, uses private or undocumented members, or relies on values the interface leaves unspecified (such as random positions). Otherwise keep it: a test the code merely fails is a code bug. Give a one-sentence reason per test, quoting the conflicting expectation.",
    "rescope": "Act as the Architect. Diagnose repeated verification failure using acceptance criteria and observed errors. Choose repair_test ONLY when the test imposes an incorrect or unrequested condition, contradicts itself or another test, or relies on values the interface leaves unspecified (such as random positions); name the exact tests and the correction. Preserve all required behavior. Explain a precise correction. Escalate genuinely ambiguous scope to the operator.",
    "doc_qa": "You are QA. Turn each README acceptance criterion into a flexible Python regex that checks the actual document. Use short content-based expressions. Allow normal variations in whitespace, phrasing and punctuation. Do not require exact headings or specific Markdown styles unless requested.",
    "vision": "Inspect this actual game frame. Reject a blank or broken-looking frame. Describe visible evidence.",
    "orchestrator": "Choose generic for ordinary apps, libraries, scripts and CLIs in any language. Only choose mcp-python or mcp-typescript when the user requests a Model Context Protocol server. Use godot for Godot games. Respect explicit language choice.",
    "planner": "Write a compact product spec. Choose reasonable defaults and state assumptions. Criteria must be observable and independently testable by automated headless tests (no display, keyboard, sound or network): state UI behavior as effects on program state, not on pixels or timing. Include one criterion naming the command that launches the program. Use the language and libraries the playbook says are installed. Only when ambiguity prevents a meaningful spec, return one blocking question in optional field question.",
    "architect": "Define small independently testable vertical slices in dependency order. Use as FEW slices as possible: ONE task owning the code and README for tiny projects; a small app such as a game, CLI or utility needs 2-3 slices (core logic first, then the runnable entry point/UI with README). Never split one feature into a file per function. The program must have a runnable entry point owned by a slice and documented in README. Use zero-based dependency indices. Assign disjoint exact file paths, include README.md. Define public interfaces and criteria per slice. State conventions that tests depend on (coordinate order such as (x, y), units, initial values, what happens on each call) and give stateful classes a way for tests to set up a specific state (constructor arguments or documented public attributes). Never own tests/ or scaffold-provided files. A slice owns 1-4 files of under ~150 lines each; split bigger features into more slices. Interfaces must name exact paths, classes, functions/methods with full signatures, return values and groups, so tests and dependents can be written from the interface alone. Use procedural assets. For Godot prioritize playable loop, content, polish.",
    "qa": "Author executable acceptance tests BEFORE implementation. Test ONLY the assigned slice's criteria and files. Future slices are absent. Project memory describes the overall project and must never expand this assignment. Import the subject from its documented module explicitly. Return only test scripts named test_* and JSON fixtures. Never generate example implementations, mocks of the subject, or the requested deliverable. For a README task, test the actual README.md at the project root against the documented interface. Place tests under tests/. Return argv for their runner. Verify behavior with assertions inside test_* functions; never call test functions at module level or print instead of asserting. Test edge cases. Compare approximate floating-point results with a tolerance. Avoid assertions on unspecified behavior: never assume random outcomes, coordinate order or values the interface leaves open; build the state a test needs through the interface or assert invariants instead. Trace every multi-step scenario by hand and check each expected value follows from the criteria and the documented conventions. For MCP also write tests/cases.json per playbook.",
    "implementer": "Implement the assigned slice. Return the complete text of each requested file. The QA tests in field tests are the acceptance contract: use exactly the module paths, names, signatures and behavior they exercise. Field source holds current files and the public declarations of dependencies; reuse them, do not redefine them. When feedback is present, fix the cause of that exact failure first; it may list your earlier attempts and notes, so do not repeat an approach that already failed. Use optional field notes for 1-3 lines your next attempt should know. Keep code small, runnable offline, no placeholder or TODO logic.",
    "asset": "Create original procedural assets, data or documentation for the assigned paths. Documentation must match the real files and interfaces in source and the tests. Do not claim third-party licensing.",
    "reviewer": "The acceptance tests already passed. Review the diff for concrete defects only: a criterion that is unmet or faked, crashes, security problems (validation, path traversal, injection, secrets). Approve otherwise; style preferences are not defects. When rejecting, name the file and the exact fix.",
    "integrator": "Compare completed slices, test evidence and spec. Reject missing criteria or README instructions. Explain the decision.",
}


def validate(value, schema, at="$"):
    if "enum" in schema:
        if value not in schema["enum"]:
            raise ValueError(f"{at}: unknown choice")
        return
    t = schema["type"]
    if isinstance(t, list):
        if value is None and "null" in t:
            return
        t = next(k for k in t if k != "null")
    if (
        type(value)
        is not {
            "object": dict,
            "string": str,
            "array": list,
            "integer": int,
            "boolean": bool,
        }[t]
    ):
        raise ValueError(f"{at}: expected {t}")
    if t == "object":
        if not set(schema["required"]) <= set(value) <= set(schema["properties"]):
            raise ValueError(f"{at}: expected fields {schema['required']}")
        for k, v in value.items():
            validate(v, schema["properties"][k], at + "." + k)
    if t == "array":
        if not schema["minItems"] <= len(value) <= schema["maxItems"]:
            raise ValueError(f"{at}: array size")
        for i, v in enumerate(value):
            validate(v, schema["items"], f"{at}[{i}]")
    if t == "string" and len(value) < schema.get("minLength", 0):
        raise ValueError(f"{at}: empty string")
    if (
        t == "string"
        and "pattern" in schema
        and not re.fullmatch(schema["pattern"], value)
    ):
        raise ValueError(f"{at}: expected path pattern {schema['pattern']}")
    if t == "integer" and value < schema.get("minimum", value):
        raise ValueError(f"{at}: below minimum")


def input_schema(role):
    fields = {
        "rescope": ["task", "tests", "failure"],
        "triage": ["task", "tests", "failure"],
        "vision": ["description"],
        "orchestrator": ["idea"],
        "planner": ["idea", "playbook"],
        "architect": ["spec", "playbook", "scaffold"],
        "qa": ["task", "playbook", "interfaces"],
        "doc_qa": ["task", "playbook", "interfaces"],
        "implementer": ["task", "source", "feedback", "playbook", "tests"],
        "asset": ["task", "source", "feedback", "playbook", "tests"],
        "reviewer": ["task", "diff", "evidence"],
        "integrator": ["spec", "slices", "evidence"],
    }
    return obj(**{k: dict(type="string") for k in fields[role]})
