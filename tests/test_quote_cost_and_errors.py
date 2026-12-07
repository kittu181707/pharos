from __future__ import annotations

from copy import deepcopy

import pytest
from pydantic import ValidationError

from helpers import BASE_ALT, SCHEDULE, run
from pharos.errors import (
    ErrorCode,
    PharosError,
    format_validation_error,
    make_error,
    validation_error_to_dicts,
)
from pharos.quote_intake import (
    ExpediteIntake,
    extract_cited_incremental_cost,
    extract_substitution_quote_cost,
)


def test_extract_cited_incremental_cost_from_supplier_quote_line():
    text = "Vendor Quote Summary\nQuote Q-88: USD 9,500 incremental premium for the alternate\nLead time: 12 weeks ARO"
    hits = extract_cited_incremental_cost(text, document="alt_quote.pdf", page=2)
    assert len(hits) == 1
    cost = hits[0]
    assert cost.amount == 9500.0
    assert cost.currency == "USD"
    assert cost.quote_id == "Q-88"
    assert cost.document == "alt_quote.pdf"
    assert cost.page == 2
    assert cost.verbatim == "Quote Q-88: USD 9,500 incremental premium for the alternate"
    assert "Q-88" in cost.source and "alt_quote.pdf" in cost.source and "p2" in cost.source


@pytest.mark.parametrize(
    "line",
    [
        "Quote Q-88: 9,500 incremental premium for the alternate",  # missing currency
        "Quote Q-88: $9,500 incremental premium for the alternate",  # symbol, no 3-letter ISO currency
        "Quote Q-88: USD TBD incremental premium for the alternate",  # missing amount
        "Quote Q-88: USD 9,500 for standard unit",  # not incremental cost
        "> Quote Q-88: USD 9,500 incremental premium for the alternate",  # forwarded/historical
    ],
)
def test_extract_cited_incremental_cost_never_infers_missing_currency_or_amount(line: str):
    assert extract_cited_incremental_cost(line, document="quote.txt", page=1) == []


def test_extract_substitution_quote_cost_rejects_conflicting_quotes():
    class _Doc:
        name = "quotes.txt"
        text = (
            "Quote Q-88: USD 9,500 incremental premium for the alternate\n"
            "Quote Q-89: USD 11,200 incremental premium for the alternate\n"
        )

    assert extract_substitution_quote_cost([_Doc()]) is None


def test_recovery_brief_uses_cited_supplier_quote_line_as_incremental_cost():
    alt_with_quote = BASE_ALT + "\nQuote Q-88: USD 9,500 incremental premium for the alternate\n"
    schedule = deepcopy(SCHEDULE)
    schedule.pop("substitution_cost", None)
    brief, _ = run(alt=alt_with_quote, schedule=schedule, target=2)
    sub_opt = next(o for o in brief.options if o["id"] == "substitute")
    assert sub_opt["incremental_cost"] is not None
    assert sub_opt["incremental_cost"]["amount"] == 9500.0
    assert sub_opt["incremental_cost"]["currency"] == "USD"
    sources = sub_opt["incremental_cost"]["sources"]
    assert any("Q-88" in s and "Quote Q-88: USD 9,500 incremental premium for the alternate" in s for s in sources)


def test_recovery_brief_does_not_infer_cost_when_currency_is_omitted():
    alt_no_currency = BASE_ALT + "\nQuote Q-88: 9,500 incremental premium for the alternate\n"
    schedule = deepcopy(SCHEDULE)
    schedule.pop("substitution_cost", None)
    brief, _ = run(alt=alt_no_currency, schedule=schedule, target=2)
    sub_opt = next(o for o in brief.options if o["id"] == "substitute")
    assert sub_opt["incremental_cost"] is None


def test_error_codes_and_pharos_error_dict():
    expected_codes = {"INVALID_INPUT", "MISSING_DOCUMENT", "UNREADABLE_DOCUMENT", "NOT_FOUND", "CONFLICT"}
    assert expected_codes.issubset({c.value for c in ErrorCode})

    err = PharosError(
        ErrorCode.CONFLICT,
        "Case version mismatch",
        field="expected_version",
        hint="Re-fetch the latest case version and retry.",
    )
    assert err.to_dict() == {
        "code": "CONFLICT",
        "message": "Case version mismatch",
        "field": "expected_version",
        "hint": "Re-fetch the latest case version and retry.",
    }
    assert make_error(ErrorCode.NOT_FOUND, "Case not found", field="case_id")["code"] == "NOT_FOUND"


def test_validation_error_to_dicts_and_format_validation_error():
    with pytest.raises(ValidationError) as exc_info:
        ExpediteIntake(text="", source="Vendor A", line_id="T1", unknown_extra="x")  # type: ignore[call-arg]

    formatted = validation_error_to_dicts(exc_info.value)
    assert len(formatted) >= 2
    for item in formatted:
        assert set(item.keys()) == {"code", "message", "field", "hint"}
        assert item["code"] == ErrorCode.INVALID_INPUT.value
        assert item["message"]
        assert item["field"]
        assert item["hint"]

    fields = {item["field"] for item in formatted}
    assert "text" in fields
    assert "unknown_extra" in fields

    primary = format_validation_error(exc_info.value)
    assert primary == formatted[0]
