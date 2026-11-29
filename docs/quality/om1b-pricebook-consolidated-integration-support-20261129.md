# OM1-B Price Book consolidated integration support

Date: 2026-11-29
Execution identity: OM1-B
Price Book source branch: `work/om1b-authoritative-pricebook-lia-20261128`
Published handoff tip: `84b34cdfe420d2c6191667ecbe905c04a5db6d85`
Deployment or protected import: **not performed**

## Authority and integration inputs

The exact Price Book handoff tip is published at
`origin/work/om1b-authoritative-pricebook-lia-20261128`. The latest observed
Laptop Master consolidated recovery line is
`origin/handoff/p0-final-correction-recovery-6783a78` at
`1681f5c88d01a8310d7cd1b2474efbb6f7857233`. This is the baseline used for the
read-only compatibility assessment; Laptop Master remains the authority that
accepts or supersedes it for protected integration.

The other observed candidate inputs are:

- Revenue-cycle readiness:
  `origin/handoff/om1a-revenue-cycle-swipepay-readiness-ac8756b7` at
  `ac8756b7a2dc374ae30331e87aa28487260771fe`; revenue implementation migration
  head `z5b7d9f1h3j6`.
- Read-only banking:
  `origin/work/om2-chase-banking-financial-intelligence-p0` at
  `afbabee1d68898e878d7b87b0d707d5590c3d123`; its implementation checkpoint is
  `0cb8235a321e602f91cd8c8ee9412764ef795b12`, and the banking migration head
  currently declares `y4z6b8d0f2h5`.
- Price Book: published handoff tip above; migration head `z5a7c9e1g3i6`.

No candidate is represented here as protected integration acceptance.

## Compatibility disposition

The isolated Price Book candidate passes the canonical lineage check with one
head (`z5a7c9e1g3i6`), no duplicate revisions, no missing parents, and lineage
digest `178149c31bc680138f30cffb0ea0b15bb1b8c78f59dde4df17bd713e628f1997`.

A read-only Git merge-tree assessment against the implementation trees found:

- Price Book plus revenue cycle: no textual merge conflict.
- Laptop Master baseline plus Price Book: one add/add evidence conflict in
  `docs/quality/om1b-pricebook-operational-acceptance-handoff-20261129.md` because
  Laptop Master already admitted that packet, plus one content conflict in
  `frontend/src/components/customers/HistoricalCustomerSearch.tsx`. Keep the
  baseline's normalized evidence copy while preserving the Price Book lint
  correction and the baseline's later customer behavior.
- Price Book plus banking: one unrelated conflict in
  `backend/tests/workforce/test_field_readiness_contract.py`; preserve both
  technician-readiness assertions.

The banking support packet's single-head result is valid only against the
pre-revenue baseline it rehearsed. There is one fail-closed database blocker in
the combined graph. Revenue
`y4z6b8d0f2h5_expand_manual_payment_methods.py` and banking
`y4z6b8d0f2h5_create_bank_provider_connections.py` contain different operations
but declare the same Alembic revision ID, `y4z6b8d0f2h5`. Neither migration may
be admitted to a protected database in that state.

Laptop Master should reconcile the combined candidate before any database
upgrade:

1. Preserve revenue `y4z6b8d0f2h5` and its child `z5b7d9f1h3j6` as published.
2. Assign the not-yet-protected banking migration a new repository-unique
   revision ID and rename its file to match. Retain its parent
   `x3y5z7a9c1e4`; do not alter its table operations.
3. Add one no-op Alembic merge revision whose parents are
   `z5a7c9e1g3i6`, `z5b7d9f1h3j6`, and the renamed banking revision.
4. Run `./scripts/migration-lineage --require-single-head`, then upgrade a
   disposable database from `x3y5z7a9c1e4` through the merged head and exercise
   downgrade only under the repository's normal destructive-test controls.
5. Do not apply any of these migrations to a protected database until the
   single-head evidence is attached to Laptop Master's integration receipt.

This leaves Price Book behavior unchanged and avoids reparenting an already
published isolated migration to a revision absent from its branch.

## Source reconciliation

The originals in the OM1 Downloads custody location still match the sealed
hashes:

