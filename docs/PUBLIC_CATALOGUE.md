# Public product lookup

The default `find_alternatives` tool still uses only the supplied library and can work offline. The optional catalogue command looks up real manufacturer-listed models without requiring the buyer to upload a catalogue:

```sh
uv run --locked python -m pharos.public_catalog transformer --output catalogue.json
uv run --locked python -m pharos.public_catalog vfd --max-pages 3
uv run --locked python -m pharos.public_catalog "circuit breaker" --max-pages 3
```

The initial adapter follows product links on Schneider Electric's US catalogue for transformers, variable-frequency drives and circuit breakers. It starts from documented public catalogue pages; `--start-model` accepts an exact Schneider model instead. It checks the SKU on each retrieved page, rejects redirects to a different product, applies size and request-count limits, and reports skipped pages. It does not send buyer specifications or bid text to the manufacturer.

Each result includes the source URL, retrieval time, source hash and the exact structured listing fields used. Listed stock is **not** a live supplier commitment, and a listed price is **not** an executable bid. Price and availability remain unknown when the page does not substantiate them. Discontinued listings remain visible with their status and no price; a linked model is not necessarily the manufacturer's designated successor. Catalogue-page evidence is separate from datasheet evidence: download and review the exact model/configuration's datasheet before checking requirements. This command does not approve substitutions, version linked PDFs, or search supplier inventories.

## What was tested

Offline tests exercise discovery of an unseeded model through a manufacturer link, exact-SKU validation, category filtering, ambiguous records, discontinued items, source hashing, unverified offers, non-finite pricing, redirects, and bounded requests. These are regression tests, not an independent market-recall result. For an actual coverage benchmark, use a separately enumerated set of model IDs per market, publisher and category; report precision and recall against that set, plus requested-page failure and abstention rates. Broad cross-manufacturer or international coverage has not been demonstrated.

## Independent Round 1 discrepancy: Larkspur 02

The preserved RV-1500-C datasheet states **6.2% impedance**. The spec requires **5.75% ±7.5% relative**, giving an upper bound of **6.18125%**. The same datasheet omits total losses. The preserved label accounts for the missing losses but not the documented impedance deviation. The engine therefore correctly reports `falls_short` and separately lists the missing loss value. The buyer-facing next action now reports both. The original benchmark labels and reports are unchanged; this is a documented label discrepancy, not a fresh blind success.
