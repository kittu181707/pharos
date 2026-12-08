# Public vendor and product discovery

`pharos.public_vendor_discovery.discover_public_vendors(request)` widens the buyer's pool beyond a supplied registry. It queries free, key-less public sources and ranks **real companies with sources**. It extends, and does not replace, `discover_vendors` (buyer registry), `find_alternatives` (buyer library) and [vendor evidence screening](VENDOR_EVIDENCE.md).

```python
from pharos.public_vendor_discovery import PublicVendorRequest, PublicVendorDiscoveryResult, discover_public_vendors

def discover_public_vendors(request: PublicVendorRequest, *, fetch=None, catalogue=None) -> PublicVendorDiscoveryResult
```

`PublicVendorRequest`: `category` (e.g. `liquid-filled transformer`, `switchgear`, `generator set`), `ratings` (e.g. `{"rated_kva": 30, "primary_voltage_v": 480, "cooling": "liquid-filled"}`), `region`, `max_candidates`, `specified_manufacturer` / `specified_model`, `include_products`, `use_manufacturer_catalogue`, `offline`. `fetch` and `catalogue` let tests and replays supply recorded responses.

## Sources

| Source | Used for | Key needed |
|---|---|---|
| Wikidata SPARQL (`query.wikidata.org`): `P1056` product produced, `P856` official website, `P17` country | Manufacturers of a product class. Classes: transformer `Q11658`, switchgear `Q1273786`, electrical generator `Q131502` / `Q1753139`, each confirmed by entity search | No |
| Manufacturer catalogue (`pharos.public_catalog`: Schneider Electric US for transformers, Generac for generator sets) | First-party product pages for vendor corroboration and for product alternatives | No |

The Wikidata SPARQL service rate-limits shared egress addresses (we saw 1 request per minute during recording); the client retries `429/5xx` up to three times, honouring `Retry-After`, and reports `source_unavailable` rather than guessing.

## Trust rules enforced in code

* A candidate needs a readable name and an `https` source URL. Anything else is dropped and listed in `dropped` (for example a Wikidata item with no English label is never named by its ID).
* Each candidate carries `sources` (Wikidata entity page, the exact SPARQL query URL, or the manufacturer product page, each with a UTC retrieval time and, for catalogue pages, a SHA-256), `matched_capabilities` with the literal quoted statement, region, `confidence` with `confidence_basis`, and `needs_human`.
* Confidence is an evidence heuristic, deterministic and capped at **0.65**: +0.45 manufacturer's own listing, +0.30 Wikidata product statement, +0.10 recorded website, +0.10 two independent records agree, +0.10 structured country matches the region. Public records never evidence ratings, capacity, certification or availability, so a requested rating always produces a `needs_human` item; so do an unverified subtype (e.g. liquid-filled), a region mismatch, a single record, or confidence below 0.5.
* `offline=True` or `PHAROS_OFFLINE=1` returns `status: unavailable_offline` ("Public lookup unavailable offline…") with no candidates. If every source is unreachable the status is `source_unavailable`. An unknown category returns `unsupported_category`. Nothing is recalled from memory.
* Official websites are as recorded by the source and are not fetched here.

## Product alternatives from other manufacturers

For engineering comparison, call MCP `find_alternatives` or POST
`/api/tools/find-alternatives` with `public_catalogue`. This searches a bundled
index of published dry-type transformer datasheet excerpts without requiring
alternate uploads or sending the buyer's specification to a third party.

```json
{
  "documents": [{"role": "spec", "name": "buyer-spec.txt", "text": "Dry-type three-phase transformer\nRated power: 30 kVA\nPrimary voltage: 480 V delta\nSecondary voltage: 208Y/120 V\nFrequency: 60 Hz"}],
  "public_catalogue": {"exclude_manufacturer": "Square D"}
}
```

The result shows Hammond Power Solutions **EL1A0030MB** as supported for these
stated ratings and omits Schneider Electric (Square D). With an empty
`public_catalogue` object and no named original, the same requirements also
match Schneider Electric **EXN30T3H**. Each comparison cites the buyer and
manufacturer evidence, including the URL, page, quote, and source SHA-256.
The voltage magnitude alone is insufficient: a missing winding connection or
ambiguous construction leaves the candidate at `needs_confirmation`.

The bounded index is [`pharos/public_equivalents.json`](../pharos/public_equivalents.json):
five catalogue SKUs from two manufacturers in the 480 V delta to 208Y/120 V,
60 Hz family. Sources were retrieved on December 8, 2026. The Schneider-authored
datasheet is hosted by Farnell; Hammond's selection table is on Hammond's
document server. The index stores public ratings and excerpts, not buyer-case
answers. It establishes neither availability nor approved engineering
equivalence; use the complete exact-model supplier submittal before purchase.

`discover_public_vendors` also accepts `include_indexed_manufacturers: true`.
With `offline: true` and `category: "transformer"`, it returns those two
source-backed manufacturer leads without a live lookup. With networking
enabled, the indexed sources can supplement the existing lookup. These leads
do not establish local capacity, credentials, market recall, or willingness
to supply. Prior recorded live vendor results below are unchanged.

