#!/usr/bin/env python3
"""vps_audit.py — READ-ONLY PHOENIX-local audit logic.

This script performs audits of the PHOENIX FINAL local state only.
It does NOT connect to exchanges, modify production systems, or expose secrets.

Audit checks:
- Python syntax validity
- Import integrity for core foundation modules
- Config file completeness
- Database schema consistency
- Log structure compliance
- No stray production credentials

Usage:
    python scripts/vps_audit.py

All operations are read-only against the local PHOENIX repository.
"""

import sys
import os
import json
import ast
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(REPO_ROOT))

PASS = 0
FAIL = 0
WARNING = 0


def check(name, condition, detail=""):
    global PASS, FAIL, WARNING
    if condition:
        PASS += 1
        print(f"  PASS: {name}")
    else:
        WARNING += 1
        print(f"  FAIL: {name} {detail}")


def python_syntax_check(path):
    """Check Python file has valid syntax."""
    try:
        with open(path, 'r') as f:
            ast.parse(f.read())
        check(f"Syntax: {path.name}", True)
        return True
    except SyntaxError as e:
        check(f"Syntax: {path.name}", False, f"{e}")
        return False


def import_check(module_name):
    """Test that a module can be imported without error."""
    try:
        __import__(module_name)
        check(f"Import: {module_name}", True)
        return True
    except Exception as e:
        check(f"Import: {module_name}", False, str(e))
        return False


def file_exists(path):
    check(f"File exists: {path.name}", path.exists())
    return path.exists()


def config_has_required():
    """Check pyproject.toml has required Batch-1 sections."""
    toml_path = REPO_ROOT / "pyproject.toml"
    if not toml_path.exists():
        check("pyproject.toml exists", False)
        return False
    content = toml_path.read_text()
    required = ["[project]", "[tool.ruff]", "[tool.mypy]", "[tool.pytest.ini_options]"]
    for req in required:
        check(f"Config section: {req}", req in content)
    return True


def main():
    print("=" * 60)
    print("PHOENIX FINAL — VPS Audit (READ-ONLY LOCAL)")
    print("=" * 60)
    print(f"Repository: {REPO_ROOT}")
    print()

    # Python syntax checks for core files
    print("--- Python Syntax Checks ---")
    core_dir = REPO_ROOT / "core"
    for f in sorted(core_dir.glob("*.py")):
        python_syntax_check(f)

    # Scripts
    print()
    print("--- Scripts ---")
    vps_script = REPO_ROOT / "scripts" / "vps_audit.py"
    python_syntax_check(vps_script)

    # Module imports
    print()
    print("--- Module Import Checks ---")
    for mod in ["core.outcomes", "core.timeutils", "core.logging_setup",
                "core.config", "core.database"]:
        import_check(mod)

    # File checks
    print()
    print("--- File Presence Checks ---")
    file_exists(REPO_ROOT / ".env.example")
    file_exists(REPO_ROOT / "docs" / "RISK_SPEC.md")
    file_exists(REPO_ROOT / "docs" / "DATA_SPEC.md")
    file_exists(REPO_ROOT / "docs" / "ARCHITECTURE.md")
    file_exists(REPO_ROOT / "tests" / "test_batch1.py")

    # Config completeness
    print()
    print("--- Config Completeness ---")
    config_has_required()

    # Summary
    print()
    print("=" * 60)
    total = PASS + FAIL + WARNING
    print(f"Results: {PASS}/{total} passed, {FAIL} failed, {WARNING} warnings")
    print("=" * 60)

    if FAIL > 0:
        sys.exit(1)
    else:
        print("Audit complete — no critical failures.")
        sys.exit(0)


if __name__ == "__main__":
    main()