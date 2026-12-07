# Public product lookup

The default `find_alternatives` tool still uses only the supplied library and can work offline. The optional catalogue command looks up real manufacturer-listed models without requiring the buyer to upload a catalogue:

```sh
uv run --locked python -m pharos.public_catalog transformer --output catalogue.json
uv run --locked python -m pharos.public_catalog vfd --max-pages 3
uv run --locked python -m pharos.public_catalog vfd --publisher rockwell --start-model 25B-D024N104
uv run --locked python -m pharos.public_catalog "circuit breaker" --max-pages 3
uv run --locked python -m pharos.public_catalog generator --publisher generac --max-pages 3
```

The initial adapter follows product links on Schneider Electric's US catalogue for transformers, variable-frequency drives, circuit breakers, UPS equipment, and motor starters. For transformers it starts with the manufacturer's public *Digest Plus* three-phase EXN/EX index, enumerates labeled order codes, then validates a bounded number of individual product pages. Unchecked order codes are reported separately from confirmed product listings. If the index is unavailable, the command says so and uses documented fallback entries. Use `--index-offset` to verify a later slice of the index in a separate run. Compare the recorded ordered-roster SHA-256 across runs before combining slices. The raw page SHA-256 also remains available for provenance; template or tracking changes can alter it even when the order codes are unchanged. Other categories currently start from individual catalogue pages. `--start-model` accepts an exact Schneider model instead. It checks the SKU on each retrieved page, rejects redirects to a different product, applies size and request-count limits (`--max-pages` product pages, plus at most one index page), and reports skipped pages. It does not send buyer specifications or bid text to the manufacturer.

The Rockwell Automation path reads the exact Allen-Bradley drive cut sheet from its public configurator. It records named configuration fields and withholds contradictory values. It requires a known SKU (or uses one documented example when omitted), does not crawl Rockwell’s catalogue, and reports price and stock as unknown.

Generac stationary-generator discovery enumerates model pages from its US catalogue and checks the visible model label and structured designation on each selected page. Unvisited pages are leads, not verified SKU results; prices and availability remain unknown. Use the bounded windows to compare a named reference roster without implying a broader market survey.

Each result includes the source URL, retrieval time, source hash and the exact structured listing fields used. Listed stock is **not** a live supplier commitment, and a listed price is **not** an executable bid. Price and availability remain unknown when the page does not substantiate them. Discontinued listings remain visible with their status and no price. Only an explicitly labeled manufacturer recommendation is shown as a potential replacement; it is not a technical-equivalence decision. Catalogue-page evidence is separate from datasheet evidence: download and review the exact model/configuration's datasheet before checking requirements. This command does not approve substitutions, version linked PDFs, or search supplier inventories.

## What was tested

Offline tests exercise discovery of an unseeded model through a manufacturer link, exact-SKU validation, category filtering, ambiguous records, discontinued items, source hashing, unverified offers, non-finite pricing, redirects, and bounded requests. These are regression tests, not an independent market-recall result. For an actual coverage benchmark, use a separately enumerated set of model IDs per market, publisher and category; report precision and recall against that set, plus requested-page failure and abstention rates. Broader cross-manufacturer catalogue coverage, international stock, and independent precision/recall have not been demonstrated.

## Independent Round 1 discrepancy: Larkspur 02

The preserved RV-1500-C datasheet states **6.2% impedance**. The spec requires **5.75% ±7.5% relative**, giving an upper bound of **6.18125%**. The same datasheet omits total losses. The preserved label accounts for the missing losses but not the documented impedance deviation. The engine therefore correctly reports `falls_short` and separately lists the missing loss value. The buyer-facing next action now reports both. The original benchmark labels and reports are unchanged; this is a documented label discrepancy, not a fresh blind success.

Use `python eval/catalogue_coverage.py catalogue.json reference.json` to compare a run against a separately compiled roster. The roster must include matching `publisher`, `market`, and `category`, a description or link in `provenance`, and an explicit `models` list. Report the roster size and scope alongside every score. An out-of-reference result is not necessarily fabricated if the roster is incomplete.

Local datasheet checks also enumerate exact catalogue variants from later tables, not just the first page. They decline ambiguous normalized model IDs and do not treat a numeric capacity-table column as an orderable SKU. Catalogue search itself still does not approve variants or match configured order codes.

Pass `--source-dir evidence` to keep exact public responses as inert `<sha256>.source` files. The report's source hash identifies the matching original bytes for reproducible review. The command refuses to silently replace a mismatched artifact. Treat saved source bytes as untrusted data, not executable pages.

To screen a discovered listing against a private buyer specification, download the exact configured model's datasheet yourself and pass the local files:

```sh
uv run --locked python -m pharos.public_catalog transformer --start-model EXN75T3H \
  --buyer-spec spec.txt --datasheet EXN75T3H.pdf --output options.json
```

Repeat `--datasheet` for multiple reviewed sheets. The spec and datasheets stay on your machine. The deterministic comparison accepts only a literal model-identifier match (ignoring letter case), cites the local document, and abstains when the SKU is absent or multiple document records match. It does not verify the origin of a supplied file or replace engineering sign-off. A live smoke check used Schneider's public EXN75T3H datasheet and a synthetic three-field specification. The extracted primary voltage, secondary voltage and capacity matched that specification; this is not a blind external benchmark.

To score more than one paginated run, supply each extra file with `--additional-report`. The scorer rejects windows from different ordered rosters and reports duplicates rather than counting them toward recall.