### Live title-based lookup

When `specified_manufacturer` is given, listings from that company (and the brand named on the page, e.g. Square D for Schneider Electric) are excluded and reported in `excluded_same_manufacturer`. Each remaining listing is checked requirement by requirement against the **exact listing title**, quoted:

* `matches`: the listing states an equal value (kVA/kW, primary/secondary voltage, phases, dry-type vs liquid-filled, fuel);
* `falls_short`: the listing states a different value (a lower rating, another voltage, dry-type when liquid-filled is required);
* `needs_confirmation`: the listing is silent, exceeds the rating (oversize needs a decision), or the requirement has no automated reading.

The overall verdict is the worst check; a catalogue title is never an engineering approval, so the datasheet must still go through `check_submittal`.

## Feeding the rest of the suite

`registry_entries` are `VendorRegistryEntry` records (each claim has a quote, source URL and date): pass them as `VendorDiscoveryRequest.registry` to `discover_vendors`, then run `prequalify_vendor` with a buyer-supplied evidence packet. `bid_vendor_label` is the label to use for that company in `level_bids`. The result is a `ReviewedOutput` (`confidence`, `confidence_basis`, `needs_human`, `limitations`).

## Worked example

Need: `liquid-filled transformer`, region Malaysia, ratings `rated_kva` 30, `primary_voltage_v` 480, `cooling` liquid-filled, specified manufacturer ABB. Recorded fixtures in `tests/fixtures/public_vendor/` (retrieved 2026-12-07 UTC).

**Vendors** (`status: candidates_found`)

| # | Company | Source | Retrieved | Confidence | Why a person must act |
|---|---|---|---|---|---|
| 1 | EWT Transformer (Malaysia, http://www.ewt.com.my/) | https://www.wikidata.org/wiki/Q99767528 | 2026-12-07 | 0.50 | ratings and liquid-filled construction not evidenced; single record |
| 2 | Schneider Electric (US catalogue) | https://www.se.com/us/en/product/EXN30T3H/transformer-dry-type-doe-2016-30kva-3-phase-480v-delta-primary-208y-120v-secondary-18m-150c-rise/ | 2026-12-07 | 0.45 | region differs from Malaysia; ratings not evidenced |
| 3 | Allis Electric (Taiwan, https://www.allis.com.tw/en/) | https://www.wikidata.org/wiki/Q141994303 | 2026-12-07 | 0.40 | region differs; confidence below 0.5 |

Quoted evidence for #1: `Wikidata Q99767528 "EWT Transformer": product or material produced (P1056) = transformer (Q11658)`.

**Product alternatives** (ABB excluded; none were ABB listings)

| Model | Verdict | Explanation (quoted from the listing) |
|---|---|---|
| Schneider Electric EXN30T3H | falls short | `30kVA`, `480V delta primary`, `208Y/120V secondary` match, but the listing is `dry type` and liquid-filled is required |
| Schneider Electric EXN15T3H | falls short | `15kVA` is below the required 30 kVA; also dry type |
| Schneider Electric EXN45T3H | falls short | `45kVA` exceeds 30 kVA (oversize needs a person's decision); also dry type |

Source for each: the `se.com` product URL above, retrieved 2026-12-07. The honest result here is that the listed alternatives fall short of a liquid-filled specification, and only one regional manufacturer is evidenced, so the buyer is told to obtain datasheets.

## Coverage benchmark

`eval/vendor_discovery_coverage.py` measures widened public discovery across 8 equipment and subcontractor needs against a team-built, non-exhaustive reference list frozen in `eval/vendor_discovery_reference/MANIFEST.json` using offline recorded fixtures. The table reports the scoreboard replay measured at this commit. [Current scoreboard](EVALUATION.md#scoreboard-measured-at-this-commit) · [Archived vendor report](../eval/results/vendor_discovery_coverage.json)

| Metric | Measured result |
| --- | --- |
| Needs evaluated | 8 equipment and subcontractor needs across 7 categories |
| Leads returned / verified real | **155 / 155** (**0** invented) |
| Mean recall vs. team-built reference list | **0.308** across 8 needs |
| Median confidence | **0.40** across 155 leads |
| Product equivalents coverage (`eval/product_discovery_coverage.py`, 10 needs across 4 classes) | **18 / 18** expected equivalents found (**100%** recall, **0** false matches across 90 candidates) |

## Tests

`tests/test_public_vendor_discovery.py` replays recorded real responses (each fixture stores its source URL and retrieval date) so CI runs offline. `PHAROS_LIVE_TESTS=1 uv run --locked pytest tests/test_public_vendor_discovery.py` adds a live Wikidata test. This is regression evidence, not a recall benchmark: Wikidata coverage of manufacturers is sparse (seven transformer makers, four switchgear makers at recording time), so absence from the output proves nothing about the market.
