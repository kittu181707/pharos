import copy
import json
from pathlib import Path

from pharos.bids import BidLevelRequest, level_bids
from pharos.mcp_source_claim_audit import audit_source_claims

ROOT = Path(__file__).resolve().parents[1]


def test_bid_claims_reject_genuine_but_wrong_vendor_and_wrong_scope():
    packet = json.loads((ROOT / "samples/buyer/commercial-bids.json").read_bytes())
    output = level_bids(BidLevelRequest.model_validate(packet)).model_dump(mode="json")

    def check(payload, request=packet):
        return audit_source_claims("level_bids", {"request": request}, payload, ROOT)

    baseline = check(output)
    assert baseline["status"] == "supported" and len(baseline["claims"]) == 4
    for row in baseline["claims"]:
        assert row["source"]["support_kind"] == "bundled_buyer_excerpt"
        assert row["source"]["json_pointer"].startswith("/bids/")
        assert row["source"]["fixture_sha256"]

    swapped = copy.deepcopy(output)
    by_vendor = {r["bid"]["vendor"]: r for r in swapped["reviews"]}
    # Both vendors state identical subtotals and page numbers. The other bid's
    # genuine excerpt must not support the selected vendor's identical amount.
    barton = by_vendor["Barton"]["bid"]
    barton["subtotal_evidence"] = by_vendor["Cinder"]["bid"]["subtotal_evidence"]
    changed = check(swapped)
    assert changed["status"] == "mismatch"
    assert changed["claims"][0]["mismatches"] == ["missing_or_wrong_fixture_excerpt"]

    wrong_scope = copy.deepcopy(output)
    aster = next(row for row in wrong_scope["reviews"] if row["bid"]["vendor"] == "Aster")
    # Keep the amount, status and genuine excerpt unchanged, but attach them to
    # the wrong supply line. A genuine site-delivery quote is not a testing quote.
    aster["rows"]["freight"]["line"]["id"] = "testing"
    assert check(wrong_scope)["claims"][2]["mismatches"] == ["wrong_claim_scope"]
    different_request = copy.deepcopy(packet)
    different_request["bids"][1]["quoted_subtotal"] = "1"
    assert check(output, different_request)["status"] == "fixture_invalid"
