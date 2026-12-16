# OM2-B MOAB accounting operational acceptance queue

Date opened: 2026-12-16

## Candidate boundary

- Authoritative consolidated baseline: `8b7791d9c5ff7237423b3c242d7982e25e2e3062`.
- Baseline branch: `origin/work/moab-baseline-8b7791d9-20261216`.
- Successor branch: `work/om2b-moab-accounting-operational-acceptance-05`.
- Migration head: `n7r9t1v3x5z7` (fresh upgrade from zero verified).
- Environment: isolated non-production qualification only.
- External mutation authority: none. QBO writes, bank activation, financial
  posting outside the disposable runtime, money movement, and deployment are
  prohibited.

This queue does not supersede Laptop Master's Golden Workflow campaign. It is
limited to the accounting, source reconciliation, banking, reporting, and
inventory acceptance gaps recorded in the frozen MOAB capability register.

## Execution queue

| Order | Capability | Current evidence | Required acceptance | State |
| --- | --- | --- | --- | --- |
| 1 | Chart-to-General-Ledger traceability | The Accounting link supplied report and account query parameters, but the report route discarded them | The rendered report opens General Ledger with the selected account filter; API request retains that account identity | COMPLETE — focused UI/API regression, lint, and production build PASS |
| 1A | Journal approval separation | Approval incorrectly depended on journal-post authority and the UI reused the posting flag | Finance approval requires `COMPANY_ACCOUNTING_FINANCE_APPROVE`; posting remains independently gated by `COMPANY_ACCOUNTING_JOURNAL_POST` | COMPLETE — backend dependency and rendered-control regressions PASS |
| 2 | Native GL and financial statements | Authenticated API workflow posts a synthetic journal under distinct authority and independently ties Trial Balance, Balance Sheet, Profit & Loss, and account-scoped General Ledger with zero variance | Rendered browser qualification and independent reviewer reproduction | IN PROGRESS |
| 3 | Accounts receivable | Fresh-database authenticated acceptance completes estimate-to-job-to-invoice, applies two office-observed receipt-evidence records, produces a digest-bound customer receipt, proves balanced posting preview, reconciles native customer open balance to zero, denies cross-tenant access, and passes post-restart readback; settlement and accounting remain explicitly `not_asserted` / `not_posted` | Rendered native receivable history and aging; independent reviewer reproduction; source archive remains separately labeled | IN PROGRESS |
| 4 | Accounts payable | Repeatable authenticated API acceptance proves vendor and mapping setup, bill creation, singular replay, contradiction rejection, distinct approval, deterministic bill readback, aging, vendor-credit application, and separately authorized synthetic disbursement-evidence application with zero external money movement; operator UI exposes bill create/submit/approve, credit application, and evidence-only settlement application | Rendered browser receipt and independent reviewer reproduction (never payment release) | IN PROGRESS |
| 5 | Banking synchronization and reconciliation | Repeatable authenticated offline acceptance proves governed cash posting, statement preview/confirm, singular replay, transaction readback, zero-difference preparation, preparer submission, distinct reviewer close, and immutable history with no provider mutation or money movement | Rendered browser receipt and independent reviewer reproduction | IN PROGRESS |
| 6 | Inventory valuation | Repeatable authenticated acceptance proves distinct PO approval, actual-cost receipt, singular receipt replay, on-hand readback, explicit weighted-average policy, independently tied valuation, zero-variance physical count, and a source-linked balanced 49.36 native accounting preview whose replay is singular and contradiction fails closed; preview remains deliberately unposted | Rendered browser receipt and independent reviewer reproduction | IN PROGRESS |
| 7 | Duplicate prevention and corrections | Authenticated acceptance proves exact journal, AP bill, AP settlement-evidence, bank statement, and inventory receipt replay remains singular; contradictory journal, AP bill, and reversal evidence fails closed; a separately authorized posted reversal retains the immutable posted original and explicit `reversal_of_id` lineage while recomputed statements remain at zero unexplained variance | Rendered correction lineage and independent reviewer reproduction | IN PROGRESS |
| 8 | QBO protected reconciliation | QBO source, historical archive, opening adapter, A/R-A/P readback, and close-control suites pass 221 tests; 11 protected-package tests skip explicitly because sealed Laptop custody is unavailable on this machine, and no configured production evidence root is present | Authorized custody read, digest verification, source-to-ledger crosswalk, and zero unexplained variance after approved dispositions | EXTERNAL EVIDENCE REQUIRED — Laptop Master / OM2-A custody |
| 9 | Full regression and exact-candidate seal | Consolidated successor frontend lint/build and 179 files / 845 tests pass; accounting, accounting-contract, AP, financial-reporting, inventory, and QBO-source selection passes 521 tests against a disposable PostgreSQL database, with 11 explicit protected-custody skips. Authenticated successor API acceptance passes with zero unexplained variance | Rendered browser receipt and independent reviewer reproduction | IN PROGRESS |

