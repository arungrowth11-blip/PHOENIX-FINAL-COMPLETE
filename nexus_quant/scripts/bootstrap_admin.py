from __future__ import annotations
import os,sys
from getpass import getpass
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.security.identity import IdentityStore
from app.db import Database

def main():
    identity=IdentityStore(Path(os.getenv("IDENTITY_DATABASE_PATH","./data/system.sqlite3")),
                           Path(os.getenv("TENANT_DATA_DIR","./data/tenants")),
                           int(os.getenv("SESSION_TTL_HOURS","12")))
    if identity.tenant_ids(): print("Already bootstrapped; refusing to create another initial owner.",file=sys.stderr); return 2
    email=os.getenv("NEXUS_ADMIN_EMAIL","").strip() or input("Initial owner email: ").strip()
    password_file=os.getenv("NEXUS_ADMIN_PASSWORD_FILE","").strip()
    if password_file:
        try:
            password=Path(password_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            print(f"Cannot read initial password secret: {exc}",file=sys.stderr); return 2
    else:
        password=getpass("Initial owner password (12+ chars): ")
        if password!=getpass("Confirm password: "):
            print("Passwords differ.",file=sys.stderr); return 2
    try: owner=identity.bootstrap_owner(os.getenv("NEXUS_TENANT_NAME","NEXUS Workspace"),email,password)
    except (ValueError,OSError) as exc: print(f"Bootstrap failed: {exc}",file=sys.stderr); return 2
    tenant_db = Database(identity.tenant_database_path(owner.tenant_id))
    if not tenant_db.healthcheck():
        print("Initial tenant database failed integrity check.",file=sys.stderr); return 2
    print(f"Created owner {owner.email}; tenant ID {owner.tenant_id}")
    return 0
if __name__=="__main__": raise SystemExit(main())
