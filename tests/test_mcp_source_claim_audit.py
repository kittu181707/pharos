import copy
import hashlib

from pharos.mcp_source_claim_audit import audit_source_claims


def test_actual_claim_and_specific_locator_must_agree(tmp_path):
    text = ("On-site readiness: project week 6\nExpedite premium: USD 5000\n"
            "Valid through: 2026-12-31\nConditions: none")
    args = {"request": {"source": "Supplier email", "text": text}}
    sha = hashlib.sha256(text.encode()).hexdigest()
    output = {
        "option": {"new_week": 6, "source": f"Supplier email, line 1: {text.splitlines()[0]}",
                   "premium": {"currency": "USD", "amount": 5000.0,
                               "source": f"Supplier email, line 2: {text.splitlines()[1]}"}},
        "citations": {
            key: {"document": "Supplier email", "line": number, "quote": quote, "sha256": sha}
            for key, number, quote in zip(("readiness", "premium"), (1, 2), text.splitlines()[:2], strict=True)
        },
    }

    def audit(response):
        return audit_source_claims("preview_expedite", args, response, tmp_path)

    assert audit(output)["status"] == "supported"
    wrong_quote = copy.deepcopy(output)
    # A genuine fixture line with the right bytes and locator, but unrelated to
    # the readiness claim, must not satisfy the check.
    wrong_quote["citations"]["readiness"] = output["citations"]["premium"]
    result = audit(wrong_quote)
    assert result["status"] == "mismatch"
    assert result["claims"][0]["mismatches"] == ["missing_or_wrong_source_line"]
    wrong_value = copy.deepcopy(output)
    wrong_value["option"]["new_week"] = 9
    assert audit(wrong_value)["claims"][0]["mismatches"] == ["value_mismatch"]
    wrong_hash = copy.deepcopy(output)
    wrong_hash["citations"]["readiness"]["sha256"] = "0" * 64
    assert audit(wrong_hash)["claims"][0]["mismatches"] == ["missing_or_wrong_source_line"]
    wrong_reference = copy.deepcopy(output)
    wrong_reference["option"]["source"] = output["option"]["premium"]["source"]
    assert audit(wrong_reference)["claims"][0]["mismatches"] == ["wrong_claim_source_reference"]
    assert audit_source_claims("prequalify_vendor", {}, {}, tmp_path)["status"] == "unavailable"
    assert audit_source_claims("check_submittal", {"package_dir": "missing"}, {}, tmp_path)["status"] == "fixture_invalid"
