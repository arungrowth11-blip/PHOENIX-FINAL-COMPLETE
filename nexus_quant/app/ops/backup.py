from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


class BackupError(RuntimeError):
    pass


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_sqlite(source: Path, target: Path) -> None:
    source = source.resolve()
    if not source.is_file():
        raise BackupError(f"Database does not exist: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True, timeout=30)
        dst = sqlite3.connect(target, timeout=30)
        with src, dst:
            src.backup(dst, pages=256, sleep=0.05)
            check = dst.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                raise BackupError(f"SQLite integrity check failed for {source.name}: {check}")
        src.close()
        dst.close()
    except sqlite3.Error as exc:
        raise BackupError(f"SQLite snapshot failed for {source.name}: {exc}") from exc


def backup_databases(*, system_database: Path | None, tenant_directory: Path,
                     backup_directory: Path, retention_count: int = 14) -> Path:
    """Create a checksummed, transactionally snapshotted SQLite archive.

    Each DB is copied through SQLite's backup API (not raw live-file copying),
    then integrity-checked before it enters the archive.
    """
    tenant_directory = Path(tenant_directory)
    backup_directory = Path(backup_directory)
    backup_directory.mkdir(parents=True, exist_ok=True)
    sources: list[tuple[str, Path]] = []
    if system_database is not None and Path(system_database).exists():
        sources.append(("system.sqlite3", Path(system_database)))
    if tenant_directory.exists():
        for src in sorted(tenant_directory.glob("*.sqlite3")):
            try:
                uuid.UUID(src.stem)
            except ValueError:
                raise BackupError(f"Unexpected tenant database filename: {src.name}")
            sources.append((f"tenants/{src.name}", src))
    if not sources:
        raise BackupError("No SQLite databases found; refusing to create an empty backup")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    name = f"nexus-backup-{stamp}.zip"
    final_path = backup_directory / name
    if final_path.exists():
        raise BackupError(f"Backup archive already exists: {final_path}")

    with tempfile.TemporaryDirectory(prefix="nexus-backup-") as temp:
        temp_root = Path(temp)
        manifest = {
            "format": "NEXUS_SQLITE_BACKUP_V1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "databases": [],
        }
        snapshots: list[tuple[str, Path]] = []
        for relative, source in sources:
            target = temp_root / relative
            _snapshot_sqlite(source, target)
            manifest["databases"].append({
                "path": relative, "sha256": _sha(target), "size_bytes": target.stat().st_size
            })
            snapshots.append((relative, target))
        manifest_path = temp_root / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        tmp_archive = backup_directory / f".{name}.{os.getpid()}.tmp"
        try:
            with zipfile.ZipFile(tmp_archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                archive.write(manifest_path, "manifest.json")
                for relative, target in snapshots:
                    archive.write(target, relative)
            # Re-open and verify the completed ZIP before publishing it atomically.
            with zipfile.ZipFile(tmp_archive, "r") as archive:
                bad = archive.testzip()
                if bad:
                    raise BackupError(f"Backup archive CRC failed at {bad}")
            os.replace(tmp_archive, final_path)
        finally:
            if tmp_archive.exists():
                tmp_archive.unlink()

    archives = sorted(backup_directory.glob("nexus-backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in archives[max(1, retention_count):]:
        old.unlink(missing_ok=True)
    return final_path


def restore_archive(archive_path: Path, destination: Path) -> Path:
    """Restore into a new directory only; never overwrite an active database."""
    archive_path, destination = Path(archive_path), Path(destination)
    if destination.exists():
        raise BackupError("Restore destination must not exist; active data is never overwritten")
    if not archive_path.is_file():
        raise BackupError("Backup archive is missing")
    staging = destination.with_name(destination.name + f".restore-{uuid.uuid4().hex}")
    staging.mkdir(parents=True, exist_ok=False)
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise BackupError("Archive contains duplicate paths")
            if "manifest.json" not in names:
                raise BackupError("Backup manifest is missing")
            manifest = json.loads(archive.read("manifest.json"))
            if manifest.get("format") != "NEXUS_SQLITE_BACKUP_V1":
                raise BackupError("Unsupported backup format")
            expected = {row["path"]: row for row in manifest.get("databases", [])}
            actual = set(names) - {"manifest.json"}
            if actual != set(expected):
                raise BackupError("Archive file list does not match its manifest")
            for relative in sorted(actual):
                p = PurePosixPath(relative)
                if p.is_absolute() or ".." in p.parts or not (relative == "system.sqlite3" or
                     (len(p.parts) == 2 and p.parts[0] == "tenants" and p.suffix == ".sqlite3")):
                    raise BackupError(f"Unsafe archive path: {relative}")
                target = staging.joinpath(*p.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                payload = archive.read(relative)
                target.write_bytes(payload)
                info = expected[relative]
                if _sha(target) != info["sha256"] or target.stat().st_size != int(info["size_bytes"]):
                    raise BackupError(f"Checksum or size mismatch: {relative}")
                try:
                    with sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True) as db:
                        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                            raise BackupError(f"Restored database failed integrity check: {relative}")
                except sqlite3.Error as exc:
                    raise BackupError(f"Restored database is unreadable: {relative}") from exc
        os.replace(staging, destination)
        return destination
    except Exception:
        import shutil
        shutil.rmtree(staging, ignore_errors=True)
        raise
