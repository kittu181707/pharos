# FX subtotal rounding for planning

The bid leveler converts an eligible foreign-currency subtotal by multiplying
the two supplied finite decimal values exactly, then rounding **once** to
two decimal places with ties to even. It does not first round the decimal
product to the surrounding arithmetic context's working precision.

For a synthetic boundary test, 99,999,999,999,999.99 times
9,876,543,210.5000000001 produces an exact number of cents with fractional
part 0.4999999999. The earlier calculation rounded that fraction into a
tie and gave 987,654,321,049,999,901,244,567.90; the correct rounded
planning amount is 987,654,321,049,999,901,244,567.89. These inputs probe
accepted precision limits and are not representative market rates or prices.

Invalid or nonfinite terms remain outside the accepted input schema.
Observations must still match currency direction and freshness, and
conflicting eligible rates on the latest date withhold the conversion rather
than using a different provider or date. Conversions remain planning amounts,
never award-price ranking or executable offers. The API serializes decimal
money as strings; treat them as decimal amounts rather than binary floats.
