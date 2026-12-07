"""Read a public UFGS template with blank project ratings, against a synthetic alternate."""
import hashlib
import json
import sys
from pathlib import Path

from pharos import core
from pharos.blind_eval import source_fingerprint
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


ROOT = Path(__file__).resolve().parent.parent
URL = "https://www.wbdg.org/FFC/DOD/UFGS/UFGS%2026%2011%2016.pdf"
SHA256 = "ec7ae79be7af3c18f11a23ae90f119db4a78deb0cab7ab8b55e15200dc66945b"
# Pages 23 and 27 leave these project requirements blank. Numeric values in
# editor notes, voltage examples, and efficiency tables are not selections.
EXPECTED_UNSET = ("rated_kva", "primary_voltage_v", "secondary_voltage_v", "impedance_pct")


def main(pdf: Path) -> None:
    actual_hash = hashlib.sha256(pdf.read_bytes()).hexdigest()
    if actual_hash != SHA256:
        raise SystemExit(f"Unexpected PDF hash {actual_hash}. Use the pinned revision.")
    docs = [
        DocumentInput(role="spec", name="UFGS 26 11 16.pdf", path=str(pdf)),
        DocumentInput(role="alternate", path=str(ROOT / "samples/buyer/target-tradeoff/alternate.txt")),
    ]
    result = core.compare_substitution(CaseInput(documents=docs), Store(":memory:"))
    # Every expected check remains in the denominator even if a field is absent.
    by_field = {row.field: row.spec for row in result.fields}
    checks = {}
    for key in EXPECTED_UNSET:
        value = by_field.get(key)
        checks[key] = {
            "expected": "no binding project value",
            "actual_status": value.status if value else None,
            "observed_value": value.value if value else None,
            "evidence_pages": [item.page for item in value.evidence] if value else [],
            "passed": value is not None and value.value is None and value.status != "documented",
        }
    print(json.dumps({
        "source": URL,
        "sha256": SHA256,
        "labels_based_on": "Unfilled project ratings on pp. 23 and 27",
        "fingerprint": source_fingerprint(),
        "passed": sum(row["passed"] for row in checks.values()),
        "total": len(checks),
        "checks": checks,
        "meta": result.meta.model_dump(),
    }, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
