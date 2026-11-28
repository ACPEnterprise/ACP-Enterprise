# OM1-B Price Book operational-readiness handoff

Date: 2026-11-28  
Execution identity: OM1-B  
Branch: `work/om1b-pricebook-operational-readiness-20261128`  
Baseline: `b9f25e26a5d905db0789d2cb42fb2fe9106e5e7f`  
Acceptance disposition: **FAIL — external source and real-browser gates remain open**

## Scope and boundaries

This candidate is based on the published mobile-navigation recovery and does not
modify the shared navigation shell or the approved work-card styling. It did not
deploy, access or mutate HCP, mutate hosted All County data, alter QuickBooks, or
activate any Price Book price. All database qualification used the isolated local
database `acp_om1b_pricebook_20261128` on the already-running PostgreSQL service.
No Docker environment was started.

Protected All County acceptance has **not** occurred. The results below are
isolated engineering qualification using preserved source packets and synthetic
test records.

## Recovered source truth

The machine-readable inventory is
`docs/quality/om1b-pricebook-source-recovery-20261128.json`.

- 16 categories and 218 service candidates are present in the sealed packet.
- All 218 service rows contain codes, names, customer descriptions, configured
  labor allowances, standard price candidates, and aggregate-material-cost
  fields. Of those cost fields, 194 are non-zero and 24 explicitly have no
  component cost.
- 179 services are safe for draft admission. 39 water-heater rows remain held
  for source conflicts. No candidate is authorized for activation.
- 361 material rows are preserved, representing 360 unique candidate identities.
  Part `828627` occurs on source rows 43 and 64 and remains held as a duplicate.
- The located Numbers file has SHA-256
  `0b6914647b7787085e6c598e101f92bf435d0764506382f034e3e58e12ff2487`,
  contains the same 361 rows, and its normalized projection exactly matches the
  committed material packet. Its filename is not treated as certified vendor
  identity.
- Aggregate evidence totals are USD 260,659.00 standard service prices,
  USD 234,630.00 Essential-member prices, USD 221,560.00 Plus-member prices,
  USD 208,545.00 Premier-member prices, USD 391,245.00 after-hours prices,
  502.95 configured labor hours, USD 37,151.00 aggregate service material costs,
  and USD 27,291.14940254799828953 vendor-material costs.
- No HCP-native Price Book export is in preserved custody. HCP active/inactive
  state, item photographs, HCP-only categories, HCP-native identifiers,
  equipment absent from the packet, certified tax classifications, material
  customer prices, and vendor identity therefore remain unresolved.

No missing price or cost was invented. A blank material customer price remains
blank, not zero.

## Operational candidate

The candidate adds explicit `service`, `material`, and `equipment` item types;
flat-rate and custom pricing modes; units of measure; same-origin image
references; item-type filtering; mobile-safe technician catalog fields; and
gross-margin percentage alongside the existing price, cost, gross-profit, and
cost-readiness calculations.

Governed CSV interchange is create-only, draft-only, transactional, permission
checked, and idempotent. Preview reports row-specific errors. Apply cannot
activate a price, overwrite an item identity, rewrite existing price history, or
reinterpret an absent cost as zero. Read-only exports redact internal notes and
costs; Price Book managers receive those fields. Import receipts retain hashes
and counts, not raw source files.

Existing capabilities remain authoritative for category/subcategory hierarchy,
immutable price revisions, tax review, labor/material/direct-cost components,
Good/Better/Best option groups, individual and bulk adjustments, search and
filtering, role separation, audit history, estimate selection, invoice/job
snapshots, and historical price preservation.

## Revenue-cycle integration contract

The Price Book and Estimate implementation is unchanged between this branch's
baseline and `origin/work/om1a-revenue-cycle-readiness-16` at
`8c620d396f2ffa7fa630c5eecc6de78cfdfd7903`. Estimates select active Price Book
versions and retain immutable commercial snapshots, so invoices and historical
documents do not follow later Price Book revisions.

Laptop Master must reconcile migration ordering during protected integration.
This branch's revision `z5a7c9e1g3i6` descends from `x3y5z7a9c1e4`, as does
OM1-A's revenue revision `y4z6b8d0f2h5`. After OM1-A is integrated, reparent
`z5a7c9e1g3i6` to `y4z6b8d0f2h5` (or create an explicit Alembic merge revision)
before running the protected zero-to-head migration gate. OM1-B did not merge or
rewrite OM1-A's published work.

## Qualification evidence

- Alembic zero-to-head: PASS, ending at `z5a7c9e1g3i6`.
- Alembic downgrade to `x3y5z7a9c1e4` and upgrade back to head: PASS.
- Ruff on all changed backend, migration, test, and inventory files: PASS.
- Mypy on Price Book and changed field-service code: PASS.
- Backend Price Book + Estimates + Invoicing + Field Service: 116 passed.
- Frontend Vitest: 175 files, 816 tests passed.
- Focused Price Book + Estimates frontend suite: 26 passed.
- Changed-file ESLint: PASS.
- Frontend TypeScript build and Vite production build: PASS.
- Full frontend ESLint: FAIL only at the unchanged baseline file
  `frontend/src/components/customers/HistoricalCustomerSearch.tsx:26`, rule
  `react-hooks/set-state-in-effect`. This branch has no diff for that file.
- Real-browser responsive/authenticated acceptance: BLOCKED. Both cached
  Chromium and system Chrome terminate before a debugging target is available.
  The captured Chromium fatal is
  `bootstrap_check_in ... MachPortRendezvousServer: Permission denied (1100)`.
  No screenshots or browser PASS claim were fabricated.

## Remaining gates and required authority

1. An authorized HCP Admin or Office Staff user must export both Services and
   Materials from HCP Price Book settings and deliver the resulting CSV files
   into approved evidence custody. HCP emails the exports to the authenticated
   account user; OM1-B did not initiate that external action.
2. Owner/accountant authority must resolve tax classifications, the 39 service
   conflicts, the duplicate material identity, vendor identity, material selling
   prices, and explicit price/tax/effective-date/activation approvals.
3. Laptop Master must reconcile the Alembic sibling revisions described above.
4. An operator outside the Codex macOS sandbox must run authenticated browser
   acceptance on the integrated candidate at desktop, tablet, and mobile widths,
   covering item creation/edit/search, spreadsheet preview/apply, Estimate
   selection, profitability display, theme behavior, and restart persistence.

Until all four gates pass, this candidate must remain non-production and must not
be described as a complete commercially active All County Price Book.
