# Cross-system record linking

`link_procurement_records` (MCP tool, `pharos.rc_records`) delegates to one deterministic engine,
`pharos.record_linking.resolve_procurement_records`. No model calls. The older
`link_records` helper in the same module keeps its own API for job-site media.

## Signals (per pair of rows from different systems)

| Signal | Normalization |
|---|---|
| serial, PO line | alnum fold; `4500123456-0010`, `PO 4500123456 LN 10`, `4500123456/10` -> `4500123456:10` |
| tag | `T1`, `TX-1`, `XFMR-01` -> `T1`; `T2` stays different |
| model | case/space/dash-insensitive, `REV B` dropped; option codes (`-C`, `-LF`) match only as a weaker "base model" |
| vendor | punctuation, legal suffixes (Inc/LLC/Corp), abbreviations; `Co` is kept so `Acme Co` != `Acme` (similar names -> human) |
| ratings | kVA, kV, %Z, kg (explicit field or parsed from description) |
| description | token overlap with transformer synonyms, weakest signal |

Confidence is a noisy-OR of signal reliabilities (priors, not fitted probabilities); each link states
the signals, their weights and each record's source locator. Status per link and group:
`linked` (>=0.85 and a hard anchor), `probable` (>=0.50, needs a human), `conflict` (conflicting fields
or competing rows from one system, needs a human, listed in `conflict_details`), `no_match`.
A model, vendor, rating or description alone never links.

## Worked example

ERP row `4500123456-0010` (Eaton Corp., `dt-2500 c`, 2500 kVA), XER activity `A1450`
("Set TX-01 pad mounted transformer PO 4500123456 L10"), submittal with tag `XFMR-01`, model
`DT2500-C REV B`, and a bid line `EATON ELECTRICAL` / `DT-2500` end in one group: PO ref matches
ERP-XER (probable, text-derived), model+vendor+kVA match ERP-submittal, and so on. A second
submittal tagged `TX-2` is a different item; a serial match with 2500 vs 1500 kVA is a `conflict`.
