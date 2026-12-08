# Vendor discovery and evidence screening

The existing registry-only shortlist is the default. Request `public_uk_awards` with `from_date`, `to_date`, and optionally `max_releases` to look for leads in one bounded window of the official [UK Find a Tender OCDS feed](https://www.gov.uk/government/publications/open-contracting). Only dates and the release limit are sent to the publisher. Matching against the requested category and location happens locally. The API may have further pages; these are not followed automatically.

A lead cites the supplier ID, active award, notice, dated matched lot, publisher URL, and retrieval digest. An untitled single-lot release can use its unambiguous notice title. The system never associates a supplier on another lot with an equipment category. Publisher company identifiers and organizational websites are leads and are not independently verified; no personal contact fields are copied. Public award leads are distinctly separated from the buyer-registry shortlist. They do not confirm stock, capacity, certification, licensing, prices, or willingness to supply. Concentration statistics describe only the retrieved notice window, not market share, ownership, or authorized supplier diversity. An empty window is not negative market evidence.

For the buyer registry, supply `as_of` and `max_registry_age_days` to enforce a freshness window on both registry rows and relied-upon claims. A new registry row does not refresh an old claim. Equivalent spelling of the same name and location on the same cited source is conservatively deduplicated without merging assertions. Score distinguishes relative cited-claim freshness; it is not estimated vendor success. Capacity and risk remain explicitly unknown unless verified elsewhere.

For prequalification, use `require_original_documents` with `original_documents` items containing `document` and `content_base64`, and put a SHA-256 and exact page on each cited excerpt. Pharos checks the embedded bytes, page or optional physical line, and contiguous normalized quotation locally. Missing documents, mismatches, OCR-only unreadable pages, and competing identical names need data. This verifies a citation against supplied bytes, not the authenticity or origin of a file. The pass status is only an evidence screen, never authorization to award a contract.

`check_uk_sanctions` is a separate opt-in check against the official [UK Sanctions List](https://www.gov.uk/government/publications/the-uk-sanctions-list) on its current publication date. The complete fixed-source file is pulled and only organizational names and designation IDs are indexed locally. A matched name requires independent identity review. A no-match result is also marked for review because it does not cover ownership, control, spelling variants, related parties, or other jurisdictions. Missing, stale, mismatched or unavailable list data never clears a vendor. The vendor name is not transmitted to the publisher.

## Remaining coverage

No issuer-side certificate or license authentication, policy binding, document signature validation, authoritative commercial financial or court-record checks, or independent safety-record verification is implied. Broader supplier portals, current directory and organizational contact verification, international coverage, agency-verified legal-entity aliases and subsidiaries, signed-document validation, case-specific legal compliance, and independently evaluated matching remain outside this release.

## U.S. prime-contract sourcing leads

Alternatively or alongside the UK feed, set `public_us_awards` with the explicit four-character `psc_code`, `from_date`, `to_date` (a window of up to 90 days), and optional `max_releases` (1–100). Pharos uses the official [USAspending awards search](https://api.usaspending.gov/docs/endpoints) to request only prime federal procurement contracts and keeps only rows with the requested publisher PSC and a start date in the window. For example, PSC `5950` is Coils and Transformers; separately confirm the actual equipment type, ratings and configuration. Pharos does not translate free-form category words into an inferred PSC or transmit buyer text to the service.

The optional two-letter `performance_state` filters the single returned page locally. It describes **where the award is performed**, not a vendor address, manufacturing location or service region; it does not inherit the general `location` parameter. Pharos returns exact award URLs, cited descriptions, agency, start date, publisher IDs and the source response hash, and discloses whether another page exists and how many shortlisted API rows were withheld. The feed is historical procurement evidence, not a supplier directory, geographical coverage benchmark, quote, lead-time promise, or evidence a recipient manufactures the product. No results do not rule out relevant vendors.

### Optional detached document signatures

An operator may separately provision trusted **Ed25519 public keys** in the server's
`PHAROS_VENDOR_TRUSTED_ED25519_KEYS` environment variable, as a JSON object
mapping up to 64 operator-assigned key labels to 64 hexadecimal characters (the
32 raw public-key bytes, not PEM, certificates, or private keys). The buyer
cannot upload trust roots or choose a hashing/signature algorithm. Vet the
public-key owner out of band before installation; remove or replace keys to
withdraw or rotate trust. OpenSSL 3.x CLI must be installed and on the service's
PATH when this optional check is used. Verification is local and offline.

Each original document can carry `detached_signature: {key_id, signature_base64}`,
where the signature is standard base64 of the 64 Ed25519 signature bytes over
the **exact original file bytes** (not the quote, base64 text, or SHA-256 text).
For example, an issuer that already has a vetted key can create the detached
bytes with `openssl pkeyutl -sign -inkey issuer.pem -rawin -in original.pdf -out signature.bin`.
Do not pass a private key to Pharos. A successful check reports a SHA-256
fingerprint of the public key's DER SubjectPublicKeyInfo.

`document_signatures` separates `not_supplied` (no detached signature submitted;
embedded signatures are not evaluated), invalid signature, untrusted signer,
unavailable verification, unavailable document, and `verified_trusted_key`.
Original-byte SHA-256 and page/row checks are still separate. Set
`require_trusted_document_signatures=true` to make any document-backed
criterion with an unverifiable original, quote, or signature require more
evidence; it cannot pass simply because a matching hash was submitted.
Each result explicitly marks issuer status as not independently vetted. Even
verified signatures do not prove an issuer's credentials, a signing date,
certificate validity/revocation, policy binding, or vendor qualification.

## Fail versus hold in pre-qualification

A disqualifier the vendor can cure before award is a hold (`needs_data`) and the finding states the cure: a cancelled or lapsed policy with a replacement binder or policy pending, or an expired certificate or licence with a renewal in progress. A disqualifier with no cure path stays a `fail`: expired with no renewal stated, wrong insured, limit below the requirement, revoked licence, inactive registration. A cure counts only when the cited evidence itself states it; a statement that no renewal or replacement will occur is not a cure.
