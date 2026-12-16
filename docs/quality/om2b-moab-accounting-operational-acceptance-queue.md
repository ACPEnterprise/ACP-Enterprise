# OM2-B MOAB accounting operational acceptance queue

Date opened: 2026-12-16

## Candidate boundary

- Frozen application baseline: `989e89d08046083067fc345862a124b8ba5557bb`.
- Frozen review packet: `28a1abe7c5b715812d19d71538155fe6e7d237bf`.
- Successor branch: `work/om2b-moab-accounting-operational-acceptance-01`.
- Authoritative consolidated baseline observed 2026-12-16:
  `8b7791d9c5ff7237423b3c242d7982e25e2e3062` on
  `work/moab-baseline-8b7791d9-20261216`.
- GitHub's authoritative comparison reports this successor and the consolidated
  baseline as diverged from common ancestor
  `989e89d08046083067fc345862a124b8ba5557bb`: implementation checkpoint
  `f047eddc15960a574b7e0aa6e0ebe6e067dbd02f` is 18 commits ahead and 247
  commits behind. Direct integration of this lineage is prohibited;
  accepted deltas require selective transplant and requalification on an
  isolated `8b7791d9` successor.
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
| 1 | Chart-to-General-Ledger traceability | The Accounting link supplied report and account query parameters, but the report route discarded them | The rendered report opens General Ledger with the selected account filter; API request retains account, Branch, and date scope across reload and browser navigation | COMPLETE — focused UI/API reload regression, lint, and production build PASS |
| 1A | Journal approval separation | Approval incorrectly depended on journal-post authority and the UI reused the posting flag | Finance approval requires `COMPANY_ACCOUNTING_FINANCE_APPROVE`; posting remains independently gated by `COMPANY_ACCOUNTING_JOURNAL_POST` | COMPLETE — backend dependency and rendered-control regressions PASS |
| 2 | Native GL and financial statements | The synthetic authenticated API harness posts a journal under distinct authority and independently ties Trial Balance, Balance Sheet, Profit & Loss, and account-scoped General Ledger with zero variance | Authenticated rendered browser qualification and independent reviewer reproduction | IN PROGRESS |
| 2A | Financial-report evidence integrity | Independent synthetic projection review reproduced a ledger-cutoff collision when monetary values change without line identity/version/digest changes; malformed source digests, inconsistent per-line journal headers, and automated-source replay are not yet fully rejected | Bind economic values, account/scope and provenance into the evidence checksum; validate every projected header/digest; prove replay prevention while retaining explicitly authorized reversal/split semantics | BLOCKED — consolidated baseline and single implementation owner required |
| 3 | Accounts receivable | Revenue-cycle API acceptance and source archive controls exist; the rendered queue now uses exact decimal aggregation and keeps currencies separate | Rendered native receivable history and aging reconcile to synthetic invoices/payments; source archive remains separately labeled | IN PROGRESS — exact rendered aggregate and currency-separation regressions PASS |
| 4 | Accounts payable | Tenant/Branch-scoped vendor and bill readback plus permission-separated submit/approve queue are implemented on this successor | Rendered vendor, bill, duplicate review, approval, aging, credit, and disbursement-preview workflows with no money movement | IN PROGRESS |
| 5 | Banking synchronization and reconciliation | Import, matching, separation-of-duties, cash-flow, and immutable-history contracts exist; reconciliation display and cash-flow aggregation now preserve explicit currency and exact statement coverage | Rendered disconnected/import state, deterministic matching, exception review, prepare/submit/distinct close, replay readback, and zero-difference control | IN PROGRESS — focused rendered/backend currency and coverage regressions PASS |
| 6 | Inventory valuation | Inventory ledger, receiving, adjustments, counts, and receipt-cost readiness exist; positive on-hand inventory is explicitly blocked pending a valuation-method policy | Rendered receipts/issues/counts and independently recomputed quantity and value controls tie to accounting preview | BLOCKED — explicit valuation policy and database-backed qualification runtime required |
| 7 | Duplicate prevention and corrections | Idempotency, source identity, reversal, and duplicate-hold controls exist | Exact replay produces one authority; contradiction fails closed; correction retains original and reversing lineage | READY |
| 8 | QBO protected reconciliation | Sealed archive controls report source-level zero differences with disclosed AR and bank-feed exceptions | Authorized custody read, digest verification, source-to-ledger crosswalk, and zero unexplained variance after approved dispositions | EXTERNAL EVIDENCE REQUIRED |
| 9 | Full regression and exact-candidate seal | Frozen baseline passed 4,178 backend and 825 frontend tests | Successor focused and complete regressions, migration graph, build, authenticated browser receipt, and independent reviewer reproduction | PENDING |

