"""Map selected MCP fixture claims to specific source lines, then check the live tool response."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pharos.extract import verify_quote
from pharos.mcp_bid_fixture_claims import audit_bid_fixture


@dataclass(frozen=True)
class FixtureSource:
    name: str
    raw: bytes
    role: str | None = None

    def line(self, prefix: str) -> tuple[int, str]:
        matches = [(i, line) for i, line in enumerate(self.raw.decode().splitlines(), 1) if line.startswith(prefix)]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one line starting {prefix!r} in {self.name}")
        return matches[0]


def _number(line: str, unit: str) -> int:
    match = re.fullmatch(r"[\w (),]+: (?:not less than )?([0-9][0-9,]*) " + unit, line)
    if match is None:
        raise ValueError(f"Unexpected fixture-specific {unit} syntax: {line}")
    return int(match[1].replace(",", ""))


def _match(collection: list[dict], key: str, value: Any) -> dict:
    matches = [item for item in collection if item.get(key) == value]
    return matches[0] if len(matches) == 1 else {}


def _source_row(
    claim: str, source: FixtureSource, prefix: str, expected: Any, actual: Any, citations: list[dict],
) -> dict:
    number, line = source.line(prefix)
    digest = hashlib.sha256(source.raw).hexdigest()
    locator = {"page": 1, "role": source.role, "verified": True, "provenance_kind": "local_document_quote"} if source.role else {"line": number}
    if source.role:
        declared = [raw.partition(":")[2].strip() for raw in source.raw.decode().splitlines()
                    if raw.startswith("Revision:")]
        if len(declared) > 1:
            raise ValueError(f"Ambiguous revision in {source.name}")
        locator["revision"] = declared[0] if declared else None
    matching = [
        item for item in citations
        if item.get("document") == source.name and item.get("sha256") == digest and item.get("quote")
        and all(item.get(key) == value for key, value in locator.items())
        and item["quote"].strip() == line.strip()
        and verify_quote(source.raw.decode(), item["quote"])
    ]
    mismatches = []
    if type(actual) is bool or actual != expected:
        mismatches.append("value_mismatch")
    if len(matching) != 1:
        mismatches.append("missing_or_wrong_source_line" if not matching else "duplicate_supporting_citation")
    return {"claim": claim, "status": "mismatch" if mismatches else "supported", "expected": expected,
            "actual": actual, "source": {"document": source.name, "sha256": digest,
                                          **locator, "supporting_line": number, "text": line},
            "mismatches": mismatches}


_UNAVAILABLE = {
    "check_elevator_load": "Fixture supplies normalized weight values and source names, not original documents.",
    "estimate_arrival": "Fixture supplies normalized lead-time values and source names only.",
    "assess_delivery_risk": "Fixture supplies normalized order and schedule values, not original records.",
    "assess_stage_path": "Fixture supplies normalized schedule values and source names only.",
    "level_recovery_quote": "Fixture supplies normalized requirement and offer rows without original documents.",
    "discover_vendors": "Fixture supplies a synthetic vendor registry, not independently retained vendor records.",
    "prequalify_vendor": "Fixture supplies caller-provided excerpts, not the original qualification documents.",
}


def _audit(name: str, args: dict, output: dict, root: Path) -> dict:
    """Compare selected values against bundled source bytes; never infer unsampled claims."""
    if name in _UNAVAILABLE:
        return {"status": "unavailable", "reason": _UNAVAILABLE[name], "claims": []}
    rows = []

    def retained(filename, role):
        return FixtureSource(filename, (root / args["package_dir"] / filename).read_bytes(), role)

    def inline(role, docs):
        items = [entry for entry in docs if entry.get("role") == role]
        if len(items) != 1 or not isinstance(items[0].get("text"), str):
            raise ValueError(f"Expected one inline {role} excerpt in the smoke fixture.")
        return FixtureSource(f"{role}.txt", items[0]["text"].encode(), role)

    def numeric(label, source, prefix, unit, actual, citations):
        _, line = source.line(prefix)
        rows.append(_source_row(label, source, prefix, _number(line, unit), actual, citations))

    if name == "level_bids":
        rows = audit_bid_fixture(args, output, root)
    elif name == "compare_substitution":
        claim = _match(output.get("fields", []), "field", "rated_kva")
        for role, prefix in [("spec", "Rated power (ONAN):"), ("original", "Rated capacity:"),
                             ("alternate", "Rated capacity:")]:
            parsed = claim.get(role) or {}
            numeric(f"{role} rated power (kVA)", retained(f"{role}.txt", role), prefix, "kVA",
                    parsed.get("value"), parsed.get("evidence", []))
    elif name in {"check_submittal", "recovery_brief", "find_alternatives"}:
        if name == "find_alternatives":
            spec, offered = (inline(role, args["documents"]) for role in ("spec", "library"))
            model = offered.line("Model:")[1].partition(":")[2].strip()
            candidate = _match(output.get("candidates", []), "model", model)
            claim = _match(candidate.get("requirements", []), "field", "rated_kva")
            prefixes = ("Transformer rating:", "Transformer rating:")
        else:
            spec, offered = retained("spec.txt", "spec"), retained("alternate.txt", "alternate")
            field = "requirements" if name == "check_submittal" else "requirement_checks"
            claim = _match(output.get(field, []), "field", "rated_kva")
            prefixes = ("Rated power (ONAN):", "Rated capacity:")
        numeric("required power (kVA)", spec, prefixes[0], "kVA", claim.get("requirement"),
                claim.get("requirement_evidence", []))
        numeric("offered power (kVA)", offered, prefixes[1], "kVA", claim.get("submittal_value"),
                claim.get("submittal_evidence", []))
    elif name == "screen_consequences":
        lift = _match(output.get("findings", []), "key", "weight:elevator")
        calc = lift.get("computed") or {}
        numeric("elevator lift limit (kg)", retained("logistics.txt", "logistics"),
                "Freight elevator capacity:", "kg", calc.get("limit_kg"), lift.get("requirement_evidence", []))
        numeric("heaviest shipping section (kg)", retained("alternate.txt", "alternate"),
                "Heaviest shipping section:", "kg", calc.get("section_kg"), lift.get("supplier_evidence", []))
    elif name == "preview_expedite":
        request = args["request"]
        source = FixtureSource(request["source"], request["text"].encode())
        option = output.get("option") or {}
        prefix = "On-site readiness: project week "
        week = int(source.line(prefix)[1].removeprefix(prefix))
        citations = output.get("citations") or {}
        readiness = _source_row("earliest on-site project week", source, prefix, week, option.get("new_week"),
                                [citations.get("readiness", {})])
        rows.append(readiness)
        prefix = "Expedite premium: "
        currency, amount = source.line(prefix)[1].removeprefix(prefix).split()
        premium = option.get("premium") or {}
        cost = _source_row("expedite premium", source, prefix,
                           {"currency": currency, "amount": int(amount)},
                           {"currency": premium.get("currency"), "amount": premium.get("amount")},
                           [citations.get("premium", {})])
        rows.append(cost)
        for row, reference in ((readiness, option.get("source")), (cost, premium.get("source"))):
            location = row["source"]
            if reference != f"{source.name}, line {location['line']}: {location['text']}":
                row["status"] = "mismatch"
                row["mismatches"].append("wrong_claim_source_reference")
    else:
        return {"status": "unavailable", "reason": "No source-claim mapping reviewed for this tool.", "claims": []}
    return {"status": "mismatch" if any(row["mismatches"] for row in rows) else "supported", "claims": rows}


def audit_source_claims(name: str, args: dict, output: dict, root: Path) -> dict:
    try:
        return _audit(name, args, output, root)
    except (OSError, ValueError, KeyError) as error:
        return {"status": "fixture_invalid", "reason": str(error), "claims": []}
