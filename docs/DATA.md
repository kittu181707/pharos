# Data and sources

Pharos ships with ready-to-run project packages and is evaluated on public records. No confidential client data is used anywhere in the repository.

## Bundled sample packages

The packages in [`samples/`](../samples/) were authored by the team to cover the situations a procurement team meets most often: a faster alternate transformer, a scanned submittal page, a revised vendor reply, a delivered-scope trade-off, five competing bids and a vendor evidence packet.

- `scripts/make_samples.py`, `scripts/make_samples_milestone.py` and `scripts/make_samples_final.py` render the text-based PDFs with ReportLab, so every package can be regenerated.
- Equipment values are realistic engineering values chosen by hand, for example a 2,500 kVA, 13.8 kV to 480Y/277 V liquid-filled transformer at 5.75 % impedance with a 5 % tolerance band. Supplier names are invented for the samples.
- Each package carries a `labels.json` that states what its documents contain and which decision is expected. Labels are written from the authored documents, never from Pharos output, and the engine never reads them.

The packages are grouped as `dev` (used while building), `milestone` and `final` (written after the extractor was frozen and scored separately), and `buyer` (worked procurement agreements and bid sets).

## Public records

- **Purchasing records.** Newark, Greenville Utilities, Town of Landis and Dothan bid tabulations and purchase summaries back the Track 03 evaluation set. Each record is pinned by publisher URL, PDF checksum and page or row in [`eval/sealed/track03-public-records/`](../eval/sealed/track03-public-records/).
- **Specifications.** Six public UFGS specification PDFs are pinned by URL, access date and SHA-256 in [`data/public_docs_manifest.json`](../data/public_docs_manifest.json). Run `scripts/fetch_public_docs.py` to download them; the PDFs themselves are not redistributed.
- **Manufacturer documents.** The publisher PDF checks use files pinned in [`eval/manufacturer_review_manifest.json`](../eval/manufacturer_review_manifest.json).

## Industry context

The 52 to 160 week lead times quoted for transformers and switchgear come from public trade reporting, for example [Industrial Sage](https://www.industrialsage.com/switchgear-lead-times-2026/), [Giga Energy](https://www.gigaenergy.com/blog/lead-time-delays-for-data-centers) and [Kaizen](https://kaizen.com/us/insights-us/america-data-center-missing-dates/). They are background for the problem and are never used as tool inputs.

## Scoring rule worth knowing

If any page of a document cannot be read, a field missing from the readable pages is reported as `could_not_read`, because it may sit on the unreadable page. Pharos asks for a readable copy instead of reporting the value as absent.