## Protected source controls that must not be hidden

- Historical QBO source is not native TwelveHats Accounting until separately
  admitted and reconciled.
- The archived gross open-invoice balance, provider A/R control, unapplied
  payments, and remaining crosswalk difference retain their disclosed source
  definitions until authorized evidence resolves them.
- Pending bank-feed rows remain unposted evidence. Similar or repeated rows are
  never deleted or posted automatically.
- Synthetic qualification can prove calculation and workflow behavior; it is
  not actual All County financial acceptance.
- This machine has no `/var/lib/acp-qbo-production-evidence`,
  `/opt/acp/qbo-production-evidence`, or disposable equivalent. Protected QBO
  archive tests therefore identify their custody dependency by explicit skip;
  synthetic fixtures are not substituted for the missing All County package.

## Successor progress

- The accepted accounting tranche was selectively transplanted onto the
  authoritative `8b7791d9` baseline. Authorized Banking currency-integrity,
  reconciliation-evidence, and residual-control corrections were then applied
  without importing the parallel payroll changes or the quarantined protected
  history lineage. The resulting migration graph has one head and a fresh
  database upgrades from zero to `n7r9t1v3x5z7`.
- The consolidated backend selection passes 521 tests. Eleven QBO package tests
  skip only because the sealed Laptop custody package is not present; the
  qualification does not replace those inputs with synthetic All County data.
  The complete frontend passes 179 files / 845 tests, repository lint, and the
  production build.
- The QBO accountant-decision runtime and its negative-control tests match the
  coordination correction at `f57bc162` exactly: duplicate Payment identities,
  missing or malformed monetary evidence, sub-cent ambiguity, impossible
  unapplied totals, unsupported currency, and empty Invoice links fail closed.
  No HCP recovery files from that coordination commit were imported; those
  remain under OM2-A ownership.
- QBO projection now binds each emitted decision to the admitted envelope and
  bounded snapshot evidence, with negative controls for missing, reordered, or
  contradictory projection material. Financial statements retain complete
  posted-ledger provenance and reject incomplete source coverage rather than
  silently presenting partial totals.
- The rendered-browser harness now requires the final runtime scope and visits
  Trial Balance, Balance Sheet, Profit & Loss, account-scoped General Ledger,
  A/P, Banking, and Inventory before issuing a receipt. Its JavaScript syntax
  check passes locally; Chromium execution remains assigned to Laptop Master.
- The successor additionally preserves exact report and receivable scope,
  operator-safe A/P Company context, decimal-safe presentation, and complete
  ledger evidence in financial statements. The latest authenticated disposable
  successor runtime served on loopback port 18291 and passed the accounting acceptance harness with
  `zero_unexplained_variance=true`; its mode-0600 receipt remains outside Git.
  This is synthetic technical qualification, not protected All County or owner
  acceptance.

- Chart of Accounts drilldown now carries the exact account identity into the
  native General Ledger request and provides an explicit clear-filter action.
- Journal approval requires Finance approval authority; journal posting remains
  a separately permissioned action.
- `scripts/accounting-operational-acceptance.py` exercises an isolated synthetic
  journal from creation through independent approval and posting, proves exact
  replay does not duplicate, rejects contradictory provenance, and independently
  recomputes four native reports to zero unexplained variance. Its receipt marks
  the fixture synthetic and never claims All County operational acceptance.
