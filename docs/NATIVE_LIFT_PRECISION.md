# Native lift-limit precision

Screen and recovery compare the documented elevator capacity with the section
and known gross mass **before** the stand-alone lift check's three-decimal kg
input quantization. The native screen still uses that check's existing gross
record reconciliation rule; its public input and result contracts are unchanged.

For example, a synthetic 3,000 kg section with 0.001 lb of documented payload
normalizes to 3,000.00045359237 kg gross. Comparing independently rounded inputs
reported exactly 3,000 kg and cleared a documented 3,000 kg limit. Retaining
normalized precision exposes the overage; the reported formula keeps sufficient
digits to distinguish the operands, and the computed excess is positive.
Rounding the section and the payload independently could also create a false
failure when their actual sum is below the limit.

Unit conversion starts from normalized floating-point values. The screen only
allows a relative 1e-15 numerical roundoff allowance so equivalent source units
do not create a spurious difference. This is not an engineering tolerance,
a measurement-accuracy claim, or approval to lift. No document interpretation,
certification, or other route constraints change.