## Coordinated source-reconciliation findings

OM2-A's independent offline review has identified source-admission cases that
remain outside this UI branch and must fail closed before protected QBO
acceptance:

- payment decision totals must be derived from unique source decisions rather
  than repeated decisions;
- missing payment amount or currency cannot be normalized to a fabricated zero
  USD value;
- an Invoice without a usable source transaction identity cannot silently skip
  review;
- a non-USD OFX currency declaration cannot be silently converted to USD; and
- CSV source identities must normalize equivalent decimal spellings such as
  `10.0` and `10.00` before replay/duplicate evaluation.

These findings are assigned to the historical-source reconciliation lane for
an exact correction SHA and replay evidence. This branch will consume that
candidate only after Laptop Master provides the consolidated baseline; it does
not duplicate or preempt the source owner.

Independent synthetic review also identified a native financial-reporting
integrity gap: the current ledger cutoff binds journal/line identities,
versions, and source digest, but not the projected debit, credit, account, or
scope facts. Consequently, changed economics can retain the same cutoff and
report checksum when those four identity fields are held constant. The same
review demonstrated that whitespace/non-hex source digests, contradictory
headers on later lines of a journal, and an automated source replayed under a
new journal identity are not all rejected by the projection validator. This is
a synthetic projection finding, not evidence of a protected database defect.
Implementation is held for Laptop Master's consolidated baseline and one
designated owner so reversal and authorized-allocation semantics are not
silently redefined by competing patches.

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

## Inventory qualification boundary

The isolated shell's inventory/purchasing run passed 17 non-database tests and
encountered 77 fixture-setup errors before application assertions because its
configured PostgreSQL host `postgres` is not resolvable from this runtime.
Docker inspection is also outside this managed sandbox. These are qualification
infrastructure errors, not application failures or operational acceptance.
Existing receipt-cost evidence deliberately reports
`VALUATION_METHOD_POLICY_REQUIRED` for positive on-hand stock. No FIFO,
weighted-average, standard-cost, or other valuation policy is inferred, and no
inventory or financial record was changed.

## Successor progress

- Chart of Accounts drilldown now carries the exact account identity into the
  native General Ledger request, retains account, Branch, and date scope across
  full reload and browser history, and clears the account explicitly without
  discarding the remaining scope. A reversed URL period is not executed. A
  scoped 404 is reported neutrally and never converted into a zero balance or a
  claim that all native Accounting is absent.
- Native receivables totals are aggregated with exact decimal arithmetic rather
  than binary floating point. Different currencies remain separate in the
  rendered total, and malformed decimal values fail closed instead of being
  silently coerced. This qualifies synthetic native presentation behavior; it
  does not reconcile or accept protected QBO A/R evidence.
- Native statements and banking reconciliation now use exact decimal display.
  Reconciliation preview uses the selected bank-account currency. Company cash
  flow fails closed instead of aggregating mixed-currency bank accounts or
  journals, and it reports a canonical bank balance only when exactly one
  closed statement covers every active account for the requested full period.
  No conversion rate is inferred and no banking action is executed.
- Reconciliation preparation is bound to a fresh server-derived preview rather
  than trusting client-supplied book, cleared, or outstanding totals. Non-zero
  or unresolved previews cannot be prepared; stale snapshots fail closed. The
  immutable evidence digest includes cent-normalized ending, book, cleared, and
  outstanding values and requires a lowercase hexadecimal SHA-256 source
  digest. It also binds the statement/account currency even when the statement
  selects no transactions. Statement evidence, posted transactions, and
  bank-ledger entries must match the selected account currency.
- Accounts Payable now exposes authorized vendor and bill readback, ordered
  deterministically and Branch-scoped. The rendered queue supports draft
  submission and independent approval only when the corresponding permission
  is present. It does not release payment or create a disbursement.