- `ACCOUNTING_ACCEPTANCE=true` selects the authenticated accounting checks in
  `frontend/tests/real-browser-workflow.mjs`. The mode checks rendered operator
  text and captures hashed screenshots for Accounting, account-scoped General
  Ledger, Accounts Payable, disconnected Banking, and Inventory. Execute it in
  Laptop Master's qualified Chromium runtime with the mode-0600 synthetic
  credential and accounting receipt files; this managed host did not expose a
  Chrome debugging endpoint, so local rendered acceptance remains pending.

  ```bash
  OM2B_SERVING_SHA="$(git rev-parse HEAD)" \
  ACCOUNTING_ACCEPTANCE=true \
  OM2B_CHROME_EXECUTABLE="<approved-chromium-executable>" \
  node frontend/tests/real-browser-workflow.mjs \
    "<isolated-runtime-url>" \
    "<mode-0600-owner-credential-file>" \
    "<mode-0600-accounting-receipt-file>" \
    "<mode-0600-browser-receipt-file>" \
    accounting
  ```

  The browser receipt must identify the exact serving SHA and retain
  `all_county_operational_acceptance=false`. A PASS proves rendered synthetic
  qualification only; it does not satisfy protected QBO or owner acceptance.
  The API receipt is bound to a required exact lowercase candidate SHA, and the
  rendered-browser harness refuses Accounting qualification unless that receipt
  SHA equals the independently supplied serving SHA. The browser receipt also
  records the SHA-256 digest and contract of the exact API receipt it consumed,
  producing a reproducible source-to-rendered evidence join.
  Before creating any synthetic financial evidence, the API harness now also
  requires live healthy PostgreSQL and Redis connectivity and an explicitly
  non-production runtime whose reported version equals that candidate SHA.
  `scripts/verify-accounting-operational-acceptance.py` independently verifies
  the mode-0600 Accounting and A/R API/browser receipt pairs, both exact digest
  joins, required rendered routes, correction lineage, zero financial variance,
  and every no-mutation safeguard. A/R cannot pass this combined verifier until
  its API and rendered receipts are regenerated with exact-candidate binding;
  the earlier unbound API receipt is retained as historical evidence only.
- Accounts Payable publishes bounded, deterministic, Company-scoped vendor and
  mapping readback plus Branch-scoped bill readback. The operator interface now
  supports vendor and mapping setup, source-backed draft entry, submission,
  distinct approval, and aging. Repeatable synthetic acceptance proves replay
  and contradiction controls, applies a vendor credit, and records separately
  authorized synthetic disbursement evidence to close the disposable bill.
  The receipt explicitly records zero external money movement; this evidence
  workflow does not release or represent an actual payment. Permission-gated
  operator forms preserve the same boundary, require a separate named approver,
  and collect no banking credentials.
- Offline Banking acceptance uses only a disposable statement fixture. It ties
  a posted cash journal to a mapped bank account, proves safe import replay,
  closes at zero difference under a distinct reviewer, and reads the closed
  reconciliation from immutable history. Provider calls and money movement are
  explicitly zero.
- Inventory valuation remains fail-closed without actual receipt cost and an
  active supported valuation policy. With isolated synthetic authority, four
  units received at 12.34 independently tie to 49.36 under weighted average;
  receipt replay remains singular and the physical count closes at zero
  variance. A native `inventory_valuation` operation now retains the receipt as
  provenance and binds the 49.36 valuation to equal draft debits and credits.
  Exact preview replay remains singular, contradictory provenance is rejected,
  and no ledger post is asserted or executed.
- Native Accounts Receivable was qualified against a newly migrated disposable
  database rather than reused fixture state. The persisted synthetic Invoice
  total was 240.75, two office-observed receipt records reconciled open balance
  to 0.00, and fresh-process readback passed. The evidence deliberately asserts
  neither bank settlement nor ledger posting. The acceptance factory supports
  `REVENUE_CYCLE_BROWSER_ACCEPTANCE=false` for managed-host API qualification;
  this defers rather than bypasses the separately required rendered-browser gate.
- Native correction acceptance now reverses a posted synthetic journal under
  separate preparation and approval/posting authority. Exact reversal replay
  returns the same authority, contradictory evidence returns conflict, the
  immutable original remains posted, and the posted reversal retains its exact
  predecessor ID. Trial Balance, Balance Sheet, Income Statement, and scoped
  General Ledger are independently recomputed after the correction with zero
  unexplained variance.

## Coordination seams

- OM2-A: protected QBO/HCP evidence custody, manifests, source definitions, and
  historical relationship crosswalks.
- OM1/payroll lane: only accepted payroll posting previews and liabilities;
  this branch does not change payroll calculation or execution.
- OM2 Enterprise and Laptop Master: integration baseline, Golden Workflow
  non-overlap, independent browser review, and all deployment decisions.
