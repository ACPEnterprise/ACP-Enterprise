# OM1-B authoritative Price Book and LIA handoff

Date: 2026-11-28  
Branch: `work/om1b-authoritative-pricebook-lia-20261128`  
Starting candidate: `6bc06386e824cbbd46661a6267dea9f9a21d1661`  
Protected deployment: **not performed**  
Overall acceptance: **FAIL — browser and management/source gates remain open**

## Authoritative HCP recovery

The three owner-downloaded files remained unchanged in `~/Downloads`. Their
sizes, SHA-256 hashes, record counts, classifications, projection digests, and
financial totals are sealed in
`docs/quality/om1b-authoritative-hcp-pricebook-reconciliation-20261128.json`.

The two service files contain the same 317 source UUIDs and exactly matching
shared commercial fields. The larger file adds 46 service labor-allowance
records and 11 service material-allowance records and is the primary service
source. The smaller file is corroboration, not another 317 items. The materials
export contains 476 unique source UUIDs. Across both primary datasets there are
793 items and no duplicate source UUID or normalized item code.

This replaces the prior 218-service/361-material-row candidate packet as the
cutover source identity. It adds 99 services and 115 material rows (116 versus
the prior 360 unique candidates). Exact prior-description to HCP-name matching
accounts for 360 prior material rows / 359 HCP material identities. The old
service workbook has no stable HCP UUID, task-code, exact-name, or exact-
description crosswalk, so it must not be independently admitted beside this HCP
set. HCP UUID is the durable duplicate-prevention key.

The source contains 282 Plumbing and 35 Heating & Air Conditioning services.
Because active/inactive state is absent, the 35 HVAC records and all other
category selections remain management review—not automatic exclusions. All 317
service tax flags are false; 379 materials are taxable and 97 are non-taxable.

## Import and operational behavior

`backend/scripts/hcp_pricebook_export.py` is a read-only adapter. It validates
the HCP schemas and corroborating service projection, calculates custody hashes,
preserves source UUIDs, source price, cost, tax flag, unit, code, booking/markup
classification, labor/material allowances and limitations, and emits the
existing governed Price Book spreadsheet contract.

The normalized result has 793 draft items, 793 draft price revisions, 50
deduplicated categories, and one source cost component per item. Service `cost`
is retained as aggregate direct cost rather than being mislabeled as material or
equipment. Material `cost` remains material cost. The generic spreadsheet
contract remains backward compatible with files created before this field was
added.

No price or cost is invented. Missing descriptions use the source item name only
for the draft and remain flagged. Missing units become `unspecified`; one unknown
source unit is preserved verbatim. The export does not contain lifecycle state,
photos, or equipment, so none is inferred. The HCP prices remain exact draft
selling prices. Activation remains a separate permissioned management action.

In the isolated `acp_om1b_pricebook_20261128` database, qualification admitted:

- 50 categories;
- 317 services and 476 materials;
- 793 draft prices and 793 cost components;
- an exact replay with one receipt and no duplicate items;
- one disposable active service, immutable commercial snapshot, and Estimate
  line retaining the imported HCP amount and snapshot digest.

The qualification company and Estimate were inside an outer transaction and
rolled back. No Docker environment, HCP record, hosted All County record, or
protected business record was changed.

## LIA foundation

`backend/app/lia/intelligent_estimating.py` and
`docs/architecture/lia/intelligent-estimating-v1.md` establish the permanent
Luminary/Beacon/LIA/technician boundary. Tests cover complete and incomplete
pricing evidence, stale evidence, financial-minimum enforcement, management
thresholds, versioned mandatory Estimate clauses, accepted-language immutability,
condition-backed profitable upsells, permission-scoped coaching, four distinct
commission states, and verified continuous-learning admission.

This is an architectural foundation, not a claim that real All County break-even,
capacity, conversion, collection, compensation, or contractual policies are
present. LIA cannot calculate, publish, or mutate those values.

## Qualification and remaining failures

- Authoritative HCP parser and LIA contract unit suite: PASS.
- Full 793-row database import, idempotent replay, snapshot, and Estimate
  lineage: PASS.
- Original-source normalization: PASS; normalized SHA-256
  `0f855c8b0bec0354d78904f958901eafd25864e3468ce6827ab8c6f88c217794`.
- Real browser: **FAIL / host blocked**. A fresh Chrome DevTools probe could not
  open its local debugging target under the managed macOS sandbox. No screenshot
  or browser PASS is claimed. OM1-A's successful authenticated harness is the
  correct external-host method; it must be rerun against the integrated Price
  Book candidate at desktop, tablet, and mobile widths.
- Actual protected acceptance: **not performed**. All qualification data was
  isolated or synthetic.

Management must resolve the 39 zero-price services, 49 zero-cost services, one
zero-price material, four zero-cost materials, 92 missing descriptions, 331
missing units, 80 missing task codes, 109 missing part numbers, lifecycle state,
photographs, equipment absence, category/industry selection, tax approval,
effective dates, and activation. Fresh HCP acquisition is required only if the
owner expects lifecycle state, photographs, equipment, or other fields not in
these exports.

## Laptop Master integration

This branch retains the published mobile-navigation correction lineage and does
not change navigation or work-card styling. The prior Price Book migration
`z5a7c9e1g3i6` and OM1-A revenue migration `y4z6b8d0f2h5` are siblings from
`x3y5z7a9c1e4`. Laptop Master must reparent `z5a7c9e1g3i6` after `y4z6b8d0f2h5`
or add an explicit Alembic merge before protected integration.

After integration, rerun the authoritative import in a fresh isolated Company,
then use OM1-A's authenticated Chrome DevTools harness to verify Price Book
search/filter, draft edit, profitability display, Estimate selection and
immutable readback on desktop, tablet, and mobile. Do not activate or deploy
until management approvals and independent browser acceptance pass.
