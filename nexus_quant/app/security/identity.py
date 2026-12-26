from __future__ import annotations
import hashlib, json, re, secrets, sqlite3, uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError

ROLES={"viewer":10,"operator":20,"admin":30,"owner":40}
EMAIL_RE=re.compile(r"^[^\s@]{1,64}@[^\s@]{1,190}$")
def _now(): return datetime.now(timezone.utc)
def _ts(v): return v.isoformat(timespec="seconds")
def _hash(v, pepper=""):
    if pepper:
        import hmac
        return hmac.new(pepper.encode(), v.encode(), hashlib.sha256).hexdigest()
    return hashlib.sha256(v.encode()).hexdigest()
def _email(v):
    v=v.strip().lower()
    if len(v)>254 or not EMAIL_RE.fullmatch(v): raise ValueError("A valid email address is required")
    return v
def _password(v):
    if not isinstance(v,str) or not 12<=len(v)<=256: raise ValueError("Password must contain 12..256 characters")

@dataclass(frozen=True,slots=True)
class Principal:
    user_id:str
    tenant_id:str
    email:str
    role:str
    def permits(self,role:str)->bool: return ROLES.get(self.role,0)>=ROLES.get(role,10_000)

class AuthenticationError(RuntimeError): pass
class AccountLocked(AuthenticationError): pass
class AuthorizationError(RuntimeError): pass

