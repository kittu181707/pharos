"""HTTP request limits and opt-in private bearer tenancy.

Public demo mode remains available; it is not suitable for confidential records.
"""
from __future__ import annotations

from collections import defaultdict, deque
from contextlib import closing
from functools import lru_cache
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

import anyio
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Receive, Scope, Send

from . import core
from .private_audit import PrivateAudit
from .store import SCHEMA_VERSION, Store, verify_structure

MAX_REQUEST_BYTES = 32 * 1024 * 1024
_MAX_EMAIL_FREE_USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_TOKEN = re.compile(r"[A-Za-z0-9_~.+/=-]{32,512}")
_LOG = logging.getLogger("pharos.http")


def _private_settings() -> tuple[dict[str, str], Path] | None:
    digests, directory = os.environ.get("PHAROS_API_TOKEN_DIGESTS"), os.environ.get("PHAROS_API_TENANT_DIR")
    if digests is None and directory is None:
        return None
    config = json.loads(digests or "null")
    if not directory or not Path(directory).is_absolute() or not isinstance(config, dict) or not 1 <= len(config) <= 128:
        raise ValueError("Invalid private API configuration.")
    if any(not _MAX_EMAIL_FREE_USERNAME.fullmatch(principal) or not isinstance(digest, str)
           or not _SHA256.fullmatch(digest) for principal, digest in config.items()):
        raise ValueError("Invalid private API credentials.")
    if len(set(config.values())) != len(config):
        raise ValueError("Private API credentials must be unique.")
    return config, Path(directory).resolve()


def _tenant_db(root: Path, principal: str, *, provision: bool) -> Path:
    if provision:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not root.is_dir() or (os.name == "posix" and root.stat().st_mode & 0o077):
        raise PermissionError("Private API data directory must not grant group or other access.")
    fingerprint = hashlib.sha256(principal.encode("ascii")).hexdigest()
    db = root / (fingerprint + ".sqlite3")
    if db.is_symlink() or (db.exists() and not db.is_file()):
        raise PermissionError("Private API database must be a regular file.")
    return db


@lru_cache(maxsize=128)
def _tenant_store(root: Path, principal: str) -> Store:
    return Store(str(_tenant_db(root, principal, provision=True)))


def _readiness(root: Path, principal: str) -> None:
    """Verify only existing storage; a monitor must never provision or migrate it."""
    db = _tenant_db(root, principal, provision=False)
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0.5)) as conn:
        conn.execute("BEGIN")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            raise ValueError("Private store is not at the current schema version.")
        verify_structure(conn, version)


def _principal(headers: Headers, digests: dict[str, str]) -> str | None:
    authorization = headers.getlist("authorization")
    if len(authorization) != 1:
        return None
    scheme, _, token = authorization[0].partition(" ")
    if scheme.lower() != "bearer" or not _TOKEN.fullmatch(token):
        return None
    supplied = hashlib.sha256(token.encode("ascii")).hexdigest()
    # Do not break early: principal position must not shorten comparison time.
    found = None
    for name, digest in digests.items():
        if hmac.compare_digest(supplied, digest):
            found = name
    return found


class APISafetyBoundary:
    def __init__(self, app: ASGIApp):
        self.app = app
        self._requests: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _limited(self, principal: str) -> bool:
        now = time.monotonic()
        with self._lock:
            if principal not in self._requests and len(self._requests) >= 128:
                for name, timestamps in list(self._requests.items()):
                    if not timestamps or now - timestamps[-1] >= 60:
                        del self._requests[name]
                if len(self._requests) >= 128:
                    return True
            queue = self._requests[principal]
            while queue and now - queue[0] >= 60:
                queue.popleft()
            if len(queue) >= 60:
                return True
            queue.append(now)
            return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        method, path = scope["method"], scope["path"]
        headers = Headers(scope=scope)
        response_status = 0

        async def secure_send(message):
            nonlocal response_status
            if message["type"] == "http.response.start":
                response_status = message["status"]
                h = MutableHeaders(scope=message)
                h["cache-control"] = "no-store"
                h["x-content-type-options"] = "nosniff"
                h["x-frame-options"] = "DENY"
                h["referrer-policy"] = "no-referrer"
            await send(message)

        async def stop(status, code, message, extra=None):
            await JSONResponse({"detail": message, "code": code}, status_code=status, headers=extra)(scope, receive, secure_send)

        try:
            config = _private_settings()
        except (ValueError, OSError, RecursionError):
            await stop(503, "private_configuration", "Private API credentials are not configured correctly.")
            return
        caller, directory = None, None
        if config and not (path == "/api/health" and method in {"GET", "HEAD"}):
            digests, directory = config
            caller = _principal(headers, digests)
            if caller is None:
                await stop(401, "authentication_required", "Provide a valid API bearer credential.", {"WWW-Authenticate": "Bearer"})
                return
            if self._limited(caller):
                await stop(429, "throttled", "Too many requests.", {"Retry-After": "60"})
                return

        if path == "/api/private/readiness" and method == "GET":
            if not caller or directory is None:
                await stop(404, "private_readiness_unavailable", "Private readiness is not available.")
                return
            try:
                await anyio.to_thread.run_sync(_readiness, directory, caller)
            except (OSError, ValueError, sqlite3.Error):
                await stop(503, "private_storage", "Private API storage is not available.")
                return
            await JSONResponse({"status": "ready", "storage": "schema_read"})(scope, receive, secure_send)
            return

        lengths = headers.getlist("content-length")
        if lengths:
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,18}", lengths[0]):
                await stop(400, "invalid_content_length", "Invalid content length.")
                return
            if int(lengths[0]) > MAX_REQUEST_BYTES:
                await stop(413, "request_limit", "Request exceeds the aggregate size limit.")
                return

        async def guarded_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_REQUEST_BYTES:
                    from fastapi import HTTPException

                    raise HTTPException(413, {"code": "request_limit", "message": "Request exceeds the aggregate size limit."})
            return message

        received = 0
        if caller and directory:
            audit = None
            audit_path = os.environ.get("PHAROS_PRIVATE_AUDIT_PATH")
            if audit_path is not None:
                try:
                    audit = PrivateAudit(audit_path, caller, method, path)
                    await anyio.to_thread.run_sync(audit.append, "admitted")
                except (OSError, ValueError):
                    await stop(503, "private_audit", "Private API audit storage is not available.")
                    return
            try:
                store = await anyio.to_thread.run_sync(_tenant_store, directory, caller)
            except (OSError, ValueError, sqlite3.Error):
                await stop(503, "private_storage", "Private API storage is not available.")
                await self._finish_audit(audit, response_status)
                return
            try:
                with core.request_store(store):
                    await self.app(scope, guarded_receive, secure_send)
            except sqlite3.Error:
                if response_status:
                    raise
                await stop(503, "private_storage", "Private API storage is not available.")
            finally:
                # Never log case IDs, bearer tokens, raw URLs, query strings, or bid bodies.
                _LOG.info("private_api principal=%s method=%s status=%d", caller, method, response_status)
                await self._finish_audit(audit, response_status)
        else:
            await self.app(scope, guarded_receive, secure_send)

    @staticmethod
    async def _finish_audit(audit: PrivateAudit | None, status: int) -> None:
        if audit is None:
            return
        try:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(audit.append, "finished", status or None)
        except (OSError, ValueError):
            # A late log failure cannot undo an API result. The persisted
            # admission remains visible; no path or request data goes to logs.
            _LOG.error("Private API audit outcome could not be stored.")
