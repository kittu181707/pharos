"""Audit citation text and verdict outcomes on the sealed submittal regression."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from pharos import core
from pharos.blind_eval import _docs
from pharos.ingest import load_document
from pharos.schemas import CaseInput
from pharos.store import Store

ABSTENTIONS = {"missing", "unreadable", "conflicting", "needs_review"}


def audit(dataset: Path):
    outcomes, buckets = Counter(), {}
    citations, failures = Counter(), []
    for path in sorted(dataset.glob("*/labels.json")):
        label = json.loads(path.read_text(encoding="utf-8"))
        if label["kind"] != "check_submittal":
            continue
        inputs = _docs(path.parent)
        first_hand = {}
        for item in inputs:
            doc = load_document(item)
            source_hash = hashlib.sha256(Path(item.path).read_bytes()).hexdigest()
            for page in doc.pages:
                first_hand[doc.name, doc.role, doc.effective_revision, source_hash, page.number] = page.raw_text or page.text
        result = core.check_submittal(CaseInput(documents=inputs, offered_model=label.get("offered_model")),
                                      Store(":memory:"))
        expected = label["expected"]["verdicts"]
        reported = {row.field: row for row in result.requirements}
        for field, want in expected.items():
            row = reported.get(field)
            got = row.verdict if row else None
            outcomes["labels"] += 1
            outcomes["exact"] += got == want
            outcomes["abstentions"] += got in ABSTENTIONS
            outcomes["missing_outputs"] += got is None
            outcomes["expected_abstentions"] += want in ABSTENTIONS
            outcomes["false_approvals"] += got == "complies" and want != "complies"
            outcomes["false_rejections"] += got == "deviates" and want == "complies"
            if row:
                bucket = buckets.setdefault(f"{row.confidence:.2f}", Counter(total=0, exact=0))
                bucket.update(total=1, exact=int(got == want))
        for row in result.requirements:
            for ev in row.requirement_evidence + row.submittal_evidence:
                citations["total"] += 1
                page = first_hand.get((ev.document, ev.role, ev.revision, ev.sha256, ev.page))
                # Native reading order is checked here. Composite evidence joins segments explicitly.
                valid = page is not None and all(
                    " ".join(part.split()) in " ".join(page.split())
                    for part in ev.quote.split(" | ")
                )
                citations["native_text_match"] += valid
                if not valid:
                    failures.append({"case": path.parent.name, "field": row.field,
                                     "document": ev.document, "page": ev.page, "quote": ev.quote})
    if not outcomes["labels"]:
        raise ValueError("No sealed submittal labels were found.")
    return {
        "outcomes": dict(outcomes),
        "citation_native_text": dict(citations),
        "citation_native_text_misses": failures,
        "evidence_score_buckets": buckets,
        "score_interpretation": "Evidence scores are not probability estimates. Bucket outcomes are descriptive only.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", nargs="?", type=Path, default=Path("eval/sealed/independent-round1"))
    args = parser.parse_args()
    print(json.dumps(audit(args.dataset), indent=2, ensure_ascii=True))
