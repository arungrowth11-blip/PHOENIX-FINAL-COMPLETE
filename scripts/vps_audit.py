#!/usr/bin/env python3
"""Read-only source audit for PHOENIX. Any failed check returns exit code 1."""
from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"PASS: {name}")
    else:
        FAIL += 1
        print(f"FAIL: {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    print("PHOENIX FINAL — READ-ONLY SOURCE AUDIT")
    print(f"Repository: {ROOT}")
    python_files = sorted(
        path for path in ROOT.rglob("*.py")
        if not any(part in {".git", ".venv", "venv", "__pycache__"} for part in path.parts)
    )
    for path in python_files:
        try:
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            check(f"syntax {path.relative_to(ROOT)}", True)
        except (OSError, SyntaxError) as exc:
            check(f"syntax {path.relative_to(ROOT)}", False, str(exc))

    modules = (
        "core", "data", "exchange", "features", "liquidity", "microstructure",
        "models", "portfolio", "regime", "risk", "strategies", "execution", "backtest", "runtime",
    )
    for name in modules:
        try:
            importlib.import_module(name)
            check(f"import {name}", True)
        except Exception as exc:
            check(f"import {name}", False, f"{type(exc).__name__}: {exc}")

    required = (
        ".env.example", "AGENTS.md", "PHOENIX_PROTECTED_PATHS.txt",
        "pyproject.toml", "docs/ARCHITECTURE.md", "docs/RISK_SPEC.md",
        "docs/DATA_SPEC.md", "tests/test_world_class_engine.py", "docs/OPERATIONS.md", "runtime/decision.py", "scripts/paper_scan.py",
    )
    for name in required:
        check(f"required file {name}", (ROOT / name).is_file())

    total = PASS + FAIL
    print(f"RESULT: {PASS}/{total} passed; {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