| Source | Rows represented | SHA-256 |
|---|---:|---|
| Primary services | 317 | `8489e81c84684f49441159cbd65c191ed510cb8eb036340a07bff49027858a2c` |
| Corroborating services | 317 | `a3b28d765652bf46f0475f14aef6bd6c10ec52ec3d402946b2e86d2c372100b2` |
| Primary materials | 476 | `56631fdaaefc0ec6fda17f98f8aa761dfcaeb11faf20c855d2be1e7900bd7823` |

The authoritative projection is 50 categories, 317 services, 476 materials,
793 total items, zero duplicate source UUIDs, and zero duplicate normalized
item codes. Selling-price totals are `$266,810.93` for services and `$84,343.14`
for materials. Source-cost totals are `$106,368.81` and `$37,160.86`
respectively. The normalized draft digest is
`0f855c8b0bec0354d78904f958901eafd25864e3468ce6827ab8c6f88c217794`.

The machine-readable evidence remains
`docs/quality/om1b-authoritative-hcp-pricebook-reconciliation-20261128.json`.
The owner decision surface remains
`docs/quality/om1b-pricebook-management-review-register-20261129.md`.

## Protected draft-import preparation

The import is prepared but deliberately not executed. After Laptop Master has
accepted the combined single-head migration and the owner has named the target
qualification Company, an authorized operator with
`COMPANY_PRICE_BOOK_MANAGE` should:

1. Recheck all three custody hashes and generate a fresh private normalized CSV
   with `backend/scripts/hcp_pricebook_export.py`. Do not hand-edit the output.
2. Use Price Book **Preview import** first. Require exactly 793 rows, 50 new
   categories, 793 new items, 793 new draft price versions, the sealed payload
   digest, and zero validation issues.
3. Confirm the target Company identity in a separate authenticated readback.
   The target must be the owner-authorized isolated qualification Company, not
   hosted All County unless separately authorized in writing.
4. Use **Apply as drafts** once with a retained idempotency key. Require the
   receipt to report 50 categories, 793 items, 793 price versions, and zero
   activations. Replay the same key and payload once and require `replayed=true`.
5. Read back 50 categories, 793 draft items, 793 draft prices, and 793 cost
   components. Reconcile financial totals and retain the audit entry and
   payload digest.
6. Do not call the activation workflow. Draft import is not price publishing,
   tax approval, hosted deployment, or operational acceptance.

## Owner publishing review

Publishing remains blocked pending explicit management decisions for 40
zero-price records, 53 zero-cost records, 92 missing source descriptions, 331
missing units, one unrecognized unit, 80 missing task codes, 109 missing part
numbers, all lifecycle states, all tax classifications, all effective dates,
and absent photographs/equipment source data. No missing value may be invented.

The 35 HVAC services remain preserved as drafts and excluded from activation
until management records an explicit disposition. Source tax flags are evidence
only and do not authorize TwelveHats tax treatment. Owner review must identify
an approved bounded publishing set; it must not silently approve all 793 rows.

## Laptop Reviewer browser packet

Do not repeat the sandbox-blocked OM1 local browser startup. Laptop Reviewer
should use its supported normal browser environment against the exact integrated
candidate and an isolated authenticated qualification Company.

Required evidence:

- Exact integrated Git SHA, backend/frontend build identity, Company ID, user
  identity, effective permissions, browser/version, viewport, and timestamp.
- Service and material search plus category navigation against the 793 drafts.
- Exact source selling price and cost display, with unavailable margin stated
  where source cost is missing or zero.
- A separately created synthetic active item selected into an Estimate; do not
  activate any recovered HCP row solely for this test.
- An authorized synthetic custom Estimate line and immutable persistence
  readback in a second authenticated session.
- Desktop 1440px, tablet 768px, and mobile 390px screenshots, including the
  preserved mobile overlay navigation behavior.
- Explicit confirmation that all 793 recovered items remained draft and that
  no hosted deployment, provider write, tax activation, or price activation
  occurred.

Automated technical qualification is not protected operational acceptance.
Browser qualification is pending until Laptop Reviewer returns this evidence.
