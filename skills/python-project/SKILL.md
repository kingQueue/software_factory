---
name: python-project
description: Python package, CLI and library layout with pytest acceptance tests
playbooks: generic, mcp-python
roles: implementer, qa, architect
---
- Standard library only unless the spec names a package available offline (pytest is installed).
- Put code in a package or module at the project root (e.g. `wordcount/core.py`, `wordcount/__main__.py`). Tests import it by that path; the project root is on PYTHONPATH.
- CLIs: argparse in `main(argv=None) -> int`, `if __name__ == "__main__": raise SystemExit(main())`. Print results to stdout, errors to stderr, nonzero exit on error.
- Tests: `tests/sN/test_*.py` with plain pytest functions. Run CLIs with `subprocess.run([sys.executable, "-m", "pkg", ...], capture_output=True, text=True)` and use `tmp_path` for files. Assert exact documented outputs only; compare floats with pytest.approx.
- Keep each file focused and under ~200 lines. Type hints on public functions. Read files with encoding="utf-8".
- Games and GUIs: logic in a pure module (e.g. `pkg/logic.py`: state, `step()`, `set_direction()`, seeded `random.Random(seed)`), window in `pkg/app.py`, which does `import tkinter as tk` at module top (no other module imports tkinter) and builds the window inside `main()`, animated with `root.after(ms, tick)` and arrow-key bindings. `python -m pkg` runs it via `pkg/__main__.py`. Tests import only the logic module; never create `tk.Tk()` or call `mainloop()` in tests.
