"""Tests for Decision Provenance DAG, Fabrication Audit, SLOs, Security Probe, and Extended Benchmark."""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from eval.benchmark_extended import run_extended_benchmark
from pharos import core
from pharos.bids import BidEvidence, BidLevelRequest, BidLine, BidRequirement, CommercialBid, level_bids
from pharos.provenance import build_decision_provenance, run_fabrication_audit
from pharos.reliability import SLOConfig, SLOTracker, evaluate_slo_compliance, run_local_security_probe
from pharos.schemas import CaseInput
from pharos.store import Store

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "samples" / "dev" / "dev-01-oakridge"


def test_decision_provenance_dag_traces_end_to_end():
    st = Store(":memory:")
    inp = CaseInput(case_id="prov-test", package_dir=str(SAMPLE_DIR))
    submittal = core.check_submittal(inp, st)
    compare = core.compare_substitution(inp, st)
    screen = core.screen_consequences(inp, st)
    decision = core.decide_and_ask(inp, st)

    graph = build_decision_provenance(
        decision,
        submittal_check=submittal,
        screen_result=screen,
        compare_result=compare,
    )

    assert graph.case_id == "prov-test"
    assert graph.is_acyclic() is True
    assert graph.recommendation_id == "recommendation:final"

    kinds = {n.kind for n in graph.nodes}
    assert {"source_document", "extracted_fact", "specialist_tool", "guardrail_check", "recommendation"} <= kinds

    ancestors = graph.trace_back(graph.recommendation_id)
    ancestor_kinds = {n.kind for n in ancestors}
    assert "source_document" in ancestor_kinds
    assert "extracted_fact" in ancestor_kinds
    assert "specialist_tool" in ancestor_kinds
    assert "guardrail_check" in ancestor_kinds

    fact_nodes = [n for n in ancestors if n.kind == "extracted_fact"]
    assert any(n.quote and n.sha256 and n.page for n in fact_nodes)


def _sample_bid_request() -> tuple[BidLevelRequest, dict[str, str]]:
    req_quote = "Item 1: 2500 kVA Pad-Mounted Transformer, qty 2 each"
    v1_quote = "Base bid Acme Power: 2 each 2500 kVA transformer, $100,000.00, valid 2026-12-31"
    v2_quote = "Base bid Beacon Electric: 2 each 2500 kVA transformer, $105,000.00, valid 2026-12-31"
    texts = {
        "rfq.pdf": req_quote,
        "acme_bid.pdf": v1_quote,
        "beacon_bid.pdf": v2_quote,
    }
    req = BidLevelRequest(
        decision_as_of=date(2026, 6, 1),
        currency="USD",
        requirements=[
            BidRequirement(
                id="T1",
                item="2500 kVA Pad-Mounted Transformer",
                quantity=Decimal("2"),
                unit="each",
                evidence=BidEvidence(document="rfq.pdf", page=1, quote=req_quote),
            )
        ],
        bids=[
            CommercialBid(
                vendor="Acme Power",
                currency="USD",
                quoted_subtotal=Decimal("100000.00"),
                subtotal_evidence=BidEvidence(document="acme_bid.pdf", page=1, quote=v1_quote),
                valid_through=date(2026, 12, 31),
                validity_evidence=BidEvidence(document="acme_bid.pdf", page=1, quote=v1_quote),
                lines=[
                    BidLine(
                        id="T1",
                        status="included",
                        quantity=Decimal("2"),
                        unit="each",
                        extended_price=Decimal("100000.00"),
                        evidence=BidEvidence(document="acme_bid.pdf", page=1, quote=v1_quote),
                    )
                ],
            ),
            CommercialBid(
                vendor="Beacon Electric",
                currency="USD",
                quoted_subtotal=Decimal("105000.00"),
                subtotal_evidence=BidEvidence(document="beacon_bid.pdf", page=1, quote=v2_quote),
                valid_through=date(2026, 12, 31),
                validity_evidence=BidEvidence(document="beacon_bid.pdf", page=1, quote=v2_quote),
                lines=[
                    BidLine(
                        id="T1",
                        status="included",
                        quantity=Decimal("2"),
                        unit="each",
                        extended_price=Decimal("105000.00"),
                        evidence=BidEvidence(document="beacon_bid.pdf", page=1, quote=v2_quote),
                    )
                ],
            ),
        ],
    )
    return req, texts


def test_fabrication_audit_passes_clean_and_flags_injected_claims():
    req, texts = _sample_bid_request()
    leveled = level_bids(req)

    clean = run_fabrication_audit(
        leveled,
        source_texts=texts,
        allowed_vendors=["Acme Power", "Beacon Electric"],
    )
    assert clean.passed is True
    assert clean.unanchored_count == 0

    tampered = leveled.model_dump(mode="python")
    tampered["reviews"][0]["bid"]["vendor"] = "Phantom Power Corp"
    tampered["reviews"][0]["bid"]["lines"][0]["evidence"]["quote"] = "Fabricated quote never seen in PDF"
    tampered["offered_model"] = "TX-9999-FAKE"

    flagged = run_fabrication_audit(
        tampered,
        source_texts=texts,
        allowed_vendors=["Acme Power", "Beacon Electric"],
        allowed_models=["TX-2500"],
    )
    assert flagged.passed is False
    categories = {f.category for f in flagged.flags}
    assert {"vendor", "quote", "model_number"} <= categories


def test_slo_tracker_and_breach_detection():
    tracker = SLOTracker(SLOConfig(p50_ms=100.0, p95_ms=200.0, p99_ms=300.0, min_availability=0.95))
    for ms in (10.0, 20.0, 30.0, 40.0, 50.0):
        tracker.record("decide_and_ask", ms, ok=True)
    ok_report = tracker.evaluate()
    assert ok_report.compliant is True
    assert ok_report.availability == 1.0
    assert ok_report.false_approvals == 0

    breach_report = evaluate_slo_compliance(
        [
            {"tool": "decide_and_ask", "latency_ms": 600.0, "ok": True, "false_approval": False},
            {"tool": "decide_and_ask", "latency_ms": 700.0, "ok": False, "false_approval": True},
        ],
        SLOConfig(p50_ms=100.0, p95_ms=200.0, p99_ms=300.0, min_availability=0.99),
    )
    assert breach_report.compliant is False
    assert breach_report.false_approvals == 1
    assert len(breach_report.breaches) >= 4


def test_local_security_probe_passes_all_checks():
    report = run_local_security_probe()
    assert report.passed is True
    assert report.passed_checks == report.total_checks == 5
    names = {c.name for c in report.checks}
    assert names == {
        "path_traversal",
        "null_byte_path",
        "oversized_payload",
        "malformed_json_csv",
        "prompt_injection_isolation",
    }


def test_extended_benchmark_runner(tmp_path):
    out_file = tmp_path / "extended-bench.json"
    report = run_extended_benchmark(SAMPLE_DIR, warm_iterations=1, out_path=out_file)
    assert out_file.is_file()
    loaded = json.loads(out_file.read_text(encoding="utf-8"))
    assert loaded["sample_case"] == "dev-01-oakridge"
    assert set(loaded["tools"]) == {
        "check_submittal",
        "compare_substitution",
        "screen_consequences",
        "decide_and_ask",
    }
    assert loaded["provenance_summary"]["is_acyclic"] is True
    assert loaded["security_probe"]["passed"] is True
    assert loaded["slo_compliance"]["total_requests"] == 8
    assert loaded["hardware"]["cpu_count"] is not None
    assert loaded["memory"]["tracemalloc_peak_mb"] > 0