- Exact successor qualification at
  `27b972928cbd73c725656b06b6c86a1b94ab1f08`: 177 frontend test files / 830
  tests pass; the production frontend build passes; the focused accounting,
  reporting, A/P, posting, close-control, and QBO backend set passes 118 tests.
  Full database-backed and authenticated rendered browser qualification remain
  outstanding and are not represented as operational acceptance.
- Exact operator-surface successor `e4790f8c68c5b6a27c55c99c71938acf642fcff8`
  passes targeted lint, 21 focused rendered/unit tests, the production frontend
  build, and the complete frontend regression of 178 files / 836 tests. This
  verifies synthetic interface behavior only; authenticated browser and
  protected-source acceptance remain open gates.
- Currency/coverage successor `cd37981c949129641af12391c65310aab9bad52a`
  passes 9 focused backend tests, Ruff, MyPy, 27 focused rendered/unit tests,
  the production frontend build, and the complete frontend regression of 178
  files / 838 tests. These are isolated synthetic controls, not bank activation
  or actual All County financial acceptance.
- Reconciliation-binding successor
  `8b2fab114296c5f7ad7008d5d768ca199670c73e` passes 30 focused banking,
  preparation, authority, and router tests plus Ruff and MyPy. The acceptance
  harness and browser workflow hooks pass syntax/compile validation; actual
  authenticated browser execution remains a separate gate.
- Currency-bound isolated-acceptance successor
  `12ac1e03e6037119e1c18a848c24ad0c75afdfec` passes 32 focused banking,
  authority, router, and acceptance-harness tests; 11 rendered Banking tests;
  Ruff, MyPy, ESLint, script syntax checks; the production frontend build; and
  the complete frontend regression of 178 files / 838 tests. The harness now
  refuses non-loopback targets, requires explicit synthetic fixture-mutation
  authority and the expected company identity, and creates its mode-0600
  receipt exclusively without overwriting an existing path. These controls do
  not constitute authenticated rendered or protected All County acceptance.
- Fail-closed harness successor
  `f047eddc15960a574b7e0aa6e0ebe6e067dbd02f` passes 35 focused banking,
  authority, router, and harness tests plus Ruff and script compilation. Before
  fixture creation, the harness now binds a non-production runtime environment,
  exact serving SHA, loopback target, expected company, and unused receipt path.
  It rejects redirects, same-actor preparation/approval, missing report deltas,
  wrong company or Branch report scope, absent journal/account/source-digest
  traceability, and invalid or non-independent statement checksums. This is
  harness qualification only; no authenticated runtime execution occurred.
- Branch/ledger-trace harness successor
  `d077e55b1d42311549fc25cfb0f8771f35626eff` passes 37 focused banking,
  authority, router, and harness tests plus Ruff and script compilation. The
  credential contract now identifies the exact disposable Branch and expected
  runtime environment. Every report must retain that company, Branch, and USD
  currency; the fixture General Ledger result must contain exactly one matching
  account line with the expected amount, source identity/digest, and distinct
  preparer/approver identities. This remains isolated synthetic qualification.
- Exact-report-quality successor
  `fba9cbc35b4d5e24468f62271ca650a8ca3308f6` retains the 37-test focused
  pass while adding stricter evidence gates: all reports must declare complete,
  current, reconciled, integrity-passed quality with zero variance; General
  Ledger must echo the requested account; and the newly created fixture account
  must contain exactly one fully reconciled ledger row. No protected source or
  runtime was mutated during this qualification.
- Typed-report-contract successor
  `771230b57432040123ff81bff8b1c8abd13ed140` passes 38 focused controls and
  binds every manifest to its requested report name. Trial Balance and Balance
  Sheet must be reconciled; Income Statement and General Ledger must use the
  service contract's explicit `not_applicable` reconciliation state. This
  prevents both false acceptance and rejection of valid native report output.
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

## Coordination seams

- OM2-A: protected QBO/HCP evidence custody, manifests, source definitions, and
  historical relationship crosswalks.
- OM1/payroll lane: only accepted payroll posting previews and liabilities;
  this branch does not change payroll calculation or execution.
- OM2 Enterprise and Laptop Master: integration baseline, Golden Workflow
  non-overlap, independent browser review, and all deployment decisions.
