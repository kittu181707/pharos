"""SQLite persistence: immutable document revisions and versioned decisions."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from .ingest import ParsedDocument, european_numbers

class AmbiguousEvidenceSource(ValueError):
    """An evidence digest identifies more than one document identity."""


@dataclass(frozen=True)
class PageSource:
    document: str
    role: str
    revision: str | None


SCHEMA_VERSION = 3

SCHEMA = """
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


JOB_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  request_json TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('queued', 'leased', 'succeeded', 'failed')),
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL,
  ready_at REAL NOT NULL,
  owner TEXT,
  lease_until REAL,
  checkpoint_json TEXT,
  result_json TEXT,
  last_error TEXT,
  UNIQUE(kind, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_jobs_claim ON jobs(kind, state, ready_at, lease_until, id);
"""
JOB_COLUMNS = {"id", "kind", "idempotency_key", "request_json", "state", "attempts", "max_attempts",
               "ready_at", "owner", "lease_until", "checkpoint_json", "result_json", "last_error"}


RECOVERY_RECEIPT_SCHEMA = """
CREATE TABLE IF NOT EXISTS recovery_receipts (
  case_id TEXT NOT NULL,
  key_hash TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  response_json TEXT NOT NULL,
  PRIMARY KEY (case_id, key_hash)
)
"""
RECOVERY_RECEIPT_COLUMNS = {"case_id", "key_hash", "request_hash", "response_json"}
MAX_RECOVERY_RECEIPTS = 256
MAX_RECOVERY_RECEIPT_BYTES = 1_048_576


class RecoveryReceiptLimit(ValueError):
    pass


SCHEMA_COLUMNS = {
    "cases": {"id", "created", "title", "facts_json", "target"},
    "documents": {"case_id", "seq", "role", "sha256", "revision", "name", "created", "doc_json", "raw_b64"},
    "clarifications": {"case_id", "qkey", "question", "party", "sent", "updated"},
    "decisions": {"case_id", "version", "created", "inputs_hash", "answer", "max_recoverable", "output_json"},
}


def verify_structure(conn: sqlite3.Connection, version: int = SCHEMA_VERSION) -> None:
    columns_by_table = {**SCHEMA_COLUMNS, "jobs": JOB_COLUMNS} if version >= 2 else SCHEMA_COLUMNS
    if version >= 3:
        columns_by_table["recovery_receipts"] = RECOVERY_RECEIPT_COLUMNS
    for table, required in columns_by_table.items():
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if not required <= columns:
            raise ValueError(f"Missing Pharos tables or columns: {table}.")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or os.environ.get("PHAROS_DB") or str(Path("data") / "pharos.db")
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._transaction = threading.local()
        self._mem: Optional[sqlite3.Connection] = None
        with self.transaction():
            with self._conn() as c:
                version = c.execute("PRAGMA user_version").fetchone()[0]
                if version > SCHEMA_VERSION:
                    raise ValueError(f"Database schema {version} is newer than supported version {SCHEMA_VERSION}.")
                if version < 0:
                    raise ValueError(f"Invalid database schema version {version}.")
                if version == 0:
                    for statement in SCHEMA.split(";"):
                        if statement.strip():
                            c.execute(statement)
                if version < 2:
                    verify_structure(c, version=1)
                    for statement in JOB_SCHEMA.split(";"):
                        if statement.strip():
                            c.execute(statement)
                if version < 3:
                    verify_structure(c, version=2)
                    c.execute(RECOVERY_RECEIPT_SCHEMA)
                verify_structure(c)
                if version < SCHEMA_VERSION:
                    c.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        active = getattr(self._transaction, "connection", None)
        if active is not None:
            yield active
            return
        with self._lock:
            if self.path == ":memory:":
                if self._mem is None:
                    self._mem = sqlite3.connect(":memory:", check_same_thread=False)
                    self._mem.row_factory = sqlite3.Row
                conn = self._mem
            else:
                conn = sqlite3.connect(self.path, timeout=30)
                conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                if self.path != ":memory:":
                    conn.close()

    @contextmanager
    def transaction(self, *, write: bool = True) -> Iterator[None]:
        """Group store operations on one connection, including across app processes."""
        if getattr(self._transaction, "connection", None) is not None:
            raise RuntimeError("Nested transactions are not supported.")
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            self._transaction.connection = conn
            try:
                yield
            finally:
                del self._transaction.connection

    @contextmanager
    def _write_conn(self) -> Iterator[sqlite3.Connection]:
        """Serialize read-modify-write operations across Store instances."""
        if getattr(self._transaction, "connection", None) is not None:
            with self._conn() as conn:
                yield conn
        else:
            with self.transaction(), self._conn() as conn:
                yield conn

    # ------------------------------------------------------------------ cases
    def ensure_case(self, case_id: str, title: Optional[str] = None) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO cases(id, created, title) VALUES (?,?,?) ON CONFLICT(id) DO NOTHING",
                      (case_id, _now(), title))

    def case_exists(self, case_id: str) -> bool:
        with self._conn() as c:
            return c.execute("SELECT 1 FROM cases WHERE id=?", (case_id,)).fetchone() is not None

    @staticmethod
    def _deletion_fingerprint(c: sqlite3.Connection, case_id: str) -> Optional[str]:
        row = c.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if row is None:
            return None
        queries = (
            "SELECT seq, role, sha256, revision, name FROM documents WHERE case_id=? ORDER BY seq",
            "SELECT version, inputs_hash FROM decisions WHERE case_id=? ORDER BY version",
            "SELECT qkey, question, party, sent, updated FROM clarifications WHERE case_id=? ORDER BY qkey",
            "SELECT key_hash, request_hash FROM recovery_receipts WHERE case_id=? ORDER BY key_hash",
        )
        snapshot = [list(row), *[[list(item) for item in c.execute(q, (case_id,))] for q in queries]]
        return hashlib.sha256(json.dumps(snapshot, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()

    def case_deletion_fingerprint(self, case_id: str) -> Optional[str]:
        with self.transaction(write=False), self._conn() as c:
            return self._deletion_fingerprint(c, case_id)

    def delete_case(self, case_id: str, expected_fingerprint: str) -> str:
        """Delete only the exact case state reviewed by an authorized caller."""
        with self.transaction(write=True), self._conn() as c:
            current = self._deletion_fingerprint(c, case_id)
            if current is None:
                return "not_found"
            if not hmac.compare_digest(current, expected_fingerprint):
                return "stale"
            c.execute("PRAGMA secure_delete=ON")
            c.execute("DELETE FROM recovery_receipts WHERE case_id=?", (case_id,))
            c.execute("DELETE FROM clarifications WHERE case_id=?", (case_id,))
            c.execute("DELETE FROM decisions WHERE case_id=?", (case_id,))
            c.execute("DELETE FROM documents WHERE case_id=?", (case_id,))
            c.execute("DELETE FROM cases WHERE id=?", (case_id,))
            return "deleted"

    def set_case_inputs(self, case_id: str, facts: Optional[dict[str, Any]], target: Optional[float]) -> None:
        with self._write_conn() as c:
            row = c.execute("SELECT facts_json, target FROM cases WHERE id=?", (case_id,)).fetchone()
            cur_facts = json.loads(row["facts_json"]) if row and row["facts_json"] else {}
            if facts:
                cur_facts.update(facts)
            cur_target = target if target is not None else (row["target"] if row else None)
            c.execute(
                "UPDATE cases SET facts_json=?, target=? WHERE id=?",
                (json.dumps(cur_facts, sort_keys=True), cur_target, case_id),
            )

    def case_inputs(self, case_id: str) -> tuple[dict[str, Any], Optional[float]]:
        with self._conn() as c:
            row = c.execute("SELECT facts_json, target FROM cases WHERE id=?", (case_id,)).fetchone()
        if not row:
            return {}, None
        return (json.loads(row["facts_json"]) if row["facts_json"] else {}), row["target"]

    def list_cases(self) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT c.id, c.created, c.title, c.target, "
                "(SELECT MAX(version) FROM decisions d WHERE d.case_id=c.id) AS version, "
                "(SELECT answer FROM decisions d WHERE d.case_id=c.id ORDER BY version DESC LIMIT 1) AS answer "
                "FROM cases c ORDER BY (SELECT MAX(rowid) FROM decisions d WHERE d.case_id=c.id) DESC,"
                " c.created DESC, c.rowid DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    # -------------------------------------------------------------- documents
    def active_documents(self, case_id: str) -> dict[str, ParsedDocument]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT d.role, d.doc_json FROM documents d JOIN "
                "(SELECT role, MAX(seq) AS m FROM documents WHERE case_id=? GROUP BY role) x "
                "ON d.role=x.role AND d.seq=x.m WHERE d.case_id=?",
                (case_id, case_id),
            ).fetchall()
        documents = {}
        for row in rows:
            doc = ParsedDocument.model_validate_json(row["doc_json"])
            if any(page.raw_text is not None for page in doc.pages):
                # Earlier records store normalized text but excluded the quote map.
                # Rebuild it from the native transcription of the same immutable bytes.
                pages = [page.model_copy(update={"text": page.raw_text or page.text, "raw_text": None})
                         for page in doc.pages]
                doc = european_numbers(doc.model_copy(update={"pages": pages}))
            documents[row["role"]] = doc
        return documents

    @staticmethod
    def storage_role(doc: ParsedDocument) -> str:
        return f"library:{doc.name}" if doc.role == "library" else doc.role

    def add_document(self, case_id: str, doc: ParsedDocument) -> bool:
        """Insert a new immutable revision unless it is identical to the active one. True if new."""
        with self._write_conn() as c:
            active = self.active_documents(case_id).get(self.storage_role(doc))
            if (active is not None and active.sha256 == doc.sha256
                    and active.effective_revision == doc.effective_revision and active.name == doc.name
                    and active.parse_generation == doc.parse_generation
                    and (not any(p.ruled_tables for p in doc.pages) or any(p.ruled_tables for p in active.pages))
                    and ([p.ocr_text for p in active.pages] == [p.ocr_text for p in doc.pages]
                         or not any(p.ocr_text for p in doc.pages))):
                return False
            c.execute(
                "INSERT INTO documents(case_id, role, name, revision, sha256, created, doc_json, raw_b64) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (case_id, self.storage_role(doc), doc.name, doc.effective_revision, doc.sha256, _now(), doc.model_dump_json(), doc.raw_b64),
            )
            return True

    def document_revisions(self, case_id: str) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT seq, role, name, revision, sha256, created FROM documents WHERE case_id=? ORDER BY seq", (case_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def get_page(self, case_id: str, sha256: str, page: int, *, source: PageSource | None = None) -> Optional[dict[str, Any]]:
        params: list[str | None] = [case_id, sha256]
        selector = ""
        if source is not None:
            storage_role = f"library:{source.document}" if source.role == "library" else source.role
            selector = " AND role=? AND name=? AND revision IS ?"
            params.extend((storage_role, source.document, source.revision))
        with self._conn() as c:
            rows = c.execute(
                "SELECT doc_json FROM documents WHERE seq IN ("
                "SELECT MAX(seq) FROM documents WHERE case_id=? AND sha256=?" + selector +
                " GROUP BY role, name, revision LIMIT 2)",
                params,
            ).fetchall()
        if not rows:
            return None
        if len(rows) > 1:
            raise AmbiguousEvidenceSource("Multiple documents match this digest. Supply the full citation identity.")
        doc = ParsedDocument.model_validate_json(rows[0]["doc_json"])
        for p in doc.pages:
            if p.number == page:
                from .extract import ocr_review_candidates

                return {"document": doc.name, "role": doc.role, "revision": doc.effective_revision,
                        "page": p.number, "status": p.status, "reason": p.reason,
                        "text": p.raw_text or p.text, "ocr_text": p.ocr_text,
                        "ocr_review_candidates": ocr_review_candidates(doc, page) if p.ocr_text else []}
        return None

    # ---------------------------------------------------------- clarifications
    @staticmethod
    def question_key(question: str) -> str:
        import hashlib

        return hashlib.sha1(question.strip().encode("utf-8")).hexdigest()[:16]  # noqa: S324 - not security relevant

    def set_clarification(self, case_id: str, question: str, party: str, sent: bool) -> dict[str, Any]:
        key = self.question_key(question)
        with self._conn() as c:
            c.execute(
                "INSERT INTO clarifications(case_id, qkey, question, party, sent, updated) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(case_id, qkey) DO UPDATE SET sent=excluded.sent, updated=excluded.updated",
                (case_id, key, question, party, 1 if sent else 0, _now()),
            )
        return {"qkey": key, "question": question, "party": party, "sent": sent}

    def clarification_state(self, case_id: str) -> dict[str, bool]:
        with self._conn() as c:
            rows = c.execute("SELECT qkey, sent FROM clarifications WHERE case_id=?", (case_id,)).fetchall()
        return {r["qkey"]: bool(r["sent"]) for r in rows}

    def recovery_receipt(self, case_id: str, key_hash: str) -> Optional[tuple[str, str]]:
        with self._conn() as c:
            row = c.execute(
                "SELECT request_hash, response_json FROM recovery_receipts WHERE case_id=? AND key_hash=?",
                (case_id, key_hash),
            ).fetchone()
        return (row["request_hash"], row["response_json"]) if row else None

    def save_recovery_receipt(self, case_id: str, key_hash: str, request_hash: str, response: str) -> None:
        if len(response.encode()) > MAX_RECOVERY_RECEIPT_BYTES:
            raise RecoveryReceiptLimit("This brief is too large for a recovery receipt.")
        with self._write_conn() as c:
            count = c.execute("SELECT count(*) FROM recovery_receipts WHERE case_id=?", (case_id,)).fetchone()[0]
            if count >= MAX_RECOVERY_RECEIPTS:
                raise RecoveryReceiptLimit("Recovery receipt limit reached for this case.")
            c.execute("INSERT INTO recovery_receipts VALUES (?, ?, ?, ?)", (case_id, key_hash, request_hash, response))

    # -------------------------------------------------------------- decisions
    def latest_decision(self, case_id: str) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            row = c.execute(
                "SELECT output_json FROM decisions WHERE case_id=? ORDER BY version DESC LIMIT 1", (case_id,)
            ).fetchone()
        return json.loads(row["output_json"]) if row else None

    def get_decision(self, case_id: str, version: int) -> Optional[dict[str, Any]]:
        with self._conn() as c:
            row = c.execute(
                "SELECT output_json FROM decisions WHERE case_id=? AND version=?", (case_id, version)
            ).fetchone()
        return json.loads(row["output_json"]) if row else None

    def save_decision(self, case_id: str, version: int, inputs_hash: str, answer: str, max_rec: Optional[float], output: dict[str, Any]) -> None:
        with self._conn() as c:
            c.execute(
                "INSERT INTO decisions(case_id, version, created, inputs_hash, answer, max_recoverable, output_json) VALUES (?,?,?,?,?,?,?)",
                (case_id, version, _now(), inputs_hash, answer, max_rec, json.dumps(output)),
            )

    def history(self, case_id: str) -> list[dict[str, Any]]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT version, created, answer, max_recoverable, inputs_hash FROM decisions WHERE case_id=? ORDER BY version",
                (case_id,),
            ).fetchall()
        return [dict(r) for r in rows]
