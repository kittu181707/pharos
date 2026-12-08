from datetime import date
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json

import pytest

from pharos import bid_fx


FIXTURE = b"""
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube><Cube time="2026-03-27">
    <Cube currency="USD" rate="1.2500"/>
    <Cube currency="GBP" rate="0.8000"/>
  </Cube></Cube>
</gesmes:Envelope>
"""


def test_weekend_uses_original_publication_and_configured_calendar_cutoff():
    received = bid_fx.observations(
        FIXTURE, "USD", ["GBP", "EUR"], source="synthetic ECB-shaped fixture",
        decision_as_of=date(2026, 3, 29), max_age_days=2,
    )
    assert [row.observed_on for row in received] == [date(2026, 3, 27)] * 2
    assert [row.units_per_source_unit for row in received] == [Decimal("1.5625"), Decimal("1.25")]
    inverse, = bid_fx.observations(
        FIXTURE, "GBP", ["USD"], source="fixture", decision_as_of=date(2026, 3, 27), max_age_days=0,
    )
    assert (inverse.from_currency, inverse.to_currency, inverse.units_per_source_unit) == ("USD", "GBP", Decimal("0.64"))
    with pytest.raises(ValueError, match="outside the 1-day limit"):
        bid_fx.observations(FIXTURE, "USD", ["GBP"], source="fixture",
                            decision_as_of=date(2026, 3, 29), max_age_days=1)
    with pytest.raises(ValueError, match="later than"):
        bid_fx.observations(FIXTURE, "USD", ["GBP"], source="fixture", decision_as_of=date(2026, 3, 26))


@pytest.mark.parametrize("encoded", [b"2026-W13-5", b"20260327", b"2026-02-30", b"2026-03-27T16:00:00Z"])
def test_xml_snapshot_must_have_exact_real_calendar_date(encoded):
    with pytest.raises(ValueError):
        bid_fx.observations(FIXTURE.replace(b"2026-03-27", encoded), "USD", ["GBP"], source="fixture")


def test_cli_local_source_hash_and_fail_closed_on_stale_data(tmp_path, capsys):
    source = tmp_path / "supplier-fx.xml"
    source.write_bytes(FIXTURE)
    command = ["--xml", str(source), "--to", "USD", "--from", "GBP"]
    assert bid_fx.main(command + ["--decision-as-of", "2026-03-29", "--max-age-days", "2"]) == 0
    payload = json.loads(capsys.readouterr().out)
    entry, = payload["fx_observations"]
    assert entry["observed_on"] == "2026-03-27"
    assert entry["source"] == "Local ECB XML, SHA-256 " + sha256(FIXTURE).hexdigest()
    with pytest.raises(SystemExit, match="2"):
        bid_fx.main(command + ["--decision-as-of", "2026-04-04"])
    result = capsys.readouterr()
    assert not result.out and "outside the 7-day limit" in result.err


def test_live_cli_has_fixed_destination_and_tracks_byte_receipt_without_live_fetch(monkeypatch, capsys):
    calls = []

    class Response(BytesIO):
        url = bid_fx.ECB_DAILY

    class LocalOpener:
        def open(self, request, timeout):
            calls.append((request.full_url, request.data, timeout))
            return Response(FIXTURE)

    monkeypatch.setattr(bid_fx, "build_opener", lambda _handler: LocalOpener())
    command = ["--live", "--to", "USD", "--from", "GBP"]
    with pytest.raises(SystemExit, match="2"):
        bid_fx.main(command + ["--max-age-days", "1"])
    assert not calls and not capsys.readouterr().out
    assert bid_fx.main(command + ["--decision-as-of", "2026-03-27", "--max-age-days", "0"]) == 0
    assert calls == [(bid_fx.ECB_DAILY, None, 8)]
    observation, = json.loads(capsys.readouterr().out)["fx_observations"]
    assert observation["source"] == bid_fx.ECB_DAILY + " | SHA-256 " + sha256(FIXTURE).hexdigest()
    assert observation["observed_on"] == "2026-03-27"
    Response.url = "https://unexpected.invalid/reference.xml"
    with pytest.raises(SystemExit, match="2"):
        bid_fx.main(command)
    result = capsys.readouterr()
    assert not result.out and "Unexpected ECB source URL" in result.err
