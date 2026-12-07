# Scoped normalized holdout overlap

The [independent evaluation handoff](INDEPENDENT_EVALUATION.md) seals exact
bytes. An optional second check can reject some byte-different copies without
changing the original manifest format or any reference labels:

```sh
python eval/holdout_manifest.py seal /private/holdout /private/holdout-manifest.json \
  --known-corpus /private/development-inputs --normalized-overlap
python eval/holdout_manifest.py verify /private/holdout /private/holdout-manifest.json \
  --known-corpus /private/development-inputs
```

A manifest produced with the option automatically runs the normalized check
on verification and requires the same number of known corpus arguments.
Supply the actual same corpus roots in the same order; the tool cannot verify
that the operator selected the correct roots. Old format-1 manifests still
verify under exact-byte rules. Add `--normalized-overlap` explicitly to scan
a holdout protected by an older manifest. Normalized equality does not
authorize modifying sealed bytes: verification still flags byte changes.
The CLI exits 1 on a detected overlap; a rejected seal does not publish a
manifest. Input files are never rewritten.

The scoped profile scans whole `.txt`, `.text`, `.md`, and `.json` files up
to 4 MiB each. It supports UTF-8 and BOM-marked UTF-16/UTF-32. Text comparison
uses Unicode NFC and collapsed whitespace, preserving case and punctuation.
JSON comparison ignores object member order, escape spelling and
mathematically equivalent decimal spelling without floating-point
rounding. JSON arrays, string values, Boolean versus number, and changed
numeric values remain distinct. Duplicate JSON keys and unsupported
encodings/formats are counted as skipped instead of silently treated as
scanned. Exact-byte matches are still reported separately; normalized hits
list only byte-different matches.

Use dedicated evaluation **input** corpora when possible. Shared wrappers
or labels can legitimately look alike, and text layout differences can be
material in tables. Review reported matches with the independent evaluator
rather than deleting cases automatically. An empty report does not prove
independence; it cannot find paraphrases, fragments embedded in larger files,
rendered PDF/OCR content, many alternative document formats, shifted source
lineage, or independent authorship. Do not publish manifests or report paths
from private corpora without authorization.
