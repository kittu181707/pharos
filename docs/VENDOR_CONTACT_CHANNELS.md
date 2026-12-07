# Public company contact channels

Run the read-only lookup for reviewed publisher pages:

```sh
uv run --locked python -m pharos.vendor_contacts multiquip --output contact-evidence.json
```

This first adapter fetches only the exact [Multiquip General Contacts page](https://www.multiquip.com/multiquip/contactus.htm)
and refuses redirects. It accepts the listed United States/Canada
department roles in the labeled support/machine sales tables only,
with the visible department label and phone/email text matched to the
corresponding `tel:` or `mailto:` link. Telephone extraction is restricted
to North American toll-free business channels; email extraction is
restricted to known generic inboxes for sales, parts and warranty.
Staff names, personal channels, fax, hidden markup and other lists
are not returned. Conflicting role/method entries are blocked, not
arbitrarily selected. No buyer text or contact attempt is sent.

The report keeps the fixed source URL, retrieval UTC, SHA-256 of the
original response, and short whitespace-normalized source label and
contact quotes. It does **not** persist the raw HTML because the official
page also publishes named representatives. A known stale or malformed
HTTP cache-age response is not accepted. When no HTTP age is available,
publication status is what was observed at retrieval, not independent
recency certification. `recheck_after` is a maximum 24-hour review
deadline, shortened by known cache age; after it, run the lookup
again before using an old report. Neither a published label nor a
matching link confirms that a department is currently reachable,
sells a specific product directly, is an authorized local supplier,
or can meet a buyer's request.

A live CLI retrieval on December 7, 2026 at 13:31:50 UTC observed 10
role/method entries (some roles share the same corporate number). The
publisher response hash was
`5976d425800b4dc747b138e56a18037074ea0b3e1898f130ad475068f389c741`.
No number was dialed, and no mailbox or form was used. This is
one manufacturer, not a verified supplier contact directory across
the market.
