"""Indexed, exact-model primary data for the opted-in transformer catalogue search."""

import json
import re
from importlib.resources import files

from .extract import FIELD_UNITS
from .ingest import Page, ParsedDocument
from .schemas import Evidence, FieldValue


def _brand_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def _sources() -> list[dict]:
    return json.loads(files("pharos").joinpath("public_equivalents.json").read_text(encoding="utf-8"))


def indexed_manufacturer_reports() -> list[dict]:
    """Expose manufacturer leads from the same exact-model index, with no availability claims."""
    return [dict(publisher=source["manufacturer"], products=[
        dict(model=row["model"], title=row.get("identity_quote", row["quote"]), source_url=source["document"],
             source_sha256=source["sha256"], retrieved_at=source["retrieved_at"])
        for row in source["models"]
    ]) for source in _sources()]


_CONSTRUCTION = re.compile(r"\b(?:dry[ -]type|ventilated)\b", re.I)
_PHASES = re.compile(r"\b(?:3|three)[ -]phase\b", re.I)
_OTHER_CONSTRUCTION = re.compile(r"\b(?:liquid[ -]filled|oil[ -](?:filled|immersed)|(?:1|single)[ -]phase)\b", re.I)
_NEGATION = re.compile(r"\b(?:no|not|never|reject(?:ed)?|prohibit(?:ed)?|exclude(?:d)?)\b", re.I)


def review_scope(spec: ParsedDocument, fields: dict[str, FieldValue]) -> list[str]:
    """A nominal voltage match alone does not establish the indexed configuration."""
    lines = [line for p in spec.pages if p.status == "ok" for line in p.text.splitlines()]
    issues = []
    for pattern, label in ((_CONSTRUCTION, "dry-type construction"), (_PHASES, "three-phase operation")):
        matches = [line for line in lines if pattern.search(line)]
        if not matches or any(_NEGATION.search(line) for line in matches):
            issues.append(f"Confirm that the buyer requires {label}.")
    if any(_OTHER_CONSTRUCTION.search(line) for line in lines):
        issues.append("Resolve the specification's other construction or phase references before selecting a dry-type three-phase model.")

    for field, pattern, label in (
        ("primary_voltage_v", r"\b480\s*(?:V(?:ac)?\s*)?(?:D\b|delta\b|Δ)", "480 V delta primary connection"),
        ("secondary_voltage_v", r"\b208\s*Y\s*/\s*120\b", "208Y/120 V secondary connection"),
    ):
        value = fields.get(field)
        if not value or not any(re.search(pattern, ev.quote, re.I) for ev in value.evidence):
            issues.append(f"Confirm the required {label}; the voltage magnitude alone does not establish it.")
    return issues


def transformer_catalogue(exclude_manufacturers: list[str]):
    """Yield source excerpts and normalized ratings; no verdicts are stored in the index."""
    excluded = {_brand_key(name) for name in exclude_manufacturers}
    for source in _sources():
        brand = source["manufacturer"]
        if excluded.intersection(_brand_key(name) for name in [brand, *source["aliases"]]):
            continue
        url, digest, page = source["document"], source["sha256"], source["page"]
        for row in source["models"]:
            model, model_quote = row["model"], row["quote"]
            identity = row.get("identity_quote", model_quote)
            statements = {**source["ratings"], "rated_kva": (row["rated_kva"], model_quote)}

            def evidence(quote: str) -> Evidence:
                return Evidence(document=url, role="library", sha256=digest, page=page, quote=quote)

            field_values = {
                key: FieldValue(field=key, status="documented", value=value, unit=FIELD_UNITS[key],
                                evidence=[evidence(line) for line in dict.fromkeys((quote, model_quote, identity))], confidence=0.9)
                for key, (value, quote) in statements.items()
            }
            field_values["manufacturer"] = FieldValue(field="manufacturer", status="documented", value=brand)
            excerpt = "\n".join(dict.fromkeys([identity, *(quote for _, quote in statements.values())]))
            doc = ParsedDocument(role="library", name=url, sha256=digest, kind="pdf",
                                 pages=[Page(number=page, text=excerpt)])
            yield doc, [(f"p.{page}, exact model {model}", field_values, model)]
