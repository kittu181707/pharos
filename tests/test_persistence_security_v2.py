"""Tests for pluggable storage, migrations, backup/restore, checkpoints, retention, audit, security, and API ops."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pharos import api, core
from pharos.ingest import Page, ParsedDocument
from pharos.schemas import DocumentInput
from pharos.security import (
    SECURITY_HEADERS,
    ApiKeyRegistry,
    AuthError,
    AuthPrincipal,
    CSRFError,
    CSRFProtector,
    OrgQuotaTracker,
    PermissionDeniedError,
    QuotaExceededError,
    SandboxError,
    SandboxLimits,
    SecurityContext,
    SymmetricEncryptor,
    TenantIsolationError,
    TokenBucketRateLimiter,
    check_document_access,
    check_permission,
    cors_origins_from_env,
    enforce_org_access,
    parse_document_sandboxed,
    sign_bearer_token,
    verify_bearer_token,
)
from pharos.storage_backend import (
    Migration,
    PostgresBackend,
    SchemaMigrator,
    SQLiteBackend,
    adapt_ddl,
    adapt_sql,
    parse_database_url,
    upsert_sql,
)
from pharos.store import Store


# ---------------------------------------------------------------------------
# 1. Pluggable storage backend, dialects, pooling, and migrations
# ---------------------------------------------------------------------------


def test_parse_database_url_and_dialect_helpers(tmp_path):
    mem = parse_database_url(":memory:")
    assert mem.dialect == "sqlite"
    assert mem.is_memory is True

    sq = parse_database_url(f"sqlite:///{tmp_path}/app.db")
    assert sq.dialect == "sqlite"
    assert str(tmp_path) in (sq.sqlite_path or "")

    pg = parse_database_url("postgresql://user:pass@localhost:5432/pharos", pool_size=8)
    assert pg.dialect == "postgresql"
    assert pg.pool_size == 8

    # adapt_sql translates ? outside string literals
    sql = "SELECT * FROM cases WHERE id=? AND title='what?'"
    assert adapt_sql(sql, "sqlite") == sql
    assert adapt_sql(sql, "postgresql") == "SELECT * FROM cases WHERE id=%s AND title='what?'"

    # adapt_ddl translates AUTOINCREMENT and REAL
    ddl = "CREATE TABLE t (seq INTEGER PRIMARY KEY AUTOINCREMENT, score REAL);"
    pg_ddl = adapt_ddl(ddl, "postgresql")
    assert "BIGSERIAL PRIMARY KEY" in pg_ddl
    assert "DOUBLE PRECISION" in pg_ddl

    # upsert_sql
    up_sq = upsert_sql("clarifications", ["case_id", "qkey", "sent"], ["case_id", "qkey"], ["sent"], "sqlite")
    up_pg = upsert_sql("clarifications", ["case_id", "qkey", "sent"], ["case_id", "qkey"], ["sent"], "postgresql")
    assert "VALUES (?, ?, ?)" in up_sq and "ON CONFLICT(case_id, qkey) DO UPDATE SET sent=excluded.sent" in up_sq
    assert "VALUES (%s, %s, %s)" in up_pg and "ON CONFLICT(case_id, qkey) DO UPDATE SET sent=excluded.sent" in up_pg


def test_postgres_backend_with_mock_driver():
    executed: list[tuple[str, tuple]] = []

    class FakeCursor:
        def __init__(self):
            self.description = [("id",), ("org_id",)]
            self._rows = [("c1", "org-a")]

        def execute(self, sql, params=()):
            executed.append((sql, tuple(params)))

        def fetchone(self):
            return self._rows[0]

        def fetchall(self):
            return list(self._rows)

    class FakeConn:
        def cursor(self):
            return FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    cfg = parse_database_url("postgresql://localhost/pharos", pool_size=2)
    backend = PostgresBackend(cfg, connect_fn=lambda _url: FakeConn())
    with backend.transaction(write=True) as conn:
        row = backend.fetchone(conn, "SELECT id, org_id FROM cases WHERE id=?", ("c1",))
        assert row == {"id": "c1", "org_id": "org-a"}
    backend.close()
    assert any("SELECT id, org_id FROM cases WHERE id=%s" in s for s, _ in executed)


def test_schema_migrator_versioning_and_idempotency(tmp_path):
    cfg = parse_database_url(str(tmp_path / "mig.db"))
    backend = SQLiteBackend(cfg)
    migs = [
        Migration(version=1, name="create_items", sql="CREATE TABLE items (id TEXT PRIMARY KEY, val TEXT);"),
        Migration(version=2, name="add_tag", sql="ALTER TABLE items ADD COLUMN tag TEXT;"),
    ]
    migrator = SchemaMigrator(backend, migs)
    assert migrator.current_version() == 0
    assert migrator.migrate(target_version=1) == [1]
    assert migrator.current_version() == 1
    assert migrator.migrate() == [2]
    assert migrator.current_version() == 2
    assert migrator.migrate() == []  # idempotent
    applied = migrator.applied_versions()
    assert set(applied.keys()) == {1, 2}
    assert applied[1]["name"] == "create_items"
    backend.close()


# ---------------------------------------------------------------------------
# 2. Backup/restore, integrity, checkpoints, retention, audit, encryption
# ---------------------------------------------------------------------------


def test_store_backup_restore_and_integrity(tmp_path):
    db1 = tmp_path / "primary.db"
    backup_file = tmp_path / "backups" / "snap.db"
    st = Store(str(db1))
    st.ensure_case("case-b1", "Backup Case", org_id="org-1")
    st.set_case_inputs("case-b1", {"plant": "A1"}, 3.0)
    st.save_decision("case-b1", 1, "hash1", "APPROVE", 5000.0, {"answer": "APPROVE", "version": 1})

    integrity = st.verify_integrity()
    assert integrity["ok"] is True
    assert integrity["integrity_check"] == "ok"
    assert integrity["schema_version"] == 5
    assert integrity["tables"]["cases"] == 1

    meta = st.backup(backup_file)
    assert backup_file.is_file()
    assert len(meta["sha256"]) == 64
    assert meta["schema_version"] == 5

    # Restore into a fresh store
    st2 = Store(str(tmp_path / "restored.db"))
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        st2.restore(backup_file, expected_sha256="0" * 64)

    res = st2.restore(backup_file, expected_sha256=meta["sha256"])
    assert res["sha256"] == meta["sha256"]
    assert st2.case_exists("case-b1")
    assert st2.get_case_org("case-b1") == "org-1"
    assert st2.latest_decision("case-b1")["answer"] == "APPROVE"
    st.close()
    st2.close()


def test_workflow_checkpoints_and_resumable_state():
    st = Store(":memory:")
    st.ensure_case("case-wf", org_id="org-wf")
    cp1 = st.save_checkpoint(
        "cp-1",
        "case-wf",
        "intake_pipeline",
        "parse_docs",
        "in_progress",
        {"completed_roles": ["spec"]},
        org_id="org-wf",
    )
    assert cp1["step"] == "parse_docs"

    # Update same checkpoint to next step
    st.save_checkpoint(
        "cp-1",
        "case-wf",
        "intake_pipeline",
        "decide",
        "completed",
        {"completed_roles": ["spec", "alternate"], "version": 1},
        org_id="org-wf",
    )
    loaded = st.get_checkpoint("cp-1", org_id="org-wf")
    assert loaded is not None
    assert loaded["status"] == "completed"
    assert loaded["state"]["version"] == 1
    assert st.get_checkpoint("cp-1", org_id="other-org") is None

    cps = st.list_checkpoints("case-wf", workflow_name="intake_pipeline", org_id="org-wf")
    assert len(cps) == 1
    assert st.delete_checkpoint("cp-1") is True
    assert st.get_checkpoint("cp-1") is None


def test_retention_policy_and_case_deletion():
    st = Store(":memory:")
    st.ensure_case("old-case", org_id="org-ret")
    st.ensure_case("new-case", org_id="org-ret")
    # Backdate old-case created timestamp
    old_ts = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat(timespec="seconds")
    with st._conn() as c:
        st.backend.execute(c, "UPDATE cases SET created=? WHERE id=?", (old_ts, "old-case"))

    doc = ParsedDocument(
        role="spec",
        name="spec.txt",
        sha256="abc123",
        kind="text",
        pages=[Page(number=1, text="hello spec")],
        raw_b64="aGVsbG8=",
    )
    st.add_document("old-case", doc)
    st.set_retention_policy("org-ret", retain_days=30, delete_raw_bytes=True)
    pol = st.get_retention_policy("org-ret")
    assert pol is not None and pol["retain_days"] == 30 and pol["delete_raw_bytes"] is True

    purged = st.purge_expired_cases(org_id="org-ret")
    assert purged["deleted_cases"] == ["old-case"]
    assert purged["scrubbed_raw_docs"] == 1
    assert not st.case_exists("old-case")
    assert st.case_exists("new-case")

    events = st.list_audit_events("old-case", org_id="org-ret")
    assert any(e["action"] == "case.delete" for e in events)


def test_at_rest_symmetric_encryption(tmp_path):
    enc = SymmetricEncryptor("super-secret-key-material")
    ct = enc.encrypt("sensitive vendor quote $12,500")
    assert SymmetricEncryptor.is_encrypted(ct)
    assert "12,500" not in ct
    assert enc.decrypt(ct) == "sensitive vendor quote $12,500"

    # Tampered ciphertext fails authentication
    tampered = ct[:-4] + ("AAAA" if ct[-4:] != "AAAA" else "BBBB")
    with pytest.raises(ValueError, match="authentication failed"):
        enc.decrypt(tampered)

    db_path = tmp_path / "enc.db"
    st = Store(str(db_path), encryption_key="db-key-123")
    st.ensure_case("case-enc", org_id="org-e")
    st.set_case_inputs("case-enc", {"secret_margin": 42}, 3.0)
    st.save_decision("case-enc", 1, "h1", "APPROVE", 100.0, {"answer": "APPROVE", "secret_margin": 42})

    # Raw SQLite column must be encrypted
    raw_conn = sqlite3.connect(str(db_path))
    raw_facts = raw_conn.execute("SELECT facts_json FROM cases WHERE id='case-enc'").fetchone()[0]
    raw_out = raw_conn.execute("SELECT output_json FROM decisions WHERE case_id='case-enc'").fetchone()[0]
    raw_conn.close()
    assert raw_facts.startswith("enc:v1:")
    assert "secret_margin" not in raw_facts
    assert raw_out.startswith("enc:v1:")

    # Store methods transparently decrypt
    facts, target = st.case_inputs("case-enc")
    assert facts == {"secret_margin": 42}
    assert target == 3.0
    assert st.latest_decision("case-enc")["secret_margin"] == 42
    st.close()


# ---------------------------------------------------------------------------
# 3. Security primitives: tokens, API keys, RBAC, rate limiter, CSRF, sandbox
# ---------------------------------------------------------------------------


def test_bearer_tokens_api_keys_rbac_and_tenant_isolation(monkeypatch):
    secret = "test-hmac-secret-0123456789"
    tok = sign_bearer_token(
        "alice",
        "procurement_lead",
        org_id="org-alpha",
        secret=secret,
        ttl_seconds=600,
        allowed_doc_roles=["spec", "alternate"],
        max_page=3,
    )
    p = verify_bearer_token(tok, secret=secret)
    assert p.subject == "alice"
    assert p.role == "procurement_lead"
    assert p.org_id == "org-alpha"
    check_permission(p, "audit")
    enforce_org_access(p, "org-alpha")

    with pytest.raises(TenantIsolationError):
        enforce_org_access(p, "org-beta")

    check_document_access(p, "spec", page=2)
    with pytest.raises(PermissionDeniedError):
        check_document_access(p, "logistics", page=1)
    with pytest.raises(PermissionDeniedError):
        check_document_access(p, "spec", page=4)

    # Tampered & expired tokens fail
    with pytest.raises(AuthError):
        verify_bearer_token(tok[:-2] + "xx", secret=secret)
    expired = sign_bearer_token("alice", "viewer", secret=secret, ttl_seconds=-10)
    with pytest.raises(AuthError, match="expired"):
        verify_bearer_token(expired, secret=secret)

    # API key registry from env
    monkeypatch.setenv("PHAROS_API_KEYS", "k1:org-1:admin:bob,k2:org-2:viewer:carol")
    reg = ApiKeyRegistry.from_env()
    p1 = reg.authenticate("k1")
    p2 = reg.authenticate("k2")
    assert p1 is not None and p1.role == "admin" and p1.org_id == "org-1"
    assert p2 is not None and p2.role == "viewer" and p2.org_id == "org-2"
    assert reg.authenticate("wrong") is None


def test_rate_limiter_quotas_csrf_and_sandbox(monkeypatch):
    limiter = TokenBucketRateLimiter(rate_per_sec=1.0, capacity=2.0)
    assert limiter.allow("org-1", now=100.0).allowed is True
    assert limiter.allow("org-1", now=100.0).allowed is True
    blocked = limiter.allow("org-1", now=100.0)
    assert blocked.allowed is False
    assert blocked.retry_after_sec >= 0.9
    assert limiter.allow("org-1", now=102.0).allowed is True

    quotas = OrgQuotaTracker({"cases": 2})
    assert quotas.consume("org-1", "cases") == 1
    assert quotas.consume("org-1", "cases") == 2
    with pytest.raises(QuotaExceededError):
        quotas.consume("org-1", "cases")

    csrf = CSRFProtector("csrf-secret")
    token = csrf.generate_token("sess-1")
    csrf.verify_token(token, token)
    with pytest.raises(CSRFError):
        csrf.verify_token(token, "wrong")
    with pytest.raises(CSRFError):
        csrf.verify_token(None, token)

    monkeypatch.setenv("PHAROS_CORS_ORIGINS", "https://app.example.com, https://admin.example.com")
    assert cors_origins_from_env() == ["https://app.example.com", "https://admin.example.com"]

    # Sandboxed document parsing
    doc_in = DocumentInput(role="spec", text="Rated flow 120 gpm\nMax pressure 150 psi", name="spec.txt")
    parsed = parse_document_sandboxed(doc_in, limits=SandboxLimits(timeout_seconds=15.0, max_bytes=1024 * 1024))
    assert parsed.name == "spec.txt"
    assert len(parsed.pages) == 1
    assert "120 gpm" in parsed.pages[0].text

    with pytest.raises(SandboxError, match="byte limit"):
        parse_document_sandboxed(doc_in, limits=SandboxLimits(max_bytes=5))


# ---------------------------------------------------------------------------
# 4. API integration: auth, RBAC, tenant isolation, health/metrics, audit, CSRF
# ---------------------------------------------------------------------------


def test_api_security_metrics_health_and_audit(tmp_path, monkeypatch):
    core.set_default_store(Store(str(tmp_path / "api_sec.db")))
    secret = "api-test-secret"
    reg = ApiKeyRegistry()
    reg.register("key-viewer-a", subject="v-a", role="viewer", org_id="org-a", max_page=1)
    reg.register("key-eng-a", subject="e-a", role="engineer", org_id="org-a")
    reg.register("key-lead-a", subject="l-a", role="procurement_lead", org_id="org-a")
    reg.register("key-lead-b", subject="l-b", role="procurement_lead", org_id="org-b")

    ctx = SecurityContext(
        auth_required=True,
        token_secret=secret,
        api_keys=reg,
        rate_limiter=TokenBucketRateLimiter(rate_per_sec=100.0, capacity=100.0),
        rate_limit_enabled=True,
        csrf_enabled=False,
    )
    api.configure_security(ctx)
    try:
        client = TestClient(api.app)

        # Health & metrics work and include security headers
        ready = client.get("/api/health/ready")
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"
        for hk, hv in SECURITY_HEADERS.items():
            assert ready.headers[hk] == hv

        # Unauthenticated request blocked when auth_required=True
        unauth = client.get("/api/cases")
        assert unauth.status_code == 401

        sample_id = client.get("/api/samples").json()[0]["id"]

        # Viewer cannot decide (403)
        viewer_decide = client.post(
            "/api/cases/from-sample",
            data={"sample_id": sample_id, "case_id": "case-org-a"},
            headers={"X-API-Key": "key-viewer-a"},
        )
        assert viewer_decide.status_code == 403

        # Engineer in org-a creates case
        eng_decide = client.post(
            "/api/cases/from-sample",
            data={"sample_id": sample_id, "case_id": "case-org-a"},
            headers={"X-API-Key": "key-eng-a"},
        )
        assert eng_decide.status_code == 200

        # Org-b lead cannot read org-a case (403) and cannot see it in list
        cross_read = client.get("/api/cases/case-org-a", headers={"X-API-Key": "key-lead-b"})
        assert cross_read.status_code == 403
        list_b = client.get("/api/cases", headers={"X-API-Key": "key-lead-b"})
        assert list_b.status_code == 200
        assert [c["id"] for c in list_b.json()] == []

        # Engineer lacks audit permission (403), procurement_lead in org-a succeeds
        eng_audit = client.get("/api/cases/case-org-a/audit", headers={"X-API-Key": "key-eng-a"})
        assert eng_audit.status_code == 403
        lead_audit = client.get("/api/cases/case-org-a/audit", headers={"X-API-Key": "key-lead-a"})
        assert lead_audit.status_code == 200
        events = lead_audit.json()["events"]
        assert any(e["action"] == "case.from_sample" for e in events)
        assert any(e["action"] == "case.access_denied" and e["outcome"] == "denied" for e in events)

        # Page-level access control (max_page=1 for viewer-a)
        case_data = client.get("/api/cases/case-org-a", headers={"X-API-Key": "key-lead-a"}).json()
        sha = case_data["document_revisions"][0]["sha256"]
        p1 = client.get(f"/api/cases/case-org-a/page?sha={sha}&page=1", headers={"X-API-Key": "key-viewer-a"})
        assert p1.status_code == 200
        p2 = client.get(f"/api/cases/case-org-a/page?sha={sha}&page=2", headers={"X-API-Key": "key-viewer-a"})
        assert p2.status_code == 403

        # Bearer token auth also works
        bearer = sign_bearer_token("lead-token", "procurement_lead", org_id="org-a", secret=secret)
        tok_read = client.get("/api/cases/case-org-a", headers={"Authorization": f"Bearer {bearer}"})
        assert tok_read.status_code == 200

        # Metrics endpoint (JSON & Prometheus)
        m_json = client.get("/api/metrics")
        assert m_json.status_code == 200
        assert m_json.json()["requests_total"] >= 1
        m_prom = client.get("/api/metrics?format=prometheus")
        assert m_prom.status_code == 200
        assert "pharos_http_requests_total" in m_prom.text
    finally:
        api.configure_security(SecurityContext.from_env())
        core.set_default_store(None)


def test_api_rate_limit_and_csrf_middleware(tmp_path):
    core.set_default_store(Store(str(tmp_path / "api_rl.db")))
    csrf = CSRFProtector("csrf-secret-key")
    ctx = SecurityContext(
        auth_required=False,
        rate_limiter=TokenBucketRateLimiter(rate_per_sec=0.01, capacity=2.0),
        rate_limit_enabled=True,
        csrf_enabled=True,
        csrf=csrf,
    )
    api.configure_security(ctx)
    try:
        client = TestClient(api.app)

        # POST without CSRF token fails with 403
        r_csrf = client.post("/api/cases/c1/clarifications", json={"question": "q?", "party": "Vendor", "sent": True})
        assert r_csrf.status_code == 403

        # POST with valid double-submit CSRF token passes middleware (404 because case c1 doesn't exist)
        tok = csrf.generate_token("s1")
        client.cookies.set("pharos_csrf", tok)
        r_ok = client.post(
            "/api/cases/c1/clarifications",
            json={"question": "q?", "party": "Vendor", "sent": True},
            headers={"X-CSRF-Token": tok},
        )
        assert r_ok.status_code == 404

        # Third API call exceeds capacity=2 -> 429
        r_rl = client.get("/api/cases")
        assert r_rl.status_code == 429
        assert "Retry-After" in r_rl.headers
    finally:
        api.configure_security(SecurityContext.from_env())
        core.set_default_store(None)
