"""Detached Ed25519 checks against a trust store controlled by the operator."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

TRUST_ENV = "PHAROS_VENDOR_TRUSTED_ED25519_KEYS"
_ED25519_SPKI = bytes.fromhex("302a300506032b6570032100")


def _trust_store() -> dict[str, bytes] | None:
    raw = os.environ.get(TRUST_ENV, "{}")
    try:
        if len(raw) > 8192:
            raise ValueError("trust store too large")
        pairs: list[tuple[str, str]] = json.loads(raw, object_pairs_hook=lambda pairs: pairs)
        if not raw.lstrip().startswith("{") or not isinstance(pairs, list) or len(pairs) > 64:
            raise ValueError("invalid trust store")
        keys = {}
        for label, public_key in pairs:
            if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", label) or label in keys
                    or not isinstance(public_key, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", public_key)):
                raise ValueError("invalid trust entry")
            keys[label] = bytes.fromhex(public_key)
        return keys
    except (ValueError, TypeError):
        return None


def verify_detached(data: bytes, key_id: str, signature_base64: str) -> tuple[str, str | None]:
    """Verify the exact document bytes; the request never provides a trusted key."""
    try:
        signature = base64.b64decode(signature_base64, validate=True)
        if len(signature) != 64:
            return "invalid", None
    except (ValueError, binascii.Error):
        return "invalid", None
    keys = _trust_store()
    if keys is None:
        return "verification_unavailable", None
    key = keys.get(key_id)
    if key is None:
        return "untrusted_signer", None
    der = _ED25519_SPKI + key
    try:
        with TemporaryDirectory(prefix="pharos-ed25519-") as dirname:
            directory = Path(dirname)
            (directory / "key.der").write_bytes(der)
            (directory / "original").write_bytes(data)
            (directory / "signature").write_bytes(signature)
            result = subprocess.run(
                ["openssl", "pkeyutl", "-verify", "-pubin", "-keyform", "DER", "-inkey", "key.der",
                 "-rawin", "-in", "original", "-sigfile", "signature"],
                cwd=directory, capture_output=True, stdin=subprocess.DEVNULL, timeout=5, check=False,
            )
    except (OSError, subprocess.TimeoutExpired):
        return "verification_unavailable", None
    if result.returncode == 0:
        return "verified_trusted_key", hashlib.sha256(der).hexdigest()
    # Differentiate a cryptographic failure from unsupported or broken OpenSSL.
    if result.stdout.strip() == b"Signature Verification Failure":
        return "invalid", None
    return "verification_unavailable", None
