GUIDE = (
    "Use installed Python 3.12 (standard library plus pytest), Node 18, or TypeScript. Nothing else can be "
    "installed: no pip/npm packages such as pygame. Define a public interface for each slice. Include "
    "reproducible README usage. Tests run headless with no display, keyboard or network. "
    "Games and other interactive programs: put all rules and state in a pure-logic module with no I/O "
    "(e.g. a class with step()/tick(), explicit direction/input methods and a seeded random.Random), "
    "tested directly. Put the window in a separate module that imports tkinter at module top as tk (standard library, works on "
    "Windows, macOS and Linux; never curses, which Windows lacks), imports the logic module, creates the "
    "Tk window only inside main() under if __name__ == '__main__', and drives the logic with root.after(). "
    "Tests must never open a window or call mainloop()."
)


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
