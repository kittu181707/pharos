# Native-PDF stacked product dimensions

The cached [Eaton V48M28T75NV specification sheet](https://externalassets.unilogcorp.com/ASSETS/DOCUMENTS/ITEMS/EN/EATON_V48M28T75NV_Specification_Sheet.pdf)
previously yielded no overall dimensions because its native text orders
all labels before the values in each two-column strip. Page 1 has these
label/value pairs:

- `Product Length/Depth` with `23.42 in`
- `Product Width` with `28.22 in`
- `Product Height` with `46.58 in`

The pinned SHA-256 is `9d43f2ae8e4e8e741ab39b9d84d163c21a95220a009d8c864971be7174f458d7`.
The existing PDF word-coordinate reader now recognizes this class of
explicit product-axis label. It requires unique adjacent aligned values in
a compact same-page group, a uniquely identified model printed on that page,
explicit valid length units, and independently verified native citation
segments. It does not apply a single-model strip to an explicitly requested
different model or override conflicting geometry observed in ordinary text.

The resulting 594.868 × 716.788 × 1183.132 mm dimensions correctly exceed a
synthetic buyer envelope capped at 1,180 mm tall. This is a regression on one
hash-pinned manufacturer document, not an independent accuracy benchmark,
a dimensional guarantee, or evidence that the product can negotiate a route.
It does not cover graphical drawings, OCR dimensions, package dimensions,
multi-model strips, distant or cross-page labels, or arbitrary table layouts.
The PDF is read from the existing public-document cache and not redistributed.
