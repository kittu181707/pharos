"""Pluggable persistence: immutable document revisions, versioned decisions, checkpoints, retention, and audit log."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from .ingest import ParsedDocument, european_numbers
from .security import SymmetricEncryptor
from .storage_backend import (
    Migration,
    SchemaMigrator,
    StorageBackend,
    create_backend,
    upsert_sql,
    utc_now_iso,
)

SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS cases (
  id TEXT PRIMARY KEY,
  created TEXT NOT NULL,
  title TEXT,
  facts_json TEXT,
  target REAL
);
CREATE TABLE IF NOT EXISTS documents (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id TEXT NOT NULL,
  role TEXT NOT NULL,
  name TEXT NOT NULL,
  revision TEXT,
  sha256 TEXT NOT NULL,
  created TEXT NOT NULL,
  doc_json TEXT NOT NULL,
  raw_b64 TEXT
);
CREATE INDEX IF NOT EXISTS idx_documents_case ON documents(case_id, role, seq);
CREATE TABLE IF NOT EXISTS clarifications (
  case_id TEXT NOT NULL,
  qkey TEXT NOT NULL,
  question TEXT NOT NULL,
  party TEXT NOT NULL,
  sent INTEGER NOT NULL DEFAULT 0,
  updated TEXT NOT NULL,
  PRIMARY KEY (case_id, qkey)
);
CREATE TABLE IF NOT EXISTS decisions (
  case_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  created TEXT NOT NULL,
  inputs_hash TEXT NOT NULL,
  answer TEXT NOT NULL,
  max_recoverable REAL,
  output_json TEXT NOT NULL,
  PRIMARY KEY (case_id, version)
);
"""

SCHEMA_V3_CHECKPOINTS = """
CREATE TABLE IF NOT EXISTS workflow_checkpoints (
  checkpoint_id TEXT PRIMARY KEY,
  case_id TEXT NOT NULL,
  workflow_name TEXT NOT NULL,
  step TEXT NOT NULL,
  status TEXT NOT NULL,
  state_json TEXT NOT NULL,
  org_id TEXT NOT NULL DEFAULT 'default',
  created TEXT NOT NULL,
  updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_case ON workflow_checkpoints(case_id, workflow_name, updated);
"""

SCHEMA_V4_AUDIT = """
CREATE TABLE IF NOT EXISTS audit_events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL,
  timestamp TEXT NOT NULL,
  org_id TEXT NOT NULL DEFAULT 'default',
  actor TEXT NOT NULL,
  role TEXT NOT NULL,
  action TEXT NOT NULL,
  resource_type TEXT NOT NULL,
  resource_id TEXT NOT NULL,
  case_id TEXT,
  outcome TEXT NOT NULL,
  details_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_case ON audit_events(case_id, seq);
CREATE INDEX IF NOT EXISTS idx_audit_org ON audit_events(org_id, seq);
"""

SCHEMA_V5_RETENTION = """
CREATE TABLE IF NOT EXISTS retention_policies (
  org_id TEXT PRIMARY KEY,
  retain_days INTEGER NOT NULL,
  delete_raw_bytes INTEGER NOT NULL DEFAULT 0,
  updated TEXT NOT NULL
);
"""


def _migrate_v2_org_id(backend: StorageBackend, conn: Any) -> None:
    if not backend.column_exists(conn, "cases", "org_id"):
        backend.execute(conn, "ALTER TABLE cases ADD COLUMN org_id TEXT NOT NULL DEFAULT 'default'")
    backend.execute_ddl(conn, "CREATE INDEX IF NOT EXISTS idx_cases_org ON cases(org_id);")


MIGRATIONS: list[Migration] = [
    Migration(version=1, name="initial_core_tables", sql=SCHEMA_V1),
    Migration(version=2, name="add_case_org_id", fn=_migrate_v2_org_id),
    Migration(version=3, name="workflow_checkpoints", sql=SCHEMA_V3_CHECKPOINTS),
    Migration(version=4, name="audit_events", sql=SCHEMA_V4_AUDIT),
    Migration(version=5, name="retention_policies", sql=SCHEMA_V5_RETENTION),
]


def _now() -> str:
    return utc_now_iso()


