from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import settings
from app.ops.backup import BackupError, restore_archive


def main() -> int:
    archives = sorted(
        settings.backup_dir.glob("nexus-backup-*.zip"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    if not archives:
        print("RESTORE_DRILL_FAILED: no verified snapshot archive exists", file=sys.stderr)
        return 2
    archive = archives[0]
    try:
        with tempfile.TemporaryDirectory(prefix="nexus-restore-drill-", dir="/tmp") as temp:
            destination = Path(temp) / "restored"
            restore_archive(archive, destination)
            restored = sorted(destination.rglob("*.sqlite3"))
            if not restored:
                raise BackupError("restored archive contained no SQLite databases")
            result = {
                "status": "PASS",
                "archive": archive.name,
                "restored_database_count": len(restored),
                "restore_target": "ephemeral /tmp directory, removed after check",
                "active_database_files_modified": False,
            }
            print(json.dumps(result, sort_keys=True))
        return 0
    except Exception as exc:
        print(
            json.dumps({
                "status": "FAIL",
                "error_type": type(exc).__name__,
                "message": str(exc)[:200],
            }),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
