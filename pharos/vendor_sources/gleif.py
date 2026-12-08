"""GLEIF LEI API v1 adapter (keyless) for verifying active legal entities and country."""
from __future__ import annotations

import json
from typing import Any, Callable
from urllib.parse import quote, urlencode

GLEIF_API = "https://api.gleif.org/api/v1/lei-records"
GLEIF_RECORD_URL = "https://search.gleif.org/#/record/{lei}"

Fetch = Callable[[str], tuple[bytes, str]]


def gleif_search_url(name: str) -> str:
    """Build a deterministic GLEIF LEI full-text/legal-name query URL."""
    qs = urlencode({"filter[entity.legalName]": name, "page[size]": 3})
    return f"{GLEIF_API}?{qs}"


def lookup_gleif_entities(
    names: list[str],
    fetch: Fetch,
    *,
    max_queries: int = 8,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    """Verify legal entity status and country via GLEIF LEI records.

    Returns (by_query_name, status_notes). Never raises on network/parse failure.
    """
    verified: dict[str, dict[str, Any]] = {}
    notes: list[dict[str, str]] = []
    for name in names[:max_queries]:
        url = gleif_search_url(name)
        try:
            body, retrieved_at = fetch(url)
            payload = json.loads(body)
            rows = payload.get("data") or []
        except Exception as exc:  # noqa: BLE001
            notes.append({"name": name, "url": url, "status": "unavailable", "detail": type(exc).__name__})
            continue
        if not isinstance(rows, list) or not rows:
            notes.append({"name": name, "url": url, "status": "ok", "detail": "0 GLEIF matches"})
            continue
        best = rows[0]
        lei = str(best.get("id") or "").strip()
        attrs = best.get("attributes") or {}
        entity = attrs.get("entity") or {}
        legal_name = ((entity.get("legalName") or {}).get("name") or "").strip()
        status = str(entity.get("status") or "").strip().upper()
        addr = entity.get("legalAddress") or {}
        country = str(addr.get("country") or "").strip()
        reg_auth = ((entity.get("registeredAt") or {}).get("id") or "").strip()
        if not lei or not legal_name:
            continue
        record_url = f"https://api.gleif.org/api/v1/lei-records/{quote(lei)}"
        verified[name] = {
            "lei": lei,
            "legal_name": legal_name,
            "entity_status": status,
            "country": country,
            "registration_authority": reg_auth,
            "record_url": record_url,
            "query_url": url,
            "retrieved_at": retrieved_at,
        }
        notes.append({"name": name, "url": url, "status": "ok", "detail": f"LEI {lei} ({status})"})
    return verified, notes
