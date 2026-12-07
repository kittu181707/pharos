"""Audit selected bid responses against independent fields in the shipped synthetic fixture."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

_FIXTURE = "samples/buyer/commercial-bids.json"
_AMOUNT = re.compile(r"([^:]+): ([0-9]+(?:,[0-9]{3})*) ([A-Z]{3})")


def _unique(rows, predicate):
    matches = [(i, row) for i, row in enumerate(rows) if predicate(row)]
    if len(matches) != 1:
        raise ValueError("Expected exactly one bid fixture row for the mapped scope.")
    return matches[0]


def _money(evidence, label, normalized, currency):
    match = _AMOUNT.fullmatch(evidence["quote"])
    if not match or match[1] != label:
        raise ValueError(f"Fixture quote does not identify {label!r}.")
    amount = str(int(match[2].replace(",", "")))
    if amount != normalized or match[3] != currency:
        raise ValueError(f"Normalized fixture fields disagree with {label!r} excerpt.")
    return {"amount": amount, "currency": match[3]}


def audit_bid_fixture(args: dict, output: dict, root: Path) -> list[dict]:
    raw = (root / _FIXTURE).read_bytes()
    packet = json.loads(raw)
    if args.get("request") != packet:
        raise ValueError("MCP request does not match the retained commercial bid fixture.")
    digest = hashlib.sha256(raw).hexdigest()
    rows = []

    def report(claim, vendor, path, excerpt, expected, actual, evidence, *, extra=None, scope=True):
        mismatches = []
        if not scope:
            mismatches.append("wrong_claim_scope")
        if actual != expected:
            mismatches.append("value_mismatch")
        if any(evidence.get(key) != excerpt[key] for key in ("document", "page", "quote")):
            mismatches.append("missing_or_wrong_fixture_excerpt")
        rows.append({
            "claim": claim, "vendor": vendor, "status": "mismatch" if mismatches else "supported",
            "expected": expected, "actual": actual, "mismatches": mismatches,
            "source": {"support_kind": "bundled_buyer_excerpt", "fixture": _FIXTURE,
                       "fixture_sha256": digest, "json_pointer": path, "declared_excerpt": excerpt,
                       **(extra or {})},
        })

    def fixture_bid(vendor):
        index, bid = _unique(packet["bids"], lambda b: b["vendor"] == vendor)
        matches = [row for row in output.get("reviews", []) if (row.get("bid") or {}).get("vendor") == vendor]
        return index, bid, matches[0] if len(matches) == 1 else {}

    for vendor in ("Barton", "Cinder"):
        index, bid, review = fixture_bid(vendor)
        declared = bid["subtotal_evidence"]
        expected = _money(declared, "Quoted subtotal", bid["quoted_subtotal"], bid["currency"])
        observed = review.get("bid") or {}
        report("quoted subtotal (not an adjusted award price)", vendor, f"/bids/{index}/subtotal_evidence",
               declared, expected, {"amount": observed.get("quoted_subtotal"), "currency": observed.get("currency")},
               observed.get("subtotal_evidence") or {}, scope=bool(review))

    scope_index, requirement = _unique(packet["requirements"], lambda r: r["id"] == "freight")
    if (requirement["item"], requirement["quantity"], requirement["unit"], requirement["evidence"]["quote"]) != (
        "Delivery to site", "1", "lot", "One delivery, freight to site included",
    ):
        raise ValueError("Fixture freight requirement no longer supports the mapped scope.")
    out_req = [row for row in output.get("requirements", []) if row.get("id") == "freight"]
    buyer_scope_ok = len(out_req) == 1 and all(out_req[0].get(k) == requirement[k] for k in (
        "item", "quantity", "unit", "evidence",
    ))
    for vendor in ("Aster", "Barton"):
        index, bid, review = fixture_bid(vendor)
        line_index, line = _unique(bid["lines"], lambda line: line["id"] == "freight")
        declared = line["evidence"]
        if vendor == "Aster":
            if (line["status"], line["extended_price"], declared["quote"]) != (
                "excluded", None, "Freight to site excluded; buyer arranges collection.",
            ):
                raise ValueError("Fixture excerpt no longer corroborates Aster's freight exclusion.")
            expected = {"status": "excluded", "line_status": "excluded", "amount": None}
        else:
            if line["status"] != "included":
                raise ValueError("Fixture no longer states that Barton includes freight.")
            price = _money(declared, requirement["item"], line["extended_price"], bid["currency"])
            expected = {"status": "included", "line_status": "included", **price}

        freight = (review.get("rows") or {}).get("freight") or {}
        observed_line = freight.get("line") or {}
        actual = {"status": freight.get("status"), "line_status": observed_line.get("status"),
                  "amount": observed_line.get("extended_price")}
        if "currency" in expected:
            actual["currency"] = (review.get("bid") or {}).get("currency")
        report("delivery-to-site scope and quoted line price", vendor, f"/bids/{index}/lines/{line_index}/evidence",
               declared, expected, actual, observed_line.get("evidence") or {},
               scope=buyer_scope_ok and observed_line.get("id") == "freight",
               extra={"buyer_scope_json_pointer": f"/requirements/{scope_index}/evidence",
                      "buyer_scope_excerpt": requirement["evidence"]})
    return rows
