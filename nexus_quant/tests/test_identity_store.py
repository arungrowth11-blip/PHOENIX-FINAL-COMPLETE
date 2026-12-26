import pytest
from app.security.identity import AccountLocked,AuthenticationError,AuthorizationError,IdentityStore

def make_store(tmp_path): return IdentityStore(tmp_path/"system.sqlite3",tmp_path/"tenants")
def test_owner_login_session_and_csrf(tmp_path):
    s=make_store(tmp_path); owner=s.bootstrap_owner("A","owner@example.com","correct-horse-battery-1")
    principal,session,csrf=s.login("OWNER@example.com","correct-horse-battery-1","127.0.0.1")
    assert principal==owner and s.resolve_session(session)==owner
    assert s.resolve_session(session,csrf,True)==owner
    with pytest.raises(AuthorizationError): s.resolve_session(session,"wrong",True)
def test_argon2_password_storage_and_login_lockout(tmp_path):
    s=make_store(tmp_path); p=s.bootstrap_owner("A","owner@example.com","correct-horse-battery-1")
    with s.connect() as c: saved=c.execute("SELECT password_hash FROM users WHERE user_id=?",(p.user_id,)).fetchone()[0]
    assert "correct-horse" not in saved
    for _ in range(8):
        with pytest.raises(AuthenticationError): s.login("owner@example.com","incorrect","10.0.0.1")
    with pytest.raises(AccountLocked): s.login("owner@example.com","correct-horse-battery-1","10.0.0.1")
def test_admin_can_create_limited_tenant_roles(tmp_path):
    s=make_store(tmp_path); owner=s.bootstrap_owner("A","owner@example.com","correct-horse-battery-1")
    op=s.create_user(owner,"op@example.com","another-strong-password-2","operator")
    assert op.tenant_id==owner.tenant_id
    with pytest.raises(ValueError): s.create_user(owner,"bad@example.com","another-strong-password-3","owner")
    with pytest.raises(AuthorizationError): s.create_user(op,"x@example.com","another-strong-password-3","viewer")
def test_revoked_session_is_rejected_and_tenant_paths_are_uuid_safe(tmp_path):
    s=make_store(tmp_path); s.bootstrap_owner("A","owner@example.com","correct-horse-battery-1")
    _,session,_=s.login("owner@example.com","correct-horse-battery-1"); s.revoke_session(session)
    with pytest.raises(AuthenticationError): s.resolve_session(session)
    with pytest.raises(AuthenticationError): s.tenant_database_path("../../outside")
def test_bootstrap_is_one_time_and_password_policy_applies(tmp_path):
    s=make_store(tmp_path)
    with pytest.raises(ValueError): s.bootstrap_owner("A","owner@example.com","short")
    s.bootstrap_owner("A","owner@example.com","correct-horse-battery-1")
    with pytest.raises(ValueError,match="already"): s.bootstrap_owner("B","b@example.com","another-strong-password-2")
