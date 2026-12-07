"""Read-only lookup of narrowly scoped published company contact channels."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
from html.parser import HTMLParser
from http.client import HTTPException
import json
from pathlib import Path
import re
from urllib.request import Request, build_opener

from .vendor_public import _NoRedirects

URL = "https://www.multiquip.com/multiquip/contactus.htm"
MAX_BYTES = 262_144
MAX_AGE_SECONDS = 24 * 3600
_REGION = "USA & Canada Sales, Parts, and Service"
_ROLES = {
    "Customer Support Contacts": {
        "Sales Support": None,
        "Parts Support": None,
        "Technical Support - Construction & Lighting": None,
        "Technical Support - Power Solutions": None,
        "Warranty Support": "mqwarranty@multiquip.com",
    },
    "Sales Contacts": {
        "Sales Department": "sales@multiquip.com",
        "Parts Department": "parts@multiquip.com",
    },
}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
         "meta", "param", "source", "track", "wbr"}
_PHONE = re.compile(r"(?:\+?1[ .-]?)?\(?(8(?:00|33|44|55|66|77|88))\)?[ .-]?(\d{3})[ .-]?(\d{4})", re.ASCII)
_HIDDEN = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)


def _text(parts: list[str]) -> str:
    return " ".join("".join(parts).split())


def _phone(value: str) -> str | None:
    if value.count("(") != value.count(")"):
        return None
    match = _PHONE.fullmatch(value)
    return "+1" + "".join(match.groups()) if match else None


class _Directory(HTMLParser):
    def __init__(self, body: bytes):
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, bool]] = []
        self._heading: tuple[str, list[str]] | None = None
        self._region_heading: list[str] | None = None
        self._region = ""
        self._section = ""
        self._cell: dict | None = None
        self._strong: list[str] | None = None
        self._anchor: tuple[str, str, list[str]] | None = None
        self.headings: set[str] = set()
        self.rows: list[tuple[str, str, list[tuple[str, str, str]]]] = []
        self.feed(body.decode("utf-8", errors="replace"))
        self.close()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        ignored = (
            (self._stack and self._stack[-1][1]) or tag in {"script", "style", "template", "noscript"}
            or "hidden" in attributes or attributes.get("aria-hidden") == "true"
            or bool(_HIDDEN.search(attributes.get("style") or ""))
        )
        if tag not in _VOID:
            self._stack.append((tag, bool(ignored)))
        if ignored:
            return
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._heading = (tag, [])
            self._section = ""
        if tag == "p" and "blue-heading-14" in (attributes.get("class") or "").split():
            self._region_heading = []
            self._section = ""
        if tag == "td" and self._region == _REGION and self._section in _ROLES:
            self._cell = {"labels": [], "links": [], "text": []}
        if self._cell is None:
            return
        if tag == "br":
            self._cell["text"].append(" ")
        if tag == "strong":
            self._strong = []
        if tag == "a" and attributes.get("href"):
            # Only an immediately visible Tel: or Email: label counts. A
            # footer, link target alone, or fax cannot supply a contact.
            prefix = re.search(r"\b(Tel|Email):\s*$", _text(self._cell["text"]))
            self._anchor = (attributes["href"], prefix[1] if prefix else "", [])

    def handle_endtag(self, tag):
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                ignored = self._stack[i][1]
                del self._stack[i:]
                break
        else:
            return
        if ignored:
            return
        if self._heading and tag == self._heading[0]:
            name = _text(self._heading[1])
            self._heading = None
            if tag == "h1":
                self.headings.add(name)
            elif tag == "h4":
                self._section = name
        if tag == "p" and self._region_heading is not None:
            self._region = _text(self._region_heading)
            self._region_heading = None
        if self._cell is None:
            return
        if tag == "strong" and self._strong is not None:
            self._cell["labels"].append(_text(self._strong))
            self._strong = None
        if tag == "a" and self._anchor is not None:
            href, prefix, parts = self._anchor
            self._cell["links"].append((href, prefix, _text(parts)))
            self._anchor = None
        if tag == "td":
            if len(self._cell["labels"]) == 1:
                self.rows.append((self._section, self._cell["labels"][0], self._cell["links"]))
            self._cell = self._strong = self._anchor = None

    def handle_data(self, data):
        if self._stack and self._stack[-1][1]:
            return
        if self._heading is not None:
            self._heading[1].append(data)
        if self._region_heading is not None:
            self._region_heading.append(data)
        if self._cell is not None:
            self._cell["text"].append(data)
        if self._strong is not None:
            self._strong.append(data)
        if self._anchor is not None:
            self._anchor[2].append(data)


def _fetch() -> tuple[str, bytes, str | None]:
    request = Request(URL, headers={"User-Agent": "Pharos-Vendor-Contacts/1.0", "Accept": "text/html",
                                    "Cache-Control": "no-cache"})
    with build_opener(_NoRedirects()).open(request, timeout=12) as response:
        if response.status != 200 or response.geturl() != URL or response.headers.get_content_type() != "text/html":
            raise ValueError("Unexpected publisher URL or content type.")
        return response.geturl(), response.read(MAX_BYTES + 1), response.headers.get("Age")


def lookup_vendor_contacts(*, fetch=_fetch) -> dict:
    """Read the fixed publisher page. Never sends a message or exposes named staff."""
    result = {
        "publisher": "Multiquip", "market_scope": "United States and Canada",
        "source_url": URL, "retrieved_at": None, "source_sha256": None,
        "contacts": [], "conflicts": [],
        "limitations": [
            "Published company channels only; reachability, identity for a specific bid and routing were not independently tested.",
            "No contact attempt, current order eligibility, local dealer verification or stock check was performed.",
            "Raw directory HTML is not retained because it also contains named staff contacts.",
        ],
    }
    try:
        final, body, age_header = fetch()
        if final != URL or not isinstance(body, bytes) or len(body) > MAX_BYTES:
            raise ValueError("Unexpected response.")
    except (HTTPException, OSError, ValueError) as exc:
        return {**result, "source_status": "unavailable", "reason": type(exc).__name__}

    now = datetime.now(timezone.utc).replace(microsecond=0)
    result.update(retrieved_at=now.isoformat(), source_sha256=hashlib.sha256(body).hexdigest())
    if age_header is not None and not re.fullmatch(r"[0-9]{1,9}", age_header):
        return {**result, "source_status": "needs_review", "reason": "Invalid publisher cache-age header."}
    age = int(age_header) if age_header is not None else 0
    if age >= MAX_AGE_SECONDS:
        return {**result, "source_status": "needs_review", "reason": "Publisher response exceeded the freshness window."}
    result.update(response_age_seconds=age if age_header is not None else None,
                  recheck_after=(now + timedelta(seconds=MAX_AGE_SECONDS - age)).isoformat())
    page = _Directory(body)
    if page.headings != {"General Contacts"}:
        return {**result, "source_status": "needs_review", "reason": "Expected exact publisher directory heading."}

    candidates: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    conflicts: set[tuple[str, str]] = set()
    for section, role, links in page.rows:
        roles = _ROLES.get(section, {})
        if role not in roles:
            continue
        for href, prefix, anchor in links:
            if prefix == "Tel":
                value = _phone(anchor)
                kind = "phone"
                target = _phone(href[4:]) if href.startswith("tel:") else None
            elif prefix == "Email" and roles[role] is not None:
                kind = "email"
                value = anchor.casefold() if anchor.casefold() == roles[role] else None
                target = href[7:].split("?", 1)[0].casefold() if href.startswith("mailto:") else None
            else:
                continue
            if value and value == target:
                marker = f"{prefix}:"
                candidates[role, kind][value] = marker + " " + anchor
            else:
                conflicts.add((role, kind))
    for (role, kind), values in sorted(candidates.items()):
        if len(values) != 1:
            conflicts.add((role, kind))
        if (role, kind) in conflicts:
            continue
        value, quote = next(iter(values.items()))
        result["contacts"].append({"role": role, "kind": kind, "value": value, "role_quote": role, "quote": quote,
                                   "basis": "published_on_official_company_page"})
    result["conflicts"] = [{"role": role, "kind": kind} for role, kind in sorted(conflicts)]
    result["source_status"] = "published_channels_observed" if result["contacts"] else "needs_review"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("publisher", choices=("multiquip",))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    report = lookup_vendor_contacts()
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
    return 0 if report["contacts"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
