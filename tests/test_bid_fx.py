from decimal import Decimal

import pytest

from pharos.bid_fx import observations


REFERENCE = b'''
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube><Cube time="2026-12-02"><Cube currency="USD" rate="1.25"/>
  <Cube currency="GBP" rate="0.75"/></Cube></Cube>
</gesmes:Envelope>'''


def test_cross_rates_use_dated_common_euro_basis():
    eur, gbp = observations(REFERENCE, "USD", ["EUR", "GBP", "USD"], source="fixture")
    assert eur.units_per_source_unit == Decimal("1.25")
    assert gbp.units_per_source_unit == Decimal("1.6666666667")
    assert str(gbp.observed_on) == "2026-12-02"


@pytest.mark.parametrize("doc", [b'<!DOCTYPE e SYSTEM "file:///irrelevant-local-file"><e/>',
                                  REFERENCE.replace(b'currency="GBP"', b'currency="USD"'),
                                  REFERENCE.replace(b"1.25", b"0")])
def test_bad_feed_abstains(doc):
    with pytest.raises(ValueError):
        observations(doc, "USD", ["EUR"], source="fixture")
