# OM2 HCP Exception Relay Contract — 2026-12-16

This is a sanitized, read-only handoff for Laptop Master's protected custody.
It contains no source rows, credentials, customer values, or mutation authority.
Aggregate observations are not protected acceptance and cannot clear the
record-level gates.

## Evidence boundary

- reviewer receipt:
  `1c3dd9da16f92999c508d8b2a7aedfbf5388c2896316c78d081eaae9288025d5`
- sealed acquisition manifest:
  `f77e3e09457efcbf6d42137be1af43be6ad0adbea8eab2c12ca320730fd96901`
- later acquisition manifest:
  `a8d7c94592e52470a288b9b30c865b2b2c112090a40b489930e937654a15d8cd`
- sanitized relationship observation:
  `d7ee2e7744f531e5c5f1fb4a5a491384209e2d41504ef1c4df6f22528728f2c0`
- sanitized source comparison:
  `90d50de1c9be059b11e5a29aa0ea1d9c6271d5088e45e24717dbd6a4b013707b`

The reviewer receipt seals aggregate reviewer evidence, not record-level
exceptions. It proves neither native admission nor authoritative relationship
closure.

## Required protected receipts

### `hcp-parent-closure-reconciliation/v1`

Cover all 43 customer identities referenced outside the listed population and
every Job/Estimate edge to them. Bind each row to exact provider ID, detail
response digest/status, child source key/digest, source manifest, acquisition
cutoff, Company/Branch, candidate and schema. Report union/intersection controls.
The current aggregate shows 43/43 sealed detail overlap, 40 distinct external
Job-parent IDs and 7 distinct external Estimate-parent IDs; only record-level ID
equality may close an edge.

### `hcp-location-exception-register/v1`

Cover 302 Jobs and 46 Estimates lacking provider address identity. Preserve the
complete source address evidence and candidate customer address IDs, but never
join by text or coordinates. Exact provider address ID is the only admissible
binding. Otherwise use `HELD_LOCATION_SOURCE_MISSING`. Existing evidence can
classify the rows but cannot manufacture the missing IDs.

### `hcp-invoice-job-parent-register/v1`

Cover all 154 current Invoice rows whose Job reference is outside the listed Job
population (153 distinct external Job IDs; sealed controls observed 153 rows / 152
distinct IDs). Bind Invoice ID/digest, Job ID, membership check, status/totals and
Payment/Refund children. Close only against exact sealed/current Job evidence or
an authorized bounded GET/export. Otherwise hold the relationship without
inventing a Job.

### `hcp-unlinked-refund-register/v1`

Cover all 18 current Refunds lacking provider ID (sealed control: 16). Bind the
immutable parent Invoice evidence, ordinal within that evidence, amount/currency,
status/method/time, related Payment identity when present and child digest. The
only current safe disposition is source-backed, unlinked, non-posting and
`aggregation_safe=false`. QBO reconciliation cannot create an HCP Refund ID.

### `hcp-appointment-failure-register/v1`

Cover all 920 failed Job relationship requests. Bind Job ID hash, original
request/evidence digest, HTTP status, null marker, acquisition time, retry
evidence/status, and parent Customer/Location disposition. The aggregate contains
908 initial HTTP 400/null rows and 12 retry-exhausted rows with a second HTTP 400;
HTTP 400 never proves zero Appointments. The 908 single-attempt rows require an
authorized bounded retry. Preserve the 3,219 returned records from 3,030
successful parents and reconcile all 3,950 targets.

Sanitized review confirms all 920 failed hashes bind sealed Jobs: 902 reference
listed Customers and 18 reference Customers covered by verified details; 858 have
address IDs and 62 do not. None has a `control_row_digest`, and the manifest lacks
per-request timestamps. A later acquisition contains 374 response hashes and 478
unique Appointment IDs, but zero of the 920 affected Jobs is in its scope. That
later packet therefore does not close any failed relationship. Laptop Master must
create record-level control digests and retain request/retry times during the
bounded relay.

## Execution boundary

Laptop Master must prefer bounded ID-targeted GET-only relays. A broad HCP
acquisition rerun requires a separate reservation and must not be launched merely
to resolve these exceptions. Every output directory is owner-only and outside the
repository. Every receipt binds source manifest, acquisition cutoff,
Company/Branch/tenant, candidate SHA, migration head, row counts by disposition
and output digest.

No record may be admitted from these aggregates. Missing source identity remains
held; source-backed read paths stay available; no provider write, database
mutation, financial posting, deployment, credential transfer or name/address
inference is authorized.
