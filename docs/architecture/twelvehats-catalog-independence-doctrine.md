# TwelveHats Catalog Independence Doctrine

This doctrine is controlling for Executive Directives **90044** and **90055**.

The universal engine consumes normalized subscriber data. It does not encode a
subscriber's catalog row counts, identities, categories, labor rates, or
pricing values. Catalog admission validates each supplied source against its
own manifest, schema, identities, and integrity rules.

For All County, the active catalog foundation is explicitly limited to:

- `~/Desktop/Plumbing Parts Price List.xlsx`
- `~/Desktop/Plumbing Services List.xlsx`

Earlier material catalogs, service catalogs, and pricing lists remain available
as historical evidence only. They are not eligible for active catalog search,
standard costing, service selection, or new estimates. The source adapter must
fail with a specific missing-source result rather than silently falling back.

The prior `218 services / 361 materials` packet is historical recovery context,
not a universal admission contract. The engine must also refuse the inverse
mistake of hard-coding the current workbook's `591 services / 849 materials` as
a new universal requirement. Counts are source-derived manifest evidence.

Missing material cost is represented as unavailable and remains a governed
pricing question. It is never coerced to zero and never substituted from a
historical catalog. Historical estimate and transaction snapshots retain their
original source and price policy references.

The active workbook adapter binds the All County source sheets explicitly
(`Services` and `Parts List`) and emits a source manifest with identity,
schema, row, formula-cache, and standard-cost status. The material workbook's
`Your cost with tax` field is acquisition-cost evidence; its `Average price
with tax` field is retained only as public reference evidence. Where acquisition
costs are blank, the owner-authorized workbook reference price is recorded as
`AUTHORIZED_STANDARD_COST` for standard-cost estimating. It remains distinct
from actual supplier acquisition cost, and it cannot silently become a customer
selling price. The 37 rows without a usable workbook price remain unresolved.

Qualification must run the same engine against materially different catalogs,
workforce models, markup methods, and financial profiles without application
code changes.
