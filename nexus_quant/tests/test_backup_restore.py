import sqlite3
import zipfile
import pytest

from app.ops.backup import BackupError,backup_databases,restore_archive


def db(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE IF NOT EXISTS sample(value TEXT)")
        c.execute("INSERT INTO sample(value) VALUES(?)",(value,))


def test_backup_and_restore_verify_all_tenant_databases(tmp_path):
    system=tmp_path/"system.sqlite3"; tenants=tmp_path/"tenants"; backup=tmp_path/"backups"
    db(system,"identity"); db(tenants/"11111111-1111-4111-8111-111111111111.sqlite3","tenant-a")
    db(tenants/"22222222-2222-4222-8222-222222222222.sqlite3","tenant-b")
    archive=backup_databases(system_database=system,tenant_directory=tenants,backup_directory=backup)
    restored=restore_archive(archive,tmp_path/"restored")
    with sqlite3.connect(restored/"system.sqlite3") as c: assert c.execute("SELECT value FROM sample").fetchone()[0]=="identity"
    with sqlite3.connect(restored/"tenants"/"11111111-1111-4111-8111-111111111111.sqlite3") as c:
        assert c.execute("SELECT value FROM sample").fetchone()[0]=="tenant-a"
    with sqlite3.connect(restored/"tenants"/"22222222-2222-4222-8222-222222222222.sqlite3") as c:
        assert c.execute("SELECT value FROM sample").fetchone()[0]=="tenant-b"


def test_restore_refuses_overwrite_and_corrupt_checksum(tmp_path):
    system=tmp_path/"system.sqlite3"; db(system,"data")
    archive=backup_databases(system_database=system,tenant_directory=tmp_path/"none",
                              backup_directory=tmp_path/"backups")
    with pytest.raises(BackupError,match="must not exist"):
        restore_archive(archive,tmp_path)
    altered=tmp_path/"altered.zip"
    with zipfile.ZipFile(archive) as src, zipfile.ZipFile(altered,"w") as out:
        for name in src.namelist():
            payload=src.read(name)
            if name=="system.sqlite3": payload+=b"changed"
            out.writestr(name,payload)
    with pytest.raises(BackupError,match="Checksum"):
        restore_archive(altered,tmp_path/"bad-restore")


def test_backup_refuses_unknown_tenant_filename(tmp_path):
    db(tmp_path/"tenants"/"not-a-uuid.sqlite3","bad")
    with pytest.raises(BackupError,match="Unexpected tenant"):
        backup_databases(system_database=None,tenant_directory=tmp_path/"tenants",
                         backup_directory=tmp_path/"backups")