class IdentityStore:
    """Opaque server-side sessions; tenant data is isolated in UUID-named SQLite files."""
    def __init__(self,path:Path,tenant_data_dir:Path,session_ttl_hours:int=12,pepper:str=""):
        self.path=Path(path); self.tenant_data_dir=Path(tenant_data_dir)
        self.path.parent.mkdir(parents=True,exist_ok=True); self.tenant_data_dir.mkdir(parents=True,exist_ok=True)
        self.session_ttl=timedelta(hours=max(1,min(session_ttl_hours,72))); self.pepper=pepper
        self.hasher=PasswordHasher(time_cost=3,memory_cost=65536,parallelism=2,hash_len=32,salt_len=16)
        self.dummy_hash=self.hasher.hash("NEXUS invalid-user timing padding password")
        self._init()
    def connect(self):
        c=sqlite3.connect(self.path,timeout=20); c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON"); c.execute("PRAGMA busy_timeout=20000"); return c
    def _create_empty_tenant_database(self, tenant_id: str) -> None:
        # Materialise the isolated file at provisioning time so readiness checks
        # never mistake an intentionally uninitialised workspace for a healthy DB.
        path = self.tenant_database_path(tenant_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path, timeout=20) as tenant_db:
            tenant_db.execute("PRAGMA journal_mode=WAL")
            result = tenant_db.execute("PRAGMA quick_check").fetchone()
            if not result or result[0] != "ok":
                raise sqlite3.DatabaseError("New tenant database failed SQLite quick_check")

    def _init(self):
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript("""
            CREATE TABLE IF NOT EXISTS tenants(tenant_id TEXT PRIMARY KEY,name TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('ACTIVE','SUSPENDED')),created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS users(user_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,email TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('viewer','operator','admin','owner')),active INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,FOREIGN KEY(tenant_id) REFERENCES tenants(tenant_id));
            CREATE INDEX IF NOT EXISTS users_tenant_idx ON users(tenant_id,email);
            CREATE TABLE IF NOT EXISTS sessions(session_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,tenant_id TEXT NOT NULL,csrf_hash TEXT NOT NULL,created_at TEXT NOT NULL,expires_at TEXT NOT NULL,last_seen_at TEXT NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,FOREIGN KEY(user_id) REFERENCES users(user_id),FOREIGN KEY(tenant_id) REFERENCES tenants(tenant_id));
            CREATE INDEX IF NOT EXISTS sessions_expiry_idx ON sessions(expires_at);
            CREATE TABLE IF NOT EXISTS login_attempts(attempt_key TEXT PRIMARY KEY,failures INTEGER NOT NULL,window_started_at TEXT NOT NULL,blocked_until TEXT);
            CREATE TABLE IF NOT EXISTS security_audit(audit_id INTEGER PRIMARY KEY AUTOINCREMENT,occurred_at TEXT NOT NULL,tenant_id TEXT,user_id TEXT,event_type TEXT NOT NULL,remote_ip TEXT,detail_json TEXT NOT NULL);
            """)
    def _audit(self,c,event,tenant_id=None,user_id=None,ip=None,detail=None):
        c.execute("INSERT INTO security_audit(occurred_at,tenant_id,user_id,event_type,remote_ip,detail_json) VALUES(?,?,?,?,?,?)",
                  (_ts(_now()),tenant_id,user_id,event,(ip or "")[:64],json.dumps(detail or {},separators=(",",":"),sort_keys=True)))
    def bootstrap_owner(self,name,email,password):
        _password(password); email=_email(email); tid,uid=str(uuid.uuid4()),str(uuid.uuid4()); now=_ts(_now())
        with self.connect() as c:
            if c.execute("SELECT 1 FROM users LIMIT 1").fetchone(): raise ValueError("Identity store is already bootstrapped")
            c.execute("INSERT INTO tenants VALUES(?,?,'ACTIVE',?)",(tid,name.strip()[:120] or "NEXUS Workspace",now))
            c.execute("INSERT INTO users VALUES(?,?,?,?, 'owner',1,?,?)",(uid,tid,email,self.hasher.hash(password),now,now))
            self._audit(c,"OWNER_BOOTSTRAPPED",tid,uid)
        self._create_empty_tenant_database(tid)
        return Principal(uid,tid,email,"owner")
    def create_user(self,actor,email,password,role):
        if not actor.permits("admin"): raise AuthorizationError("Tenant admin role is required")
        role=role.strip().lower()
        if role not in {"viewer","operator","admin"}: raise ValueError("Admin may create viewer/operator/admin only")
        _password(password); email=_email(email); uid=str(uuid.uuid4()); now=_ts(_now())
        with self.connect() as c:
            tenant=c.execute("SELECT status FROM tenants WHERE tenant_id=?",(actor.tenant_id,)).fetchone()
            if not tenant or tenant["status"]!="ACTIVE": raise AuthorizationError("Tenant is not active")
            try: c.execute("INSERT INTO users VALUES(?,?,?,?,?,1,?,?)",(uid,actor.tenant_id,email,self.hasher.hash(password),role,now,now))
            except sqlite3.IntegrityError as e: raise ValueError("Email address is already registered") from e
            self._audit(c,"TENANT_USER_CREATED",actor.tenant_id,actor.user_id,detail={"new_user_id":uid,"role":role})
        return Principal(uid,actor.tenant_id,email,role)
    def provision_tenant(self,actor,name,email,password):
        if actor.role!="owner": raise AuthorizationError("Tenant owner role is required to provision a workspace")
        _password(password); email=_email(email)
        tid,uid=str(uuid.uuid4()),str(uuid.uuid4()); now=_ts(_now())
        with self.connect() as c:
            c.execute("INSERT INTO tenants VALUES(?,?,'ACTIVE',?)",(tid,name.strip()[:120] or "NEXUS Workspace",now))
            try: c.execute("INSERT INTO users VALUES(?,?,?,?, 'owner',1,?,?)",(uid,tid,email,self.hasher.hash(password),now,now))
            except sqlite3.IntegrityError as e:
                c.execute("DELETE FROM tenants WHERE tenant_id=?",(tid,))
                raise ValueError("Email address is already registered") from e
            self._audit(c,"TENANT_PROVISIONED",actor.tenant_id,actor.user_id,detail={"new_tenant_id":tid,"new_owner_id":uid})
        self._create_empty_tenant_database(tid)
        return Principal(uid,tid,email,"owner")
    def list_users(self,actor):
        if not actor.permits("admin"): raise AuthorizationError("Tenant admin role is required")
        with self.connect() as c: rows=c.execute("SELECT user_id,email,role,active,created_at FROM users WHERE tenant_id=? ORDER BY created_at",(actor.tenant_id,)).fetchall()
        return [dict(r) for r in rows]
    def _fail(self,c,key,now):
        row=c.execute("SELECT * FROM login_attempts WHERE attempt_key=?",(_hash(key,self.pepper),)).fetchone()
        if not row or now-datetime.fromisoformat(row["window_started_at"])>timedelta(minutes=15): n,start=1,now
        else: n,start=int(row["failures"])+1,datetime.fromisoformat(row["window_started_at"])
        block=_ts(now+timedelta(minutes=15)) if n>=8 else None
        c.execute("INSERT INTO login_attempts VALUES(?,?,?,?) ON CONFLICT(attempt_key) DO UPDATE SET failures=excluded.failures,window_started_at=excluded.window_started_at,blocked_until=excluded.blocked_until",(_hash(key,self.pepper),n,_ts(start),block))
    def login(self,email,password,remote_ip=None):
        email=_email(email); now=_now(); key=email+"|"+(remote_ip or "unknown")[:64]
        with self.connect() as c:
            attempt=c.execute("SELECT blocked_until FROM login_attempts WHERE attempt_key=?",(_hash(key,self.pepper),)).fetchone()
            if attempt and attempt["blocked_until"] and datetime.fromisoformat(attempt["blocked_until"])>now: raise AccountLocked("Login temporarily locked")
            row=c.execute("SELECT u.*,t.status AS tenant_status FROM users u JOIN tenants t ON t.tenant_id=u.tenant_id WHERE u.email=?",(email,)).fetchone()
            encoded=row["password_hash"] if row else self.dummy_hash; valid=False
            try: valid=self.hasher.verify(encoded,password)
            except (VerifyMismatchError,VerificationError,InvalidHashError): valid=False
            if not row or not valid or not row["active"] or row["tenant_status"]!="ACTIVE":
                self._fail(c,key,now); self._audit(c,"LOGIN_REJECTED",ip=remote_ip,detail={"account_known":bool(row)})
                c.commit()  # Persist lockout/audit counters before returning the authentication error.
                raise AuthenticationError("Invalid email or password")
            c.execute("DELETE FROM login_attempts WHERE attempt_key=?",(_hash(key,self.pepper),))
            if self.hasher.check_needs_rehash(encoded): c.execute("UPDATE users SET password_hash=?,updated_at=? WHERE user_id=?",(self.hasher.hash(password),_ts(now),row["user_id"]))
            session,secrets_csrf=secrets.token_urlsafe(48),secrets.token_urlsafe(32)
            c.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?,?,0)",(_hash(session,self.pepper),row["user_id"],row["tenant_id"],_hash(secrets_csrf,self.pepper),_ts(now),_ts(now+self.session_ttl),_ts(now)))
            self._audit(c,"LOGIN_SUCCEEDED",row["tenant_id"],row["user_id"],remote_ip)
            principal=Principal(row["user_id"],row["tenant_id"],row["email"],row["role"])
        return principal,session,secrets_csrf
    def resolve_session(self,token,csrf_token=None,require_csrf=False):
        if not token or len(token)>256: raise AuthenticationError("Authentication required")
        now=_now()
        with self.connect() as c:
            row=c.execute("SELECT s.session_hash,s.csrf_hash,s.expires_at,s.revoked,u.user_id,u.tenant_id,u.email,u.role,u.active,t.status tenant_status FROM sessions s JOIN users u ON u.user_id=s.user_id JOIN tenants t ON t.tenant_id=s.tenant_id WHERE s.session_hash=?",(_hash(token,self.pepper),)).fetchone()
            if not row or row["revoked"] or not row["active"] or row["tenant_status"]!="ACTIVE": raise AuthenticationError("Session invalid or revoked")
            if datetime.fromisoformat(row["expires_at"])<=now:
                c.execute("DELETE FROM sessions WHERE session_hash=?",(row["session_hash"],)); raise AuthenticationError("Session expired")
            if require_csrf and (not csrf_token or not secrets.compare_digest(_hash(csrf_token,self.pepper),row["csrf_hash"])): raise AuthorizationError("CSRF token missing or invalid")
            c.execute("UPDATE sessions SET last_seen_at=? WHERE session_hash=?",(_ts(now),row["session_hash"]))
            return Principal(row["user_id"],row["tenant_id"],row["email"],row["role"])
    def revoke_session(self,token):
        with self.connect() as c: c.execute("UPDATE sessions SET revoked=1 WHERE session_hash=?",(_hash(token,self.pepper),))
    def tenant_ids(self):
        with self.connect() as c: rows=c.execute("SELECT tenant_id FROM tenants WHERE status='ACTIVE'").fetchall()
        return [r["tenant_id"] for r in rows]
    def tenant_database_path(self,tenant_id):
        try: safe=str(uuid.UUID(tenant_id))
        except (ValueError,TypeError,AttributeError) as e: raise AuthenticationError("Invalid tenant identity") from e
        root=self.tenant_data_dir.resolve(); result=(root/(safe+".sqlite3")).resolve()
        if result.parent!=root: raise AuthenticationError("Tenant path escaped storage root")
        return result
    def cleanup_expired_sessions(self):
        with self.connect() as c: return c.execute("DELETE FROM sessions WHERE expires_at<? OR revoked=1",(_ts(_now()),)).rowcount
    def healthcheck(self):
        try:
            with self.connect() as c: return c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        except sqlite3.Error: return False
