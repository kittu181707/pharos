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


def indexed_manufacturer_reports(equipment_type: str = "transformer") -> list[dict]:
    """Expose manufacturer leads from the same exact-model index, with no availability claims."""
    return [dict(publisher=source["manufacturer"], products=[
        dict(model=row["model"], title=row.get("identity_quote", row["quote"]), source_url=source["document"],
             source_sha256=source["sha256"], retrieved_at=source["retrieved_at"])
        for row in source["models"]
    ]) for source in _sources() if not equipment_type or source.get("equipment_type", "transformer") == equipment_type]


_CONSTRUCTION = re.compile(r"\b(?:dry[ -]type|ventilated)\b", re.I)
_PHASES = re.compile(r"\b(?:3|three)[ -]phase\b", re.I)
_OTHER_CONSTRUCTION = re.compile(r"\b(?:liquid[ -]filled|oil[ -](?:filled|immersed)|pad[ -]?mount(?:ed)?|(?:1|single)[ -]phase)\b", re.I)
_LIQUID_PADMOUNT = re.compile(r"\b(?:liquid[ -]filled|oil[ -](?:filled|immersed)|pad[ -]?mount(?:ed)?)\b", re.I)
_NEGATION = re.compile(r"\b(?:no|not|never|reject(?:ed)?|prohibit(?:ed)?|exclude(?:d)?)\b", re.I)


def _requested_transformer_class(spec: ParsedDocument | None) -> str | None:
    if spec is None:
        return None
    text = "\n".join(p.text for p in spec.pages if p.status == "ok")
    wants_liquid = bool(_LIQUID_PADMOUNT.search(text))
    wants_dry = bool(_CONSTRUCTION.search(text))
    if wants_liquid and not wants_dry:
        return "liquid_pad_mount_transformer"
    if wants_dry and not wants_liquid:
        return "dry_type_transformer"
    return None


def review_scope(spec: ParsedDocument, fields: dict[str, FieldValue], *, equipment_type: str = "transformer") -> list[str]:
    """A nominal voltage match alone does not establish the indexed configuration."""
    if equipment_type != "transformer":
        return []
    req_class = _requested_transformer_class(spec)
    if req_class == "liquid_pad_mount_transformer":
        return []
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


def product_catalogue(
    equipment_type: str,
    exclude_manufacturers: list[str],
    *,
    spec: ParsedDocument | None = None,
):
    """Yield source excerpts and normalized ratings for the matching equipment class."""
    excluded = {_brand_key(name) for name in exclude_manufacturers}
    req_class = _requested_transformer_class(spec) if equipment_type == "transformer" else None
    for source in _sources():
        src_eq = source.get("equipment_type", "transformer")
        if src_eq != equipment_type:
            continue
        src_class = source.get("product_class", "dry_type_transformer")
        if req_class is not None and src_class != req_class:
            continue
        brand = source["manufacturer"]
        if excluded.intersection(_brand_key(name) for name in [brand, *source["aliases"]]):
            continue
        url, digest, page = source["document"], source["sha256"], source["page"]
        for row in source["models"]:
            model, model_quote = row["model"], row["quote"]
            identity = row.get("identity_quote", model_quote)
            statements = dict(source["ratings"])
            if "rated_kva" in row:
                statements["rated_kva"] = (row["rated_kva"], model_quote)

            def evidence(quote: str) -> Evidence:
                return Evidence(document=url, role="library", sha256=digest, page=page, quote=quote)

            field_values = {
                key: FieldValue(field=key, status="documented", value=value, unit=FIELD_UNITS.get(key),
                                evidence=[evidence(line) for line in dict.fromkeys((quote, model_quote, identity))], confidence=0.9)
                for key, (value, quote) in statements.items()
            }
            field_values["manufacturer"] = FieldValue(field="manufacturer", status="documented", value=brand)
            field_values["_product_class"] = FieldValue(field="_product_class", status="documented", value=src_class)
            excerpt = "\n".join(dict.fromkeys([identity, *(quote for _, quote in statements.values())]))
            doc = ParsedDocument(role="library", name=url, sha256=digest, kind="pdf",
                                 pages=[Page(number=page, text=excerpt)])
            yield doc, [(f"p.{page}, exact model {model}", field_values, model)]


def transformer_catalogue(exclude_manufacturers: list[str]):
    """Backward-compatible transformer-only catalogue iterator."""
    return product_catalogue("transformer", exclude_manufacturers)
