# Multiquip dewatering trash-pump discovery (US)

```sh
uv run --locked python -m pharos.public_catalog "trash pump" --publisher multiquip --max-pages 2
uv run --locked python -m pharos.public_catalog "trash pump" --index-offset 4 --max-pages 2
uv run --locked python -m pharos.public_catalog "trash pump" --start-model QP4TH --source-dir evidence
```

Discovery starts from the manufacturer's [Trash Pumps directory](https://www.multiquip.com/multiquip/trash-pumps.htm),
not a built-in roster. A model link becomes an unverified lead only when
its visible identifier and route agree. Conflicting labels and routes
appear under `manufacturer_index.unverified_index_conflicts`; no SKU
equivalence or substitute is inferred from one. The ordered index roster
hash helps a reviewer combine bounded windows without silently adding
rows from a changed catalogue.

Each result checks the final manufacturer URL, the visible model heading,
the page's model and product metadata, and a product-specific trash-pump
description. It records UTC retrieval and hashes the exact source bytes.
Where present, the exact model's labeled datasheet link is returned without
asserting a revision or interpreting the PDF. The listing text is not an
engineering result. A pump's reported maximum flow and maximum head are
not a guaranteed simultaneous operating point; request the actual pump
curve and confirm configuration and terms before specifying or buying.

Listed SKUs are not evidence of warehouse stock or orderability. Price
and current availability are unknown. Lifecycle is also unknown unless
a model-specific statement in the product listing explicitly identifies
that model as discontinued. A site navigation label or failed download
is not lifecycle evidence. No replacement is inferred.

## Observed source check

On December 7, 2026 UTC, the live index offered 10 matching labels and
routes, and five additional labels disagreed with the linked model. An
offset-4 two-page run confirmed [QP2TH](https://www.multiquip.com/multiquip/QP2TH.htm)
and [QP3TH](https://www.multiquip.com/multiquip/QP3TH.htm); an exact
[QP4TH](https://www.multiquip.com/multiquip/QP4TH.htm) lookup also
succeeded. No other products are counted as verified from these runs.
The UTC runs used `--source-dir` and recorded these source SHA-256 values:

| Page | Source SHA-256 |
| --- | --- |
| Trash Pumps directory | `29bc1d4e3d2529f4d7a3bab484212fd8e6101c387e4a60a2ac9d8ad6e20b1247` |
| QP2TH | `4986cd8854d334de32cfc9f1a4f69a3c9602633789aaf193f6941a005c1e7fcb` |
| QP3TH | `1028ef165bb8b37a0683ccd5179814d6adbec119c912e1a2caefd75507a73f41` |
| QP4TH | `2a3a054579d0aa562c3f03881188912bae4541d5abf0d651dc23dde30ca651f9` |

This is a bounded source and parser check, not independent market recall,
validation of advertised engineering values, or confirmation of current
availability. Automated replay fixtures avoid dependence on live responses.
