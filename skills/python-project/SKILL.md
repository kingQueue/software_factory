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
