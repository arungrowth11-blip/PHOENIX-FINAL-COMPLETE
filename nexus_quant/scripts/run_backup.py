from __future__ import annotations
import os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.ops.backup import backup_databases

if __name__=="__main__":
    result=backup_databases(system_database=settings.identity_database_path if settings.auth_enabled else settings.database_path,
                            tenant_directory=settings.tenant_data_dir if settings.auth_enabled else settings.database_path.parent/"__no_tenants__",
                            backup_directory=settings.backup_dir,
                            retention_count=settings.backup_retention_count)
    print(result)