class Store:
    def __init__(
        self,
        path: Optional[str] = None,
        *,
        database_url: Optional[str] = None,
        encryption_key: Optional[bytes | str] = None,
        pool_size: int = 5,
        backend: Optional[StorageBackend] = None,
    ) -> None:
        self.backend = backend or create_backend(database_url or path, pool_size=pool_size)
        self.path = self.backend.config.sqlite_path or self.backend.config.url
        key = encryption_key if encryption_key is not None else os.environ.get("PHAROS_ENCRYPTION_KEY")
        self._encryptor: Optional[SymmetricEncryptor] = SymmetricEncryptor(key) if key else None
        self.migrator = SchemaMigrator(self.backend, MIGRATIONS)
        self.migrator.migrate()

    def _enc(self, value: Optional[str]) -> Optional[str]:
        if value is None or self._encryptor is None:
            return value
        return self._encryptor.encrypt(value)

    def _dec(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if self._encryptor is None:
            if SymmetricEncryptor.is_encrypted(value):
                raise ValueError("Encrypted record encountered but no encryption key is configured.")
            return value
        return self._encryptor.decrypt(value)

    @contextmanager
    def _conn(self) -> Iterator[Any]:
        with self.backend.connection() as conn:
            yield conn

    @contextmanager
    def transaction(self, *, write: bool = True) -> Iterator[None]:
        """Group store operations on one connection, including across app processes."""
        with self.backend.transaction(write=write):
            yield

    def close(self) -> None:
        self.backend.close()

    # ------------------------------------------------------------------ cases
    def ensure_case(self, case_id: str, title: Optional[str] = None, *, org_id: str = "default") -> None:
        with self._conn() as c:
            if self.backend.fetchone(c, "SELECT 1 AS ok FROM cases WHERE id=?", (case_id,)) is None:
                self.backend.execute(
                    c,
                    "INSERT INTO cases(id, created, title, org_id) VALUES (?,?,?,?)",
                    (case_id, _now(), title, org_id),
                )

    def case_exists(self, case_id: str) -> bool:
        with self._conn() as c:
            return self.backend.fetchone(c, "SELECT 1 AS ok FROM cases WHERE id=?", (case_id,)) is not None

    def get_case_org(self, case_id: str) -> Optional[str]:
        with self._conn() as c:
            row = self.backend.fetchone(c, "SELECT org_id FROM cases WHERE id=?", (case_id,))
        return str(row["org_id"]) if row else None

    def set_case_org(self, case_id: str, org_id: str) -> None:
        with self._conn() as c:
            self.backend.execute(c, "UPDATE cases SET org_id=? WHERE id=?", (org_id, case_id))

    def set_case_inputs(self, case_id: str, facts: Optional[dict[str, Any]], target: Optional[float]) -> None:
        with self._conn() as c:
            row = self.backend.fetchone(c, "SELECT facts_json, target FROM cases WHERE id=?", (case_id,))
            raw_facts = self._dec(row["facts_json"]) if row and row["facts_json"] else None
            cur_facts = json.loads(raw_facts) if raw_facts else {}
            if facts:
                cur_facts.update(facts)
            cur_target = target if target is not None else (row["target"] if row else None)
            encoded_facts = self._enc(json.dumps(cur_facts, sort_keys=True))
            self.backend.execute(
                c,
                "UPDATE cases SET facts_json=?, target=? WHERE id=?",
                (encoded_facts, cur_target, case_id),
            )

    def case_inputs(self, case_id: str) -> tuple[dict[str, Any], Optional[float]]:
        with self._conn() as c:
            row = self.backend.fetchone(c, "SELECT facts_json, target FROM cases WHERE id=?", (case_id,))
        if not row:
            return {}, None
        raw_facts = self._dec(row["facts_json"]) if row["facts_json"] else None
        return (json.loads(raw_facts) if raw_facts else {}), row["target"]

    def list_cases(self, *, org_id: Optional[str] = None) -> list[dict[str, Any]]:
        where = "WHERE c.org_id=? " if org_id is not None else ""
        params: tuple[Any, ...] = (org_id,) if org_id is not None else ()
        if self.backend.dialect == "sqlite":
            order = (
                "ORDER BY (SELECT MAX(rowid) FROM decisions d WHERE d.case_id=c.id) DESC,"
                " c.created DESC, c.rowid DESC"
            )
        else:
            order = (
                "ORDER BY (SELECT MAX(created) FROM decisions d WHERE d.case_id=c.id) DESC NULLS LAST,"
                " c.created DESC"
            )
        sql = (
            "SELECT c.id, c.created, c.title, c.target, c.org_id, "
            "(SELECT MAX(version) FROM decisions d WHERE d.case_id=c.id) AS version, "
            "(SELECT answer FROM decisions d WHERE d.case_id=c.id ORDER BY version DESC LIMIT 1) AS answer "
            f"FROM cases c {where}{order}"
        )
        with self._conn() as c:
            return self.backend.fetchall(c, sql, params)

    # -------------------------------------------------------------- documents
    def active_documents(self, case_id: str) -> dict[str, ParsedDocument]:
        with self._conn() as c:
            rows = self.backend.fetchall(
                c,
                "SELECT d.role, d.doc_json FROM documents d JOIN "
                "(SELECT role, MAX(seq) AS m FROM documents WHERE case_id=? GROUP BY role) x "
                "ON d.role=x.role AND d.seq=x.m WHERE d.case_id=?",
                (case_id, case_id),
            )
        documents = {}
        for row in rows:
            doc_json = self._dec(row["doc_json"]) or ""
            doc = ParsedDocument.model_validate_json(doc_json)
            if any(page.raw_text is not None for page in doc.pages):
                # Earlier records store normalized text but excluded the quote map.
                # Rebuild it from the native transcription of the same immutable bytes.
                pages = [
                    page.model_copy(update={"text": page.raw_text or page.text, "raw_text": None})
                    for page in doc.pages
                ]
                doc = european_numbers(doc.model_copy(update={"pages": pages}))
            documents[row["role"]] = doc
        return documents

    @staticmethod
    def storage_role(doc: ParsedDocument) -> str:
        return f"library:{doc.name}" if doc.role == "library" else doc.role

    def add_document(self, case_id: str, doc: ParsedDocument) -> bool:
        """Insert a new immutable revision unless it is identical to the active one. True if new."""
        active = self.active_documents(case_id).get(self.storage_role(doc))
        if (
            active is not None
            and active.sha256 == doc.sha256
            and active.effective_revision == doc.effective_revision
            and active.name == doc.name
            and (not any(p.ruled_tables for p in doc.pages) or any(p.ruled_tables for p in active.pages))
            and (
                [p.ocr_text for p in active.pages] == [p.ocr_text for p in doc.pages]
                or not any(p.ocr_text for p in doc.pages)
            )
        ):
            return False
        with self._conn() as c:
            self.backend.execute(
                c,
                "INSERT INTO documents(case_id, role, name, revision, sha256, created, doc_json, raw_b64) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    case_id,
                    self.storage_role(doc),
                    doc.name,
                    doc.effective_revision,
                    doc.sha256,
                    _now(),
                    self._enc(doc.model_dump_json()),
                    self._enc(doc.raw_b64),
                ),
            )
        return True

    def document_revisions(self, case_id: str) -> list[dict[str, Any]]:
        with self._conn() as c:
            return self.backend.fetchall(
                c,
                "SELECT seq, role, name, revision, sha256, created FROM documents WHERE case_id=? ORDER BY seq",
                (case_id,),
            )

    def get_page(self, case_id: str, sha256: str, page: int) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            row = self.backend.fetchone(
                c,
                "SELECT doc_json FROM documents WHERE case_id=? AND sha256=? ORDER BY seq DESC LIMIT 1",
                (case_id, sha256),
            )
        if not row:
            return None
        doc_json = self._dec(row["doc_json"]) or ""
        doc = ParsedDocument.model_validate_json(doc_json)
        for p in doc.pages:
            if p.number == page:
                from .extract import ocr_review_candidates

                return {
                    "document": doc.name,
                    "role": doc.role,
                    "page": p.number,
                    "status": p.status,
                    "reason": p.reason,
                    "text": p.raw_text or p.text,
                    "ocr_text": p.ocr_text,
                    "ocr_review_candidates": ocr_review_candidates(doc, page) if p.ocr_text else [],
                }
        return None

    # ---------------------------------------------------------- clarifications
    @staticmethod
    def question_key(question: str) -> str:
        return hashlib.sha1(question.strip().encode("utf-8")).hexdigest()[:16]  # noqa: S324 - not security relevant

    def set_clarification(self, case_id: str, question: str, party: str, sent: bool) -> dict[str, Any]:
        key = self.question_key(question)
        sql = upsert_sql(
            "clarifications",
            ["case_id", "qkey", "question", "party", "sent", "updated"],
            ["case_id", "qkey"],
            ["sent", "updated"],
            dialect=self.backend.dialect,
        )
        with self._conn() as c:
            self.backend.execute(c, sql, (case_id, key, question, party, 1 if sent else 0, _now()))
        return {"qkey": key, "question": question, "party": party, "sent": sent}

    def clarification_state(self, case_id: str) -> dict[str, bool]:
        with self._conn() as c:
            rows = self.backend.fetchall(c, "SELECT qkey, sent FROM clarifications WHERE case_id=?", (case_id,))
        return {r["qkey"]: bool(r["sent"]) for r in rows}

    # -------------------------------------------------------------- decisions
    def latest_decision(self, case_id: str) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            row = self.backend.fetchone(
                c,
                "SELECT output_json FROM decisions WHERE case_id=? ORDER BY version DESC LIMIT 1",
                (case_id,),
            )
        if not row:
            return None
        return json.loads(self._dec(row["output_json"]) or "{}")

    def get_decision(self, case_id: str, version: int) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            row = self.backend.fetchone(
                c,
                "SELECT output_json FROM decisions WHERE case_id=? AND version=?",
                (case_id, version),
            )
        if not row:
            return None
        return json.loads(self._dec(row["output_json"]) or "{}")

    def save_decision(
        self,
        case_id: str,
        version: int,
        inputs_hash: str,
        answer: str,
        max_rec: Optional[float],
        output: dict[str, Any],
    ) -> None:
        with self._conn() as c:
            self.backend.execute(
                c,
                "INSERT INTO decisions(case_id, version, created, inputs_hash, answer, max_recoverable, output_json) "
                "VALUES (?,?,?,?,?,?,?)",
                (case_id, version, _now(), inputs_hash, answer, max_rec, self._enc(json.dumps(output))),
            )

    def history(self, case_id: str) -> list[dict[str, Any]]:
        with self._conn() as c:
            return self.backend.fetchall(
                c,
                "SELECT version, created, answer, max_recoverable, inputs_hash FROM decisions "
                "WHERE case_id=? ORDER BY version",
                (case_id,),
            )

    # --------------------------------------------------- workflow checkpoints
    def save_checkpoint(
        self,
        checkpoint_id: str,
        case_id: str,
        workflow_name: str,
        step: str,
        status: str,
        state: dict[str, Any],
        *,
        org_id: str = "default",
    ) -> dict[str, Any]:
        now = _now()
        encoded = self._enc(json.dumps(state, sort_keys=True)) or "{}"
        sql = upsert_sql(
            "workflow_checkpoints",
            ["checkpoint_id", "case_id", "workflow_name", "step", "status", "state_json", "org_id", "created", "updated"],
            ["checkpoint_id"],
            ["step", "status", "state_json", "updated"],
            dialect=self.backend.dialect,
        )
        with self._conn() as c:
            self.backend.execute(
                c,
                sql,
                (checkpoint_id, case_id, workflow_name, step, status, encoded, org_id, now, now),
            )
        return {
            "checkpoint_id": checkpoint_id,
            "case_id": case_id,
            "workflow_name": workflow_name,
            "step": step,
            "status": status,
            "state": state,
            "org_id": org_id,
            "updated": now,
        }

    def get_checkpoint(self, checkpoint_id: str, *, org_id: Optional[str] = None) -> Optional[dict[str, Any]]:
        sql = "SELECT * FROM workflow_checkpoints WHERE checkpoint_id=?"
        params: list[Any] = [checkpoint_id]
        if org_id is not None:
            sql += " AND org_id=?"
            params.append(org_id)
        with self._conn() as c:
            row = self.backend.fetchone(c, sql, params)
        if not row:
            return None
        row["state"] = json.loads(self._dec(row.pop("state_json")) or "{}")
        return row

    def list_checkpoints(
        self,
        case_id: str,
        *,
        workflow_name: Optional[str] = None,
        org_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM workflow_checkpoints WHERE case_id=?"
        params: list[Any] = [case_id]
        if workflow_name is not None:
            sql += " AND workflow_name=?"
            params.append(workflow_name)
        if org_id is not None:
            sql += " AND org_id=?"
            params.append(org_id)
        sql += " ORDER BY updated DESC"
        with self._conn() as c:
            rows = self.backend.fetchall(c, sql, params)
        for row in rows:
            row["state"] = json.loads(self._dec(row.pop("state_json")) or "{}")
        return rows

    def delete_checkpoint(self, checkpoint_id: str) -> bool:
        with self._conn() as c:
            cur = self.backend.execute(
                c, "DELETE FROM workflow_checkpoints WHERE checkpoint_id=?", (checkpoint_id,)
            )
            return getattr(cur, "rowcount", 0) > 0

    # ------------------------------------------------------------ audit log
    def record_audit_event(
        self,
        action: str,
        resource_type: str,
        resource_id: str,
        *,
        actor: str = "system",
        role: str = "system",
        org_id: str = "default",
        case_id: Optional[str] = None,
        outcome: str = "success",
        details: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        event_id = f"evt_{secrets.token_hex(8)}"
        ts = _now()
        details_obj = details or {}
        with self._conn() as c:
            self.backend.execute(
                c,
                "INSERT INTO audit_events(event_id, timestamp, org_id, actor, role, action, "
                "resource_type, resource_id, case_id, outcome, details_json) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    event_id,
                    ts,
                    org_id,
                    actor,
                    role,
                    action,
                    resource_type,
                    resource_id,
                    case_id,
                    outcome,
                    json.dumps(details_obj, sort_keys=True),
                ),
            )
        return {
            "event_id": event_id,
            "timestamp": ts,
            "org_id": org_id,
            "actor": actor,
            "role": role,
            "action": action,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "case_id": case_id,
            "outcome": outcome,
            "details": details_obj,
        }

    def list_audit_events(
        self,
        case_id: Optional[str] = None,
        *,
        org_id: Optional[str] = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if case_id is not None:
            clauses.append("case_id=?")
            params.append(case_id)
        if org_id is not None:
            clauses.append("org_id=?")
            params.append(org_id)
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        params.append(max(1, int(limit)))
        with self._conn() as c:
            rows = self.backend.fetchall(
                c,
                f"SELECT event_id, timestamp, org_id, actor, role, action, resource_type, "
                f"resource_id, case_id, outcome, details_json FROM audit_events {where}"
                "ORDER BY seq DESC LIMIT ?",
                params,
            )
        for row in rows:
            row["details"] = json.loads(row.pop("details_json") or "{}")
        return rows

    # --------------------------------------------------- retention & deletion
    def set_retention_policy(
        self,
        org_id: str,
        retain_days: int,
        *,
        delete_raw_bytes: bool = False,
    ) -> dict[str, Any]:
        if retain_days < 0:
            raise ValueError("retain_days must be non-negative.")
        now = _now()
        sql = upsert_sql(
            "retention_policies",
            ["org_id", "retain_days", "delete_raw_bytes", "updated"],
            ["org_id"],
            ["retain_days", "delete_raw_bytes", "updated"],
            dialect=self.backend.dialect,
        )
        with self._conn() as c:
            self.backend.execute(c, sql, (org_id, retain_days, 1 if delete_raw_bytes else 0, now))
        return {
            "org_id": org_id,
            "retain_days": retain_days,
            "delete_raw_bytes": delete_raw_bytes,
            "updated": now,
        }

    def get_retention_policy(self, org_id: str) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            row = self.backend.fetchone(
                c, "SELECT org_id, retain_days, delete_raw_bytes, updated FROM retention_policies WHERE org_id=?",
                (org_id,),
            )
        if not row:
            return None
        row["delete_raw_bytes"] = bool(row["delete_raw_bytes"])
        return row

    def delete_case(self, case_id: str, *, org_id: Optional[str] = None, actor: str = "system") -> bool:
        with self.transaction(write=True):
            with self._conn() as c:
                row = self.backend.fetchone(c, "SELECT org_id FROM cases WHERE id=?", (case_id,))
                if row is None:
                    return False
                case_org = str(row["org_id"])
                if org_id is not None and case_org != org_id:
                    return False
                for tbl in ("documents", "clarifications", "decisions", "workflow_checkpoints"):
                    self.backend.execute(c, f"DELETE FROM {tbl} WHERE case_id=?", (case_id,))
                self.backend.execute(c, "DELETE FROM cases WHERE id=?", (case_id,))
        self.record_audit_event(
            "case.delete",
            "case",
            case_id,
            actor=actor,
            org_id=case_org,
            case_id=case_id,
        )
        return True

    def purge_expired_cases(
        self,
        *,
        org_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        ref_now = now or datetime.now(timezone.utc)
        with self._conn() as c:
            if org_id is not None:
                policies = self.backend.fetchall(
                    c, "SELECT org_id, retain_days, delete_raw_bytes FROM retention_policies WHERE org_id=?", (org_id,)
                )
            else:
                policies = self.backend.fetchall(
                    c, "SELECT org_id, retain_days, delete_raw_bytes FROM retention_policies"
                )

        deleted_cases: list[str] = []
        scrubbed_raw_docs = 0
        for pol in policies:
            p_org = str(pol["org_id"])
            cutoff = (ref_now - timedelta(days=int(pol["retain_days"]))).isoformat(timespec="seconds")
            with self._conn() as c:
                expired = self.backend.fetchall(
                    c, "SELECT id FROM cases WHERE org_id=? AND created < ?", (p_org, cutoff)
                )
            for row in expired:
                cid = str(row["id"])
                if bool(pol["delete_raw_bytes"]):
                    with self._conn() as c:
                        cur = self.backend.execute(
                            c, "UPDATE documents SET raw_b64=NULL WHERE case_id=? AND raw_b64 IS NOT NULL", (cid,)
                        )
                        scrubbed_raw_docs += max(0, getattr(cur, "rowcount", 0))
                if self.delete_case(cid, org_id=p_org, actor="retention-policy"):
                    deleted_cases.append(cid)
        return {"deleted_cases": deleted_cases, "scrubbed_raw_docs": scrubbed_raw_docs}

    # ------------------------------------------ atomic backup / restore / verify
    def backup(self, dest_path: str | Path) -> dict[str, Any]:
        """Atomically back up the SQLite database to `dest_path` and return checksum metadata."""
        if self.backend.dialect != "sqlite":
            raise NotImplementedError("File backup is only supported for the SQLite backend.")
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.{secrets.token_hex(6)}.tmp")
        try:
            with self._conn() as src_conn:
                dst_conn = sqlite3.connect(str(tmp))
                try:
                    src_conn.backup(dst_conn)
                    dst_conn.commit()
                finally:
                    dst_conn.close()
            digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
            size_bytes = tmp.stat().st_size
            os.replace(tmp, dest)
        except BaseException:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            raise
        return {
            "path": str(dest),
            "sha256": digest,
            "size_bytes": size_bytes,
            "schema_version": self.migrator.current_version(),
        }

    def restore(self, src_path: str | Path, *, expected_sha256: Optional[str] = None) -> dict[str, Any]:
        """Verify backup integrity/checksum and atomically restore into the active database."""
        if self.backend.dialect != "sqlite":
            raise NotImplementedError("File restore is only supported for the SQLite backend.")
        src = Path(src_path)
        if not src.is_file():
            raise FileNotFoundError(f"Backup file not found: {src}")
        actual_sha = hashlib.sha256(src.read_bytes()).hexdigest()
        if expected_sha256 is not None and actual_sha != expected_sha256:
            raise ValueError(f"Backup SHA-256 mismatch: expected {expected_sha256}, got {actual_sha}.")

        src_conn = sqlite3.connect(str(src))
        try:
            chk = src_conn.execute("PRAGMA integrity_check").fetchone()
            if not chk or chk[0] != "ok":
                raise ValueError(f"Backup failed integrity check: {chk[0] if chk else 'unknown'}")
            with self._conn() as dst_conn:
                src_conn.backup(dst_conn)
                dst_conn.commit()
        finally:
            src_conn.close()

        self.migrator.migrate()
        return {
            "restored_from": str(src),
            "sha256": actual_sha,
            "schema_version": self.migrator.current_version(),
        }

    def verify_integrity(self) -> dict[str, Any]:
        """Run database integrity checks and return schema/table health summary."""
        with self._conn() as c:
            if self.backend.dialect == "sqlite":
                row = self.backend.fetchone(c, "PRAGMA integrity_check")
                integrity = str(next(iter(row.values()))) if row else "unknown"
            else:
                self.backend.fetchone(c, "SELECT 1 AS ok")
                integrity = "ok"

            counts: dict[str, int] = {}
            for tbl in ("cases", "documents", "clarifications", "decisions", "workflow_checkpoints", "audit_events"):
                r = self.backend.fetchone(c, f"SELECT COUNT(*) AS cnt FROM {tbl}")
                counts[tbl] = int(r["cnt"]) if r else 0

        version = self.migrator.current_version()
        return {
            "ok": integrity == "ok",
            "integrity_check": integrity,
            "dialect": self.backend.dialect,
            "schema_version": version,
            "tables": counts,
        }
