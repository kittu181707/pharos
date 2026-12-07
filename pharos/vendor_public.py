"""Bounded, read-only UK Find a Tender award sourcing.

An active public award is historical sourcing evidence, never proof of present
capacity, certification, financial standing or willingness to supply.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

HOST = "https://www.find-tender.service.gov.uk"
ENDPOINT = HOST + "/api/1.0/ocdsReleasePackages"
MAX_RESPONSE_BYTES = 8_000_000
_ID = re.compile(r"\d{5,7}-\d{4}")


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _fetch(url: str) -> bytes:
    with build_opener(_NoRedirects()).open(
        Request(url, headers={"Accept": "application/json", "User-Agent": "Pharos-Vendor/1.0"}),
        timeout=8,
    ) as response:
        if response.headers.get_content_type() != "application/json":
            raise ValueError("The public award API did not return JSON.")
        data = response.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError("Public award response exceeds the size limit.")
    return data


def _text_or_none(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _items(value) -> list:
    return value if isinstance(value, list) else []


def _lot_id(value) -> bool:
    return (isinstance(value, str) and 1 <= len(value) <= 200 and value == value.strip()
            and not any(ord(char) < 32 for char in value))


def _tender_lot_index(tender: dict) -> dict[str, dict] | None:
    rows = tender.get("lots", [])
    if not isinstance(rows, list):
        return None
    lots = {}
    for row in rows:
        if not isinstance(row, dict) or not _lot_id(row.get("id")) or row["id"] in lots:
            return None
        lots[row["id"]] = row
    return lots


def _award_scope(tender: dict, lots: dict[str, dict] | None, award: dict,
                 single_declared_award: bool) -> tuple[list[dict], list[str]] | None:
    related = award.get("relatedLots", [])
    if lots is None or not isinstance(related, list) or not all(_lot_id(key) for key in related):
        return None
    if len(related) != len(set(related)) or any(key not in lots for key in related):
        return None
    if not related:
        return ([tender], []) if single_declared_award and not lots else None

    keys = sorted(related)
    scopes = [lots[key] for key in keys]
    if single_declared_award and len(lots) == len(scopes) == 1:
        title = scopes[0].get("title")
        # Find a Tender uses an untitled placeholder lot for some single-scope
        # notices. A malformed title is not equivalent to an untitled lot.
        if title is None or (isinstance(title, str) and not title.strip()):
            return [tender], keys
    return scopes, keys


def find_uk_award_leads(category: str, start: date, end: date, limit: int, *, fetch=None) -> dict:
    """Read one finite publisher window without sending buyer/category data off device."""
    from .vendors import _matches

    if not 1 <= limit <= 100 or not 0 <= (end - start).days <= 90:
        raise ValueError("Use a window of at most 90 days and 1–100 notices.")
    url = ENDPOINT + "?" + urlencode({
        "stages": "award", "limit": limit,
        "updatedFrom": start.isoformat() + "T00:00:00",
        "updatedTo": end.isoformat() + "T23:59:59",
    })
    body = (fetch or _fetch)(url)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("Public award response exceeds the size limit.")
    package = json.loads(body)
    if not isinstance(package, dict) or not isinstance(package.get("releases"), list):
        raise ValueError("Unexpected public award package.")
    releases = package["releases"][:limit]
    links = package.get("links")
    report = {"publisher": "UK Find a Tender", "source_url": url,
              "source_sha256": hashlib.sha256(body).hexdigest(),
              "retrieved_at": datetime.now(timezone.utc).date().isoformat(),
              "release_count": len(releases), "withheld_scope_award_count": 0,
              "more_pages": bool(links.get("next") if isinstance(links, dict) else None) or len(package["releases"]) > limit,
              "leads": []}
    seen = set()
    for release in releases:
        if not isinstance(release, dict):
            continue
        notice_id = release.get("id")
        if not isinstance(notice_id, str) or not _ID.fullmatch(notice_id):
            continue
        try:
            released = date.fromisoformat(str(release.get("date", ""))[:10])
        except ValueError:
            continue
        if not start <= released <= end:
            continue
        tender = release.get("tender") or {}
        if not isinstance(tender, dict):
            continue
        lot_rows = _tender_lot_index(tender)
        parties = {str(row.get("id")): row for row in _items(release.get("parties"))
                   if isinstance(row, dict) and "supplier" in _items(row.get("roles"))}
        declared_awards = _items(release.get("awards"))
        awards = [row for row in declared_awards if isinstance(row, dict) and row.get("status") == "active"]
        for award in awards:
            resolved = _award_scope(tender, lot_rows, award, len(declared_awards) == 1)
            if resolved is None:
                report["withheld_scope_award_count"] += 1
                continue
            scopes, related = resolved
            titles = sorted({row["title"].strip() for row in scopes if isinstance(row.get("title"), str)
                             and _matches(category, row["title"])})
            if not titles:
                continue
            for supplier in _items(award.get("suppliers")):
                if not isinstance(supplier, dict):
                    continue
                supplier_id = str(supplier.get("id") or "")
                name = supplier.get("name")
                party = parties.get(supplier_id)
                if not party or not isinstance(name, str) or not name.strip():
                    continue
                supplier_key = (notice_id, str(award.get("id") or ""), supplier_id)
                if supplier_key in seen:
                    continue
                seen.add(supplier_key)
                address = party.get("address") or {}
                address = address if isinstance(address, dict) else {}
                identifier = party.get("identifier") or {}
                identifier = identifier if isinstance(identifier, dict) else {}
                official_id = _text_or_none(identifier.get("id"))
                details = party.get("details") or {}
                website = details.get("url") if isinstance(details, dict) else None
                if isinstance(website, str):
                    try:
                        website_parts = urlsplit(website)
                        if (website_parts.scheme not in {"http", "https"} or not website_parts.hostname
                                or website_parts.username or website_parts.password
                                or website_parts.query or website_parts.fragment or any(ord(c) <= 32 for c in website)):
                            website = None
                    except ValueError:
                        website = None
                else:
                    website = None
                evidence = {"award_id": _text_or_none(award.get("id")), "notice_id": notice_id, "matched_award_titles": titles,
                            "related_lots": related, "published_date": released.isoformat(),
                            "source_url": HOST + "/Notice/" + notice_id}
                report["leads"].append({
                    "supplier_id": supplier_id, "display_name": name.strip(),
                    "publisher_legal_name": _text_or_none(identifier.get("legalName")), "publisher_company_id": official_id,
                    "publisher_company_id_scheme": _text_or_none(identifier.get("scheme")) if official_id else None,
                    "publisher_website": website, "website_verified": False,
                    "country": _text_or_none(address.get("countryName")), "locality": _text_or_none(address.get("locality")),
                    "source_status": "publisher_reported_historical_award",
                    "current_availability": "unknown", "capacity": "unknown", "evidence": evidence,
                })
    report["leads"].sort(key=lambda x: (x["evidence"]["published_date"], x["supplier_id"]), reverse=True)
    return report
