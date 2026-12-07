# Public award identity and concentration

Vendor discovery keeps the unmerged award leads and adds an `award_identity`
report within each queried publisher result. The report recognizes a Companies
House number only when UK Find a Tender explicitly provides the
[`GB-COH` identifier scheme](https://org-id.guide/list/GB-COH) and the number is
in a supported exact format. USAspending grouping uses the publisher's prime
award [recipient UEI](https://www.usaspending.gov/federal-spending-guide).
Blank, malformed and obvious placeholder identifiers do not enter identity
groups. Normalized names, websites and notice-local party IDs are not used to
infer entity identity.

Names within a group are labels that a publisher placed alongside the same
identifier. A difference in labels is not proof of a trade-name registration
or a legal change. Each label retains its notice or award citation. Similar
names with different identifiers remain separate. The two publishers are not
joined, and aliases cannot combine capability or certification evidence.

The numerator is the number of distinct reported awards for the most frequent
identifier and the denominator is the count of distinct
`(publisher award key, publisher entity identifier)` pairs with both fields
available. Shared awards count one pair for each identified entity; repeated
labels on the same award do not create extra pairs. UK award keys are scoped
by notice. Records without supported IDs or usable award keys are shown by
separate counts, which can overlap. The share is null when no eligible pairs
are available.

This is a bounded historical award-count signal, not spend concentration,
market share, buyer supplier diversity or ultimate-parent ownership; verifying
current registration, capacity and ownership remains separate. The legacy UK
`supplier_concentration` tracks publisher party IDs, not legal entities, and
is kept for compatibility. Unavailable publisher queries do not return a
concentration report.
