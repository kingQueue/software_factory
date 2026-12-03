GUIDE = "Use installed Python 3.12, Node 18, TypeScript, or a configured offline worker image. Define a public interface for each slice. Include reproducible README usage."


def scaffold(kind):
    return {}


def checks(kind, root, final):
    checks = []
    if list(root.rglob("*.py")):
        checks.extend(
            [
                ["python", "-m", "compileall", "-q", "."],
                ["ruff", "check", "--isolated", "--select", "E9,F63,F7,F82", "."],
            ]
        )
    for f in sorted(root.rglob("*.js")):
        checks.append(["node", "--check", f.relative_to(root).as_posix()])
    if (root / "tsconfig.json").exists():
        checks.append(["tsc", "-p", "tsconfig.json"])
    return checks
