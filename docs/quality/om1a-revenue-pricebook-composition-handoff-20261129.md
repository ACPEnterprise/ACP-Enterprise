# OM1-A Revenue Cycle / Price Book composition handoff

Date: 2026-11-29

Deployment: **not performed**

Protected acceptance: **not performed**

## Immutable inputs

- Laptop Master baseline, verified on `michaels-macbook-pro.local`:
  `6c54088da490dd665b33b447f81ff8a4d66acc6d`
- Preserved OM1-A revenue / Swipe-Pay readiness candidate:
  `ac8756b7a2dc374ae30331e87aa28487260771fe`
- OM1-B authoritative Price Book qualified code checkpoint:
  `2a918a3144e96da1268626ae183b299f07022782`
- OM1-B documentation checkpoint:
  `84b34cdfe420d2c6191667ecbe905c04a5db6d85`
- Composed implementation checkpoint:
  `89d714d24daee4176a4727e6f53e09aeec50e10d`

The composition was built in an isolated worktree. Laptop Master's integration
branch was not modified. Focused commits were replayed instead of merging whole
worker histories, preventing stale QBO, HCP, mobile, and deployment variants
from replacing the newer Laptop Master implementations.

## Compatibility corrections

- Added no-op Alembic merge `b7d9f1h3j5l8` with exact parents
  `a6c8e0g2i4k7` and `z5a7c9e1g3i6`.
- Preserved Laptop Master's atomic historical-Customer search state while
  admitting OM1-B's Price Book and governed custom Estimate pricing.
- Preserved the Laptop Master scheduling/dispatch browser expectations while
  retaining OM1-A revenue-cycle acceptance checks.
- Corrected Estimate copy so it accurately distinguishes immutable flat-rate
  prices from authorized, reason-bound custom prices.
- Added the missing fail-closed mutation classification for governed Price Book
  spreadsheet import. The durable Company-scoped receipt binds the idempotency
  key to the exact content digest.
- Corrected the Laptop-baseline historical-Customer search result typing without
  changing its runtime behavior.

## Exact qualified behavior

- Price Book snapshots retain active revision identity, source price, applied
  custom price, custom-price reason, quantity, amount, actor, and digest.
- Custom Estimate pricing requires Price Book read access at the route and
  Estimate-management authority in the service. Flat-rate override attempts
  fail closed.
- Accepted Estimate-to-Invoice conversion retains the exact Price Book snapshot
  IDs and digests on every Invoice line.
- Residential deposit, commercial progress, and new-construction final direct
  Invoice scenarios retain workflow/billing labels, customer documents, exact
  totals, unique contract sequences where applicable, and balanced preview-only
  accounting legs.
- Manual partial payment reduces the open balance, generates non-settlement
  receipt evidence, and produces exact balanced preview legs without a posting
  receipt or journal authority.
- Swipe-Pay is not registered as an executable adapter. No Square registration
  is required. Merchant processing remains disabled until authoritative
  Swipe-Pay documentation and separately governed credentials are admitted.

## Qualification evidence

- Fresh PostgreSQL 16 empty-to-head migration: **PASS**.
- Alembic heads/current: one merge head, `b7d9f1h3j5l8`: **PASS**.
- Merge-head downgrade to its declared parents and forward upgrade back to
  `b7d9f1h3j5l8`: **PASS**. The qualification harness now resolves a declared
  parent instead of issuing Alembic's ambiguous relative `-1` request.
- Alembic drift check: no new upgrade operations: **PASS**.
- Focused revenue, Estimate, Price Book, merchant, and provider tests:
  `101 passed` after rerunning the two custody tests from their required
  repository working directory.
- Full backend run before the mutation-registry correction:
  `4,137 passed`, `1 failed`, `12 skipped`. The sole failure was the missing
  Price Book spreadsheet-import classification.
- Corrected mutation, Price Book, and historical-Customer focused rerun:
  `36 passed`.
- Ruff: **PASS**, zero findings.
- Ruff format: **PASS**, 1,582 files formatted.
- MyPy: **PASS**, zero findings across 951 source files.
- Frontend: `175 files / 819 tests passed`; lint and production build **PASS**.
- Mobile: `20 suites / 163 tests passed`.

Local JavaScript qualification used Node 22.23.1 because Node 24 was not
installed on OM1-A. Both packages declare Node 24.22.3; the immutable hosted
workflow must therefore repeat frontend/mobile qualification on that exact
runtime before integration acceptance.

## Non-overclaiming boundaries

The current Estimate aggregate is workflow-neutral. The existing
Estimate-to-Invoice conversion is explicitly residential/standard and preserves
Price Book lineage. Commercial and new-construction staged Invoices are direct
Invoice workflows and do not claim Estimate or Price Book snapshot lineage.

An Invoice with billing type `deposit` is not the same as captured-receipt bank
deposit aggregation. Current accounting preview treats an issued deposit Invoice
as sales revenue; no owner-approved customer-advance liability or final-netting
policy is present. Those are product/accounting-policy gaps, not composition
changes, and were not silently redesigned in this assignment.

The 793 recovered HCP Price Book rows remain drafts. No recovered row, price,
tax flag, external provider, journal, payment, refund, customer communication,
or protected environment was activated or mutated.

## Laptop Master integration procedure

1. Fetch the published handoff ref and verify its exact SHA.
2. Review the focused history above `6c54088d`; do not re-merge the original
   worker branches.
3. Require the immutable hosted workflow on Node 24.22.3, including full backend,
   frontend, mobile, artifact construction, and independent verification.
4. Require one Alembic head and a fresh disposable migration/rollback check.
5. Run protected authenticated browser acceptance with synthetic active Price
   Book items. Keep all 793 HCP rows draft.
6. Exercise the exact supported scenarios and retain the non-overclaiming
   boundaries above. Do not mark full commercial/new-construction
   Estimate-to-staged-Invoice lineage accepted without a separately authorized
   product correction.
7. Keep merchant processing and Swipe-Pay activation disabled.

Rollback is the prior Laptop Master immutable application artifact. The merge
revision is a no-op; schema rollback must follow normal protected governance and
must not downgrade merchant or Price Book evidence after use.
