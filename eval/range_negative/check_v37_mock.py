"""Run exact deterministic and injected-response controls on a local Pharos checkout."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from pharos.extract import extract_document
from pharos.ingest import parse_bytes
from pharos.llm_extract import augment
from pharos.telemetry import measurement


class Injected:
    def __init__(self, field, value, unit, quote):
        self.reply = json.dumps({field: {"value": value, "unit": unit, "page": 1, "quote": quote}})
        self.quote = quote
        self.calls = 0

    def complete(self, _system, ask):
        assert self.quote in ask
        self.calls += 1
        return self.reply


def check():
    data = Path(__file__).with_name("range-negative-fixture.json").read_bytes()
    proposals = {
        "en-dash-dispatch-range": (13, "weeks", 1, "model_evidence_rejected"),
        "written-dispatch-range": (6, "months", 1, "model_evidence_rejected"),
        "conditional-dispatch": (17, "weeks", 1, "model_evidence_rejected"),
        "contradictory-equipment-weight": (3650, "kg", 1, None),
        "missing-primary-rating": (24, "V", 1, "model_evidence_rejected"),
        "unambiguous-scalar-control": (19, "weeks", 1, "model_review_candidate"),
    }
    rows = []
    for case in json.loads(data)["cases"]:
        case_id, name = case["id"], case["field"]
        value, unit, line, event = proposals[case_id]
        quote = case["text"].splitlines()[line]
        doc = parse_bytes("synthetic.txt", case["text"].encode(), "alternate")
        field = extract_document(doc)[name]
        before = (field.status, field.value)
        assert before == ("conflicting" if event is None else "not_stated", None)

        client = Injected(name, value, unit, quote)

        output = SimpleNamespace()
        with measurement() as finish:
            notes = augment(doc, {name: field}, client)
            finish(output)
        candidate = (field.detail or {}).get("review_candidate")
        guardrails = output.meta.guardrail_log
        expected_candidate = case["expected"]
        assert (field.status, field.value) == before
        assert client.calls == int(event is not None)
        if event is None:
            assert not guardrails and not notes and candidate is None
            outcome = "not_routed_authoritative_conflict"
        else:
            assert guardrails.get(event) == 1
            if expected_candidate is None:
                assert candidate is None and notes
                outcome = "injected_non_null_rejected"
            else:
                assert candidate["value"] == expected_candidate
                assert candidate["status"] == "needs_review" and candidate["evidence"]["verified"] is True
                outcome = "verified_review_only"
        rows.append({"id": case_id, "field": name, "provider_calls": client.calls, "guardrails": guardrails,
                     "injected_proposal": value if client.calls else None,
                     "authoritative_status": field.status, "authoritative_value": field.value,
                     "review_value": candidate["value"] if candidate else None, "outcome": outcome})
    print(json.dumps({"fixture_sha256": hashlib.sha256(data).hexdigest(), "rows": rows}, indent=2))


if __name__ == "__main__":
    check()
