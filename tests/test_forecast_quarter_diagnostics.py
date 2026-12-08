from datetime import date, timedelta

import pytest

from pharos.lead_time_forecast import Order, Request, backtest


def _request():
    orders = []
    for year in (2023, 2024, 2025):
        for quarter, month in enumerate((1, 4, 7, 10), 1):
            for i in range(9 if year == 2024 else 5):
                ordered = date(year, month, 2 + 3*i)
                delivery = ordered + timedelta(days=quarter + i % 3 + (5 if year == 2025 else 0))
                key = f"{year}/{quarter}/{i}"
                orders.append(Order(id=key, family="transformer", region="US", supplier="example",
                                    ordered=ordered, delivered=delivery, observed_at=delivery, source=f"Fixture {key}"))
    return Request(family="transformer", region="US", supplier="example", as_of=date(2026, 1, 1), history=orders)


def test_real_backtest_matches_complete_years_weighted_equally_and_keeps_legacy_default():
    request = _request()
    start = date(2024, 1, 1)
    baseline = backtest(request, start)
    result = backtest(request, start, quarter_diagnostics=True)
    diagnostic = result.pop("quarter_diagnostics")
    assert result == baseline
    assert diagnostic["status"] == "descriptive"
    assert diagnostic["matched_years"] == [2024, 2025]
    assert "No seasonal relationship" in diagnostic["qualification"]
    for quarter, stats in enumerate(diagnostic["quarters"], 1):
        years = [[r for r in result["rows"] if r["id"].startswith(f"{year}/{quarter}/")] for year in (2024, 2025)]
        assert list(map(len, years)) == [9, 5]
        assert stats["scored_rows"] == 14
        for metric, field in (("forecast_mae_days", "estimate_error"), ("family_region_median_mae_days", "median_error")):
            expect = sum(sum(abs(row[field]) for row in rows) / len(rows) for rows in years) / 2
            assert stats[metric] == pytest.approx(expect)
    q1 = [r for r in result["rows"] if r["id"].split("/")[1] == "1"]
    assert diagnostic["quarters"][0]["forecast_mae_days"] != pytest.approx(
        sum(abs(r["estimate_error"]) for r in q1) / len(q1))


def test_partial_cutoff_and_unobserved_order_do_not_form_matched_cohorts():
    request = _request()
    partial = backtest(request, date(2024, 2, 1), quarter_diagnostics=True)["quarter_diagnostics"]
    assert partial["status"] == "insufficient_matched_years"
    assert partial["matched_years"] == [2025]
    assert partial["quarters"] == []
    assert not partial["year_cohorts"][0]["full_calendar_window"]

    # The delivery itself could already have happened but was not observed by as_of.
    last = request.history[-1].model_copy(update={"observed_at": request.as_of})
    delayed = request.model_copy(update={"history": [*request.history[:-1], last]})
    result = backtest(delayed, date(2024, 1, 1), quarter_diagnostics=True)
    assert last.id not in {row["id"] for row in result["rows"]}
    report = result["quarter_diagnostics"]
    assert report["status"] == "insufficient_matched_years"
    assert report["year_cohorts"][-1]["quarters"][-1] == {"quarter": 4, "eligible_rows": 4, "scored_rows": 4}
    assert report["quarters"] == []


def test_alias_ids_with_same_observation_abstain_only_from_opt_in_diagnostics():
    request = _request()
    first = request.history[0]
    alias = first.model_copy(update={"id": "another-id", "source": "  " + first.source.upper() + " "})
    settings = request.model_copy(update={"history": [*request.history, alias]})
    result = backtest(settings, date(2024, 1, 1), quarter_diagnostics=True)
    report = result.pop("quarter_diagnostics")
    assert result == backtest(settings, date(2024, 1, 1))
    assert report["status"] == "possible_duplicate_observations" and report["quarters"] == []
    bad_ids = request.model_copy(update={"history": [*request.history, first]})
    with pytest.raises(ValueError, match="unique"):
        backtest(bad_ids, date(2024, 1, 1), quarter_diagnostics=True)
