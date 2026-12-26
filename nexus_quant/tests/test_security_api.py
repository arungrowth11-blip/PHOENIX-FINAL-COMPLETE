from dataclasses import replace

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.test_scanner_resilience import WorkingExchange


def secure_settings(tmp_path):
    return replace(
        Settings(),
        host="127.0.0.1",
        auth_enabled=True,
        cookie_secure=True,
        trusted_proxy_tls=True,
        trusted_proxy_ips="127.0.0.1",
        session_secret="test-only-secret-value-with-more-than-32-characters",
        require_verified_derivative_tiers=True,
        identity_database_path=tmp_path / "system.sqlite3",
        tenant_data_dir=tmp_path / "tenants",
        database_path=tmp_path / "unused-default.sqlite3",
        exchange_priority="BYBIT",
        top_n_markets=1,
        candle_limit=60,
    )


def login(client, email, password):
    response = client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return client.cookies.get("nexus_csrf")


def test_login_requires_auth_and_post_requires_csrf(tmp_path):
    config = secure_settings(tmp_path)
    app = create_app(config, exchange_factory=lambda *_: WorkingExchange())
    app.state.identity.bootstrap_owner("Alpha", "owner@example.com", "correct-horse-battery-1")
    with TestClient(app, base_url="https://testserver") as client:
        assert client.get("/api/state").status_code == 401
        assert "Sign in" in client.get("/").text
        csrf = login(client, "owner@example.com", "correct-horse-battery-1")
        assert csrf
        assert client.get("/auth/me").json()["user"]["role"] == "owner"
        blocked = client.post("/api/scan")
        assert blocked.status_code == 403
        allowed = client.post("/api/scan", headers={"X-CSRF-Token": csrf})
        assert allowed.status_code == 200
        assert allowed.json()["orders_submitted"] == 0


def test_tenant_provisioning_and_data_isolation_are_server_derived(tmp_path):
    config = secure_settings(tmp_path)
    app = create_app(config, exchange_factory=lambda *_: WorkingExchange())
    owner = app.state.identity.bootstrap_owner("Alpha", "owner@example.com", "correct-horse-battery-1")
    with TestClient(app, base_url="https://testserver") as client:
        csrf = login(client, owner.email, "correct-horse-battery-1")
        provisioned = client.post(
            "/api/platform/tenants",
            json={"name":"Beta","owner_email":"beta-owner@example.com",
                  "owner_password":"another-strong-password-2"},
            headers={"X-CSRF-Token":csrf},
        )
        assert provisioned.status_code == 200, provisioned.text
        beta_id = provisioned.json()["tenant"]["tenant_id"]

        # Write a tenant-A scan record directly to its own durable database.
        first_services = app.state.tenant_services.get(owner.tenant_id)
        first_services.database.save_scan({
            "scan_id":"tenant-a-only", "started_at":"2026-12-26T00:00:00+00:00",
            "completed_at":"2026-12-26T00:01:00+00:00", "status":"DATA_UNAVAILABLE",
            "exchange":None, "symbols_requested":0, "symbols_scanned":0, "candidates":0,
            "decisions":[], "errors":[], "exchange_health":[], "duration_ms":1,
            "orders_submitted":0,
        })
        first_path = app.state.identity.tenant_database_path(owner.tenant_id)

        assert client.post("/auth/logout",headers={"X-CSRF-Token":csrf}).status_code == 200
        csrf_beta=login(client,"beta-owner@example.com","another-strong-password-2")
        second = client.get("/api/state")
        assert second.status_code==200
        assert second.json()["latest_scan"] is None
        second_path = app.state.identity.tenant_database_path(beta_id)
        assert first_path != second_path
        assert first_path.exists() and second_path.exists()
        users = client.get("/api/admin/users")
        assert users.status_code == 200
        assert [x["email"] for x in users.json()["users"]] == ["beta-owner@example.com"]


def test_viewer_cannot_submit_scan_or_mutate_paper(tmp_path):
    config=secure_settings(tmp_path)
    app=create_app(config,exchange_factory=lambda *_: WorkingExchange())
    owner=app.state.identity.bootstrap_owner("Alpha","owner@example.com","correct-horse-battery-1")
    app.state.identity.create_user(owner,"viewer@example.com","viewer-strong-password-3","viewer")
    with TestClient(app,base_url="https://testserver") as client:
        csrf=login(client,"viewer@example.com","viewer-strong-password-3")
        assert client.get("/api/state").status_code==200
        assert client.post("/api/scan",headers={"X-CSRF-Token":csrf}).status_code==403
        assert client.get("/api/admin/users").status_code==403


def test_remote_bind_requires_auth_secure_cookie_and_trusted_tls(tmp_path):
    config=replace(secure_settings(tmp_path),host="0.0.0.0",cookie_secure=False)
    try:
        create_app(config)
    except RuntimeError as exc:
        assert "Unauthenticated remote binding is disabled" in str(exc) or "secure cookies" in str(exc)
    else:
        raise AssertionError("remote access cannot start without secure cookie and TLS proxy controls")
