"""Security, authentication, RBAC, tenant isolation, encryption, rate limiting, and sandboxed parsing."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Optional, Sequence

Role = Literal["admin", "procurement_lead", "engineer", "viewer"]

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "admin": frozenset({"read", "write", "decide", "audit", "delete", "manage_keys", "admin"}),
    "procurement_lead": frozenset({"read", "write", "decide", "audit"}),
    "engineer": frozenset({"read", "write", "decide"}),
    "viewer": frozenset({"read"}),
}

VALID_ROLES: frozenset[str] = frozenset(ROLE_PERMISSIONS.keys())

SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'sha256-PP9fqER+IHmRZ6Nr3BRpulXizierxhaYtmRDvPDvlxs='; "
        "style-src 'self' 'unsafe-hashes' "
        "'sha256-/UYy4ENWIznJkJX3z/m+8OijlsCseHScWJw83QurJkY=' "
        "'sha256-PhBaaIHV4xG5dN2c83ccqiUtwfNx8p5VcfAwNHmxxwc='; "
        "frame-ancestors 'none'; object-src 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class SecurityError(Exception):
    """Base security exception with HTTP status code."""

    status_code: int = 403

    def __init__(self, message: str, *, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class AuthError(SecurityError):
    status_code = 401


class PermissionDeniedError(SecurityError):
    status_code = 403


class TenantIsolationError(SecurityError):
    status_code = 403


class RateLimitError(SecurityError):
    status_code = 429

    def __init__(self, message: str, *, retry_after: float = 1.0) -> None:
        super().__init__(message, status_code=429)
        self.retry_after = retry_after


class QuotaExceededError(SecurityError):
    status_code = 429


class CSRFError(SecurityError):
    status_code = 403


class SandboxError(ValueError):
    """Raised when sandboxed document parsing fails or exceeds resource bounds."""


class SandboxTimeoutError(SandboxError):
    """Raised when sandboxed document parsing times out."""


# ---------------------------------------------------------------------------
# Principal & RBAC
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AuthPrincipal:
    """Authenticated caller identity, role, organization, and optional document ACL."""

    subject: str
    role: Role
    org_id: str = "default"
    auth_type: str = "anonymous"
    allowed_doc_roles: Optional[frozenset[str]] = None
    max_page: Optional[int] = None

    def has_permission(self, permission: str) -> bool:
        return permission in ROLE_PERMISSIONS.get(self.role, frozenset())


def check_permission(principal: AuthPrincipal, permission: str) -> None:
    if not principal.has_permission(permission):
        raise PermissionDeniedError(f"Role '{principal.role}' lacks '{permission}' permission.")


def require_roles(principal: AuthPrincipal, allowed_roles: Sequence[str]) -> None:
    if principal.role not in allowed_roles:
        raise PermissionDeniedError(f"Role '{principal.role}' is not authorized; requires one of {list(allowed_roles)}.")


def enforce_org_access(principal: AuthPrincipal, resource_org_id: Optional[str]) -> None:
    """Prevent cross-organization reads/writes."""
    if resource_org_id is None:
        return
    if principal.org_id == "*":
        return
    if principal.org_id != resource_org_id:
        raise TenantIsolationError("Cross-organization access is forbidden.")


def check_document_access(
    principal: AuthPrincipal,
    doc_role: str,
    *,
    page: Optional[int] = None,
    doc_acl: Optional[dict[str, Sequence[str]]] = None,
) -> None:
    """Enforce document-role and page-level access control (T13.17)."""
    if principal.allowed_doc_roles is not None and doc_role not in principal.allowed_doc_roles:
        raise PermissionDeniedError(f"Access to document role '{doc_role}' is denied for '{principal.subject}'.")
    if doc_acl is not None and doc_role in doc_acl:
        if principal.role not in doc_acl[doc_role]:
            raise PermissionDeniedError(f"Role '{principal.role}' cannot access document role '{doc_role}'.")
    if page is not None and principal.max_page is not None and page > principal.max_page:
        raise PermissionDeniedError(f"Page {page} exceeds caller's page access limit ({principal.max_page}).")


# ---------------------------------------------------------------------------
# HMAC-Signed Bearer Tokens & API Keys
# ---------------------------------------------------------------------------

def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def sign_bearer_token(
    subject: str,
    role: Role,
    *,
    org_id: str = "default",
    secret: str,
    ttl_seconds: int = 3600,
    allowed_doc_roles: Optional[Sequence[str]] = None,
    max_page: Optional[int] = None,
    now: Optional[float] = None,
) -> str:
    """Create an HMAC-SHA256 signed bearer token."""
    if role not in VALID_ROLES:
        raise ValueError(f"Invalid role '{role}'.")
    issued = int(now if now is not None else time.time())
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "org_id": org_id,
        "iat": issued,
        "exp": issued + ttl_seconds,
    }
    if allowed_doc_roles is not None:
        payload["doc_roles"] = sorted(set(allowed_doc_roles))
    if max_page is not None:
        payload["max_page"] = int(max_page)
    raw_payload = _b64u_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), raw_payload.encode("ascii"), hashlib.sha256).digest()
    return f"{raw_payload}.{_b64u_encode(sig)}"


def verify_bearer_token(token: str, *, secret: str, now: Optional[float] = None) -> AuthPrincipal:
    """Verify an HMAC-SHA256 signed bearer token and return an AuthPrincipal."""
    if not secret:
        raise AuthError("Bearer token verification secret is not configured.")
    parts = token.split(".")
    if len(parts) != 2:
        raise AuthError("Malformed bearer token.")
    raw_payload, raw_sig = parts
    expected_sig = _b64u_encode(
        hmac.new(secret.encode("utf-8"), raw_payload.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(raw_sig, expected_sig):
        raise AuthError("Invalid bearer token signature.")
    try:
        payload = json.loads(_b64u_decode(raw_payload).decode("utf-8"))
    except Exception as exc:
        raise AuthError("Corrupt bearer token payload.") from exc
    current = now if now is not None else time.time()
    if int(payload.get("exp", 0)) < current:
        raise AuthError("Bearer token has expired.")
    role = payload.get("role")
    if role not in VALID_ROLES:
        raise AuthError("Invalid role in bearer token.")
    doc_roles = payload.get("doc_roles")
    return AuthPrincipal(
        subject=str(payload.get("sub", "")),
        role=role,
        org_id=str(payload.get("org_id", "default")),
        auth_type="bearer",
        allowed_doc_roles=frozenset(doc_roles) if doc_roles is not None else None,
        max_page=int(payload["max_page"]) if payload.get("max_page") is not None else None,
    )


@dataclass
class ApiKeyRecord:
    key: str
    subject: str
    role: Role
    org_id: str = "default"
    allowed_doc_roles: Optional[frozenset[str]] = None
    max_page: Optional[int] = None


class ApiKeyRegistry:
    """In-memory + env-configured API key registry with constant-time lookup."""

    def __init__(self, keys: Optional[Sequence[ApiKeyRecord]] = None) -> None:
        self._lock = threading.Lock()
        self._records: list[ApiKeyRecord] = list(keys or [])

    def register(
        self,
        key: str,
        *,
        subject: str,
        role: Role,
        org_id: str = "default",
        allowed_doc_roles: Optional[Sequence[str]] = None,
        max_page: Optional[int] = None,
    ) -> None:
        if role not in VALID_ROLES:
            raise ValueError(f"Invalid role '{role}'.")
        rec = ApiKeyRecord(
            key=key,
            subject=subject,
            role=role,
            org_id=org_id,
            allowed_doc_roles=frozenset(allowed_doc_roles) if allowed_doc_roles is not None else None,
            max_page=max_page,
        )
        with self._lock:
            self._records = [r for r in self._records if r.key != key]
            self._records.append(rec)

    def authenticate(self, candidate_key: str) -> Optional[AuthPrincipal]:
        with self._lock:
            records = list(self._records)
        matched: Optional[ApiKeyRecord] = None
        for rec in records:
            if hmac.compare_digest(rec.key, candidate_key):
                matched = rec
        if matched is None:
            return None
        return AuthPrincipal(
            subject=matched.subject,
            role=matched.role,
            org_id=matched.org_id,
            auth_type="api_key",
            allowed_doc_roles=matched.allowed_doc_roles,
            max_page=matched.max_page,
        )

    def has_keys(self) -> bool:
        with self._lock:
            return bool(self._records)

    @classmethod
    def from_env(cls, env_var: str = "PHAROS_API_KEYS") -> "ApiKeyRegistry":
        raw = os.environ.get(env_var, "").strip()
        reg = cls()
        if not raw:
            return reg
        if raw.startswith("{") or raw.startswith("["):
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for k, meta in parsed.items():
                    reg.register(
                        k,
                        subject=meta.get("subject", "api-user"),
                        role=meta.get("role", "viewer"),
                        org_id=meta.get("org_id", "default"),
                        allowed_doc_roles=meta.get("allowed_doc_roles"),
                        max_page=meta.get("max_page"),
                    )
            elif isinstance(parsed, list):
                for item in parsed:
                    reg.register(
                        item["key"],
                        subject=item.get("subject", "api-user"),
                        role=item.get("role", "viewer"),
                        org_id=item.get("org_id", "default"),
                        allowed_doc_roles=item.get("allowed_doc_roles"),
                        max_page=item.get("max_page"),
                    )
            return reg
        # Format: key:org_id:role:subject,...
        for entry in raw.split(","):
            entry = entry.strip()
            if not entry:
                continue
            parts = entry.split(":")
            key = parts[0]
            org_id = parts[1] if len(parts) > 1 and parts[1] else "default"
            role: Role = (parts[2] if len(parts) > 2 and parts[2] else "viewer")  # type: ignore[assignment]
            subject = parts[3] if len(parts) > 3 and parts[3] else f"key-{org_id}"
            reg.register(key, subject=subject, role=role, org_id=org_id)
        return reg


# ---------------------------------------------------------------------------
# At-Rest Symmetric Encryption (Encrypt-then-MAC using SHA-256 CTR + HMAC)
# ---------------------------------------------------------------------------

_ENC_PREFIX = "enc:v1:"


class SymmetricEncryptor:
    """Authenticated symmetric encryption for sensitive database fields (T13.4)."""

    def __init__(self, key: bytes | str) -> None:
        raw_key = key.encode("utf-8") if isinstance(key, str) else bytes(key)
        if not raw_key:
            raise ValueError("Encryption key must not be empty.")
        self._enc_key = hmac.new(raw_key, b"pharos-enc-v1", hashlib.sha256).digest()
        self._mac_key = hmac.new(raw_key, b"pharos-mac-v1", hashlib.sha256).digest()

    @staticmethod
    def is_encrypted(value: str) -> bool:
        return value.startswith(_ENC_PREFIX)

    def _keystream(self, nonce: bytes, length: int) -> bytes:
        blocks: list[bytes] = []
        counter = 0
        generated = 0
        while generated < length:
            block = hashlib.sha256(self._enc_key + nonce + counter.to_bytes(4, "big")).digest()
            blocks.append(block)
            generated += len(block)
            counter += 1
        return b"".join(blocks)[:length]

    def encrypt(self, plaintext: str) -> str:
        if self.is_encrypted(plaintext):
            return plaintext
        nonce = secrets.token_bytes(16)
        data = plaintext.encode("utf-8")
        stream = self._keystream(nonce, len(data))
        ciphertext = bytes(a ^ b for a, b in zip(data, stream))
        tag = hmac.new(self._mac_key, nonce + ciphertext, hashlib.sha256).digest()
        blob = _b64u_encode(nonce + ciphertext + tag)
        return f"{_ENC_PREFIX}{blob}"

    def decrypt(self, value: str) -> str:
        if not self.is_encrypted(value):
            return value
        raw = _b64u_decode(value[len(_ENC_PREFIX):])
        if len(raw) < 48:
            raise ValueError("Corrupt encrypted payload.")
        nonce = raw[:16]
        tag = raw[-32:]
        ciphertext = raw[16:-32]
        expected_tag = hmac.new(self._mac_key, nonce + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise ValueError("Encrypted payload authentication failed (wrong key or tampered data).")
        stream = self._keystream(nonce, len(ciphertext))
        plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream))
        return plaintext.decode("utf-8")


# ---------------------------------------------------------------------------
# Token-Bucket Rate Limiter & Per-Org Quotas
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    remaining: float
    retry_after_sec: float = 0.0


class TokenBucketRateLimiter:
    """Thread-safe per-key token-bucket rate limiter (T13.5)."""

    def __init__(self, rate_per_sec: float = 10.0, capacity: float = 30.0) -> None:
        self.rate_per_sec = max(0.01, float(rate_per_sec))
        self.capacity = max(1.0, float(capacity))
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}

    def allow(self, key: str, cost: float = 1.0, *, now: Optional[float] = None) -> RateLimitDecision:
        ts = now if now is not None else time.monotonic()
        with self._lock:
            tokens, last = self._buckets.get(key, (self.capacity, ts))
            elapsed = max(0.0, ts - last)
            tokens = min(self.capacity, tokens + elapsed * self.rate_per_sec)
            if tokens >= cost:
                tokens -= cost
                self._buckets[key] = (tokens, ts)
                return RateLimitDecision(allowed=True, remaining=tokens, retry_after_sec=0.0)
            self._buckets[key] = (tokens, ts)
            deficit = cost - tokens
            retry_after = deficit / self.rate_per_sec
            return RateLimitDecision(allowed=False, remaining=tokens, retry_after_sec=round(retry_after, 3))

    def reset(self, key: Optional[str] = None) -> None:
        with self._lock:
            if key is None:
                self._buckets.clear()
            else:
                self._buckets.pop(key, None)


class OrgQuotaTracker:
    """Per-organization quota enforcement for requests, cases, or uploads."""

    def __init__(self, default_limits: Optional[dict[str, int]] = None) -> None:
        self._lock = threading.Lock()
        self._limits: dict[str, dict[str, int]] = {}
        self._default_limits: dict[str, int] = dict(default_limits or {})
        self._usage: dict[tuple[str, str], int] = {}

    def set_org_quota(self, org_id: str, metric: str, limit: int) -> None:
        with self._lock:
            self._limits.setdefault(org_id, {})[metric] = limit

    def get_limit(self, org_id: str, metric: str) -> Optional[int]:
        with self._lock:
            if org_id in self._limits and metric in self._limits[org_id]:
                return self._limits[org_id][metric]
            return self._default_limits.get(metric)

    def consume(self, org_id: str, metric: str, amount: int = 1) -> int:
        with self._lock:
            limit = self._limits.get(org_id, {}).get(metric, self._default_limits.get(metric))
            current = self._usage.get((org_id, metric), 0)
            if limit is not None and current + amount > limit:
                raise QuotaExceededError(f"Organization '{org_id}' exceeded quota for '{metric}' ({limit}).")
            new_val = current + amount
            self._usage[(org_id, metric)] = new_val
            return new_val

    def get_usage(self, org_id: str, metric: str) -> int:
        with self._lock:
            return self._usage.get((org_id, metric), 0)

    def reset(self) -> None:
        with self._lock:
            self._usage.clear()


# ---------------------------------------------------------------------------
# CORS & CSRF Protection
# ---------------------------------------------------------------------------

def cors_origins_from_env() -> list[str]:
    raw = os.environ.get("PHAROS_CORS_ORIGINS", "").strip()
    if not raw:
        return ["http://localhost:5173", "http://127.0.0.1:5173"]
    return [o.strip() for o in raw.split(",") if o.strip()]


class CSRFProtector:
    """HMAC-signed double-submit CSRF token validator (T13.16)."""

    def __init__(self, secret: str) -> None:
        self._secret = secret.encode("utf-8")

    def generate_token(self, session_id: str = "default") -> str:
        nonce = secrets.token_hex(12)
        msg = f"{session_id}:{nonce}".encode("utf-8")
        sig = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()[:24]
        return f"{session_id}:{nonce}:{sig}"

    def verify_token(self, header_token: Optional[str], cookie_token: Optional[str] = None) -> None:
        if not header_token:
            raise CSRFError("Missing X-CSRF-Token header.")
        if cookie_token is not None and not hmac.compare_digest(header_token, cookie_token):
            raise CSRFError("CSRF token mismatch between header and cookie.")
        parts = header_token.split(":")
        if len(parts) != 3:
            raise CSRFError("Malformed CSRF token.")
        session_id, nonce, sig = parts
        msg = f"{session_id}:{nonce}".encode("utf-8")
        expected = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()[:24]
        if not hmac.compare_digest(sig, expected):
            raise CSRFError("Invalid CSRF token signature.")


# ---------------------------------------------------------------------------
# Isolated Subprocess / Resource-Bounded Document Parsing Sandbox (T13.6, T13.7)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SandboxLimits:
    timeout_seconds: float = 15.0
    max_bytes: int = 16 * 1024 * 1024
    max_pages: int = 200
    max_memory_mb: int = 512


_SENSITIVE_ENV_PREFIXES = ("PHAROS_TOKEN_SECRET", "PHAROS_ENCRYPTION_KEY", "PHAROS_API_KEYS", "OPENAI_", "ANTHROPIC_")


def _sanitized_sandbox_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for k, v in os.environ.items():
        if any(k.startswith(prefix) for prefix in _SENSITIVE_ENV_PREFIXES):
            continue
        env[k] = v
    return env


def parse_document_sandboxed(doc: Any, *, limits: Optional[SandboxLimits] = None) -> Any:
    """Parse a DocumentInput in an isolated, resource-bounded subprocess."""
    from .ingest import ParsedDocument

    cfg = limits or SandboxLimits()
    if getattr(doc, "content_base64", None):
        raw_len = (len(doc.content_base64) * 3) // 4
        if raw_len > cfg.max_bytes:
            raise SandboxError(f"Document exceeds sandbox byte limit ({cfg.max_bytes} bytes).")
    if getattr(doc, "text", None) and len(doc.text.encode("utf-8")) > cfg.max_bytes:
        raise SandboxError(f"Document text exceeds sandbox byte limit ({cfg.max_bytes} bytes).")

    payload = json.dumps({
        "doc": doc.model_dump(mode="json"),
        "max_bytes": cfg.max_bytes,
        "max_pages": cfg.max_pages,
        "max_memory_mb": cfg.max_memory_mb,
    })

    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pharos.security", "--sandbox-parse"],
            input=payload,
            capture_output=True,
            text=True,
            timeout=cfg.timeout_seconds,
            env=_sanitized_sandbox_env(),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SandboxTimeoutError(
            f"Document parsing timed out after {cfg.timeout_seconds}s in sandbox."
        ) from exc

    if proc.returncode != 0:
        err_msg = (proc.stderr or proc.stdout or "unknown sandbox error").strip()
        raise SandboxError(f"Sandboxed document parsing failed: {err_msg}")

    try:
        out = json.loads(proc.stdout)
    except Exception as exc:
        raise SandboxError("Sandboxed parser returned invalid JSON.") from exc

    if not out.get("ok"):
        raise SandboxError(out.get("error", "Sandboxed document parsing failed."))

    parsed = ParsedDocument.model_validate(out["document"])
    if len(parsed.pages) > cfg.max_pages:
        raise SandboxError(f"Document exceeds sandbox page limit ({cfg.max_pages} pages).")
    return parsed


def _sandbox_worker_main() -> int:
    """Subprocess entrypoint for isolated document parsing."""
    raw = sys.stdin.read()
    try:
        req = json.loads(raw)
        max_mem_mb = int(req.get("max_memory_mb", 512))
        try:
            import resource  # type: ignore[import-not-found]
            mem_bytes = max_mem_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
        except (ImportError, ValueError, OSError):
            pass

        from .schemas import DocumentInput
        from .ingest import load_document

        doc_in = DocumentInput.model_validate(req["doc"])
        parsed = load_document(doc_in)
        sys.stdout.write(json.dumps({"ok": True, "document": parsed.model_dump(mode="json")}))
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": str(exc)}))
        return 0


# ---------------------------------------------------------------------------
# Runtime Security Context
# ---------------------------------------------------------------------------

@dataclass
class SecurityContext:
    """Configurable security runtime wired into the FastAPI app."""

    auth_required: bool = False
    token_secret: str = ""
    api_keys: ApiKeyRegistry = field(default_factory=ApiKeyRegistry)
    rate_limiter: TokenBucketRateLimiter = field(default_factory=TokenBucketRateLimiter)
    quotas: OrgQuotaTracker = field(default_factory=OrgQuotaTracker)
    csrf_enabled: bool = False
    csrf: CSRFProtector = field(default_factory=lambda: CSRFProtector(secrets.token_urlsafe(32)))
    rate_limit_enabled: bool = False
    security_headers_enabled: bool = True

    @classmethod
    def from_env(cls) -> "SecurityContext":
        auth_req = os.environ.get("PHAROS_AUTH_REQUIRED", "0") == "1"
        secret = os.environ.get("PHAROS_TOKEN_SECRET", "")
        csrf_enabled = os.environ.get("PHAROS_CSRF_ENABLED", "0") == "1"
        rate_enabled = os.environ.get("PHAROS_RATE_LIMIT_ENABLED", "0") == "1"
        rate = float(os.environ.get("PHAROS_RATE_LIMIT_RPS", "20.0"))
        cap = float(os.environ.get("PHAROS_RATE_LIMIT_BURST", "60.0"))
        return cls(
            auth_required=auth_req,
            token_secret=secret,
            api_keys=ApiKeyRegistry.from_env(),
            rate_limiter=TokenBucketRateLimiter(rate_per_sec=rate, capacity=cap),
            csrf_enabled=csrf_enabled,
            csrf=CSRFProtector(secret or secrets.token_urlsafe(32)),
            rate_limit_enabled=rate_enabled,
        )

    def authenticate(
        self,
        *,
        authorization: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> AuthPrincipal:
        if api_key:
            principal = self.api_keys.authenticate(api_key)
            if principal is None:
                raise AuthError("Invalid API key.")
            return principal
        if authorization:
            scheme, _, token = authorization.partition(" ")
            scheme_l = scheme.lower()
            if scheme_l == "bearer" and token:
                return verify_bearer_token(token.strip(), secret=self.token_secret)
            if scheme_l == "apikey" and token:
                principal = self.api_keys.authenticate(token.strip())
                if principal is None:
                    raise AuthError("Invalid API key.")
                return principal
            raise AuthError("Unsupported Authorization header.")
        if self.auth_required:
            raise AuthError("Authentication required.")
        return AuthPrincipal(subject="local-demo", role="admin", org_id="default", auth_type="anonymous")


if __name__ == "__main__":
    if "--sandbox-parse" in sys.argv:
        raise SystemExit(_sandbox_worker_main())
