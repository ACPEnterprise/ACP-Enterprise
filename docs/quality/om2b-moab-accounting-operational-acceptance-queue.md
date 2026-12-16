# OM2-B MOAB accounting operational acceptance queue

Date opened: 2026-12-16

## Candidate boundary

- Authoritative application baseline: `8b7791d9c5ff7237423b3c242d7982e25e2e3062`.
- Successor branch: `work/om2b-moab-accounting-8b7791d9-compat-01`.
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
| 2 | Native GL and financial statements | The synthetic authenticated API harness posts a journal under distinct authority and independently ties Trial Balance, Balance Sheet, Profit & Loss, and account-scoped General Ledger with zero variance. Successor `b502494c67c83ad75b92db4244610ecfe739af86` also delivers a finalized Invoice or manual-payment posting receipt back to its source domain, preventing a posted journal from leaving source `accounting_status` pending | PostgreSQL-backed source-status readback, authenticated rendered browser qualification and independent reviewer reproduction | IN PROGRESS — 55 focused posting, receipt-routing and API-boundary tests plus Ruff PASS |
| 2A | Financial-report evidence integrity | Successor `85a6506b463bbefb0ba1fdb64272603da06300d4` binds complete line economics, rendered account identity and name, account and Branch scope, unique journal/line identity and ordinal, explicit immutable line-version proof, approval/correlation, matched PostingSource evidence, descriptions, source and reversal provenance; malformed digests, header drift, source replay and non-inverse reversals fail closed | Repository-backed Company/Branch replay and independent authenticated rendered report reproduction | IN PROGRESS — 14 focused integrity and report service/API regressions PASS |
| 3 | Accounts receivable | Revenue-cycle API acceptance and source archive controls exist; the rendered queue now uses exact decimal aggregation and keeps currencies separate | Rendered native receivable history and aging reconcile to synthetic invoices/payments; source archive remains separately labeled | IN PROGRESS — exact rendered aggregate and currency-separation regressions PASS |
| 4 | Accounts payable | Successor `338c656e4d4cddaa433ce1e59f8fde71b2cf2830` admits independently approved bills, applied vendor credits, and synthetic disbursement applications as immutable source facts; final receipts update the exact AP subledger entry; the acceptance harness independently ties AP, inventory/expense, cash, Trial Balance, Balance Sheet, Profit & Loss, General Ledger, and the disposable bank statement with zero unexplained variance and zero external money movement | PostgreSQL-backed receipt readback, authenticated rendered browser receipt and independent reviewer reproduction (never payment release) | TECHNICALLY QUALIFIED / OPERATIONAL ACCEPTANCE OPEN — 73 focused tests, Ruff, MyPy, compilation, single-head Alembic and diff checks PASS; protected or actual AP acceptance is not inferred |
| 5 | Banking synchronization and reconciliation | OM2-B `9133c583e7db8b5b79b3693cc3ac73dff46e7a87` retains self-contained original scope and stable replay; Enterprise `690c4c91b7a9f097b6f6595db56a2c2642d9aae2` binds complete normalized statement provenance. The convergence handoff requires both controls in one versioned authority and rejects partial file integration | Exact integrated successor and mandatory replay matrix; authenticated rendered browser receipt; independent reproduction; authorized protected statement comparison | INTEGRATION CONTRACT SEALED / PROTECTED ACCEPTANCE OPEN — direct patch check confirms backend semantic conflicts; no provider, posting, money movement or protected action |
| 6 | Inventory valuation | Repeatable authenticated API acceptance proves distinct PO approval, actual-cost receipt, singular receipt replay, on-hand readback, explicit weighted-average policy, independently tied valuation, and zero-variance physical count. The native source-posting service separately derives job material COGS only from a tenant/Branch/job-bound immutable issue, reservation, allocation, stock movement valuation and exact source event; missing valuation fails closed. Successor `66c059ceb6a02eccb01d5dda8f63abd08c3b74b8` returns that exact event identity in the operator-facing material-issue response, including idempotent event replay | One rendered acceptance receipt must join the inventory valuation readback to its governed material-issue accounting receipt and native statement deltas; PostgreSQL and independent reproduction remain required | IN PROGRESS — 50 focused inventory/source-posting tests, Ruff, MyPy and compilation PASS; joined rendered valuation-to-ledger acceptance remains open |
| 7 | Duplicate prevention and corrections | Idempotency, source identity, reversal, and duplicate-hold controls exist | Exact replay produces one authority; contradiction fails closed; correction retains original and reversing lineage | READY |
| 8 | QBO protected reconciliation | Sealed archive controls report source-level zero differences with disclosed AR and bank-feed exceptions | Authorized custody read, digest verification, source-to-ledger crosswalk, and zero unexplained variance after approved dispositions | EXTERNAL EVIDENCE REQUIRED |
| 8A | QBO bounded projection integrity | Successor `16e00072cc5f3f7fca03582d752d919ed00bdf2a` requires verified envelope bodies, exact included counts and identities, snapshot/realm/cutoff/currency parity, authoritative transaction dates and non-truncated A/R controls | Independent exact-SHA replay and protected packet reproduction | IN PROGRESS — 67 focused projection and admission tests plus Ruff PASS |
| 8B | QBO exact-package execution authority | Successors `60b1306bafe1214dea6ebd0932382ca81275ddd1` and `2f4f406ec4802c244548b24e6f49ae8ee0a91b65` preserve unresolved provider-version conflicts; bind the complete ten-artifact command before any application-ledger write; and require fresh operator confirmation after every authority transition, including A→B→A | PostgreSQL-backed replay, authenticated rendered execution on an authorized isolated copy, and independent reviewer reproduction | QUALIFIED LOCALLY — 14 focused backend authority/package controls, 6 focused frontend API/UI controls, Ruff, ESLint, exact-current 180-file/864-test frontend regression and 2,746-module production build PASS |
| 9 | Full regression and exact-candidate seal | Successor through `54bb64d5dfa6a87cce11259021d0c190bc65ad2b` passes the complete serialized frontend regression (180 files / 863 tests), 271 database-independent accounting-domain tests, the production build, and a 235-revision single-head migration graph | Database-backed regression on the designated isolated PostgreSQL runtime, authenticated browser receipt, and independent reviewer reproduction | IN PROGRESS — configured `postgres` hostname unavailable on this host; no database acceptance inferred |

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

Independent synthetic banking review has also placed statement admission on
hold. A parsed CSV amount could be changed from `25.01` to `925.01` while
retaining its prior source digest; a new preview and confirmation staged the
changed amount, while an existing original was classified as replay. OFX/QFX
probes also found that a missing v3 group key could bypass account binding and
that a second statement section without its own account identity could inherit
the first account. Descriptions differing only beyond the stored 500-character
representation produced indistinguishable displayed evidence with different
digests. These are isolated mock/session observations—no database, provider,
posting, or protected source was touched—but they contradict completed banking
integrity. These findings required every represented row to bind to a canonical
statement digest, account and section before disposition and confirmation,
while preserving explicit legacy replay semantics. OM2-B consumed the
coordinated single-owner successor rather than creating an overlapping banking
lineage.

The coordinated provenance successor
`2b7e8aead70b7ac1d56dd5d5a5708289f95d4af6` is now present. Six independent
service/parser probes pass: altered amount is invalid with or without an
existing original, exact original replay remains replay, unbound v3 account
rows fail, mixed-account OFX sections fail, and unrepresentable descriptions
fail. Ruff passes. This closes the row-provenance findings only. A subsequent
synthetic preview demonstrated that selecting `+100` alone from a governed
same-statement set of `+100`, `+25`, and `-25` can still report closeable when
the omitted rows net to zero; omitting only `-25` blocks. Preview and prepare
must reconcile the selected set against complete governed account, period and
statement membership, with explicit dispositions for permitted exclusions,
before banking can advance.

Banking successors `0948b91dc0c1ecf066010b4f419ad23246564269` and
`9133c583e7db8b5b79b3693cc3ac73dff46e7a87` close the remaining source-period gap for
OFX/QFX. It admits only complete single-statement provenance, retains the
declared start/end and ledger balance/as-of independently of transaction dates,
and binds that evidence through preview, confirmation, replay and both
reconciliation paths. A January 1–31 statement containing only a January 7
posting reconciles only under January 1–31; January 7–7 is rejected. Existing
legacy bindings remain idempotent for exact replay but cannot be presented as
reconciliation-ready because they do not prove original statement coverage.
CSV retains its explicit operator period because the format does not natively
provide a statement boundary. Authenticated rendered and protected-statement
comparison remain open and are not inferred from these synthetic controls.
The successor also compares any persisted statement opening balance to the
authoritative prior close or configured account opening and makes identical
re-acquisition replay-stable by excluding custody timestamps from statement
semantics. Custody times remain in the exact confirmation preview digest.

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

## Successor progress

- Source-to-ledger successor `b502494c67c83ad75b92db4244610ecfe739af86`
  wires the production source-finalization endpoint to the existing domain receipt
  sink. Issued Invoice and `invoice_manual_payment` receipts now update their
  owning domain after the posted journal and generic Accounting receipt are
  revalidated. Exact replay remains resumable; a source-domain contradiction is
  translated to a safe Accounting conflict. Inventory, Payroll and Timekeeping
  source types retain only their existing generic source receipt because they do
  not expose a separate domain posting-receipt seam. Fifty-five focused posting,
  routing and API-boundary tests plus Ruff pass. PostgreSQL-backed source-status
  readback remains open.

- The AP-to-GL successor admits `accounts_payable_bill` only from a frozen,
  independently approved bill revision and its exact approval event. Every
  frozen bill line is reconciled to the approved total and bound to its effective
  AP mapping; the credit leg is bound to exactly one effective unqualified
  Accounts Payable control account. An account-bound fact schema includes the
  revision evidence digest and every resolved account in its canonical digest.
  The governed company source rule may contain the superset of approved AP
  mappings, but only fact-referenced legs are selected and any account
  substitution fails closed. Finalization sends the immutable journal receipt
  back to AP and transitions the source bill to posted accounting status without
  releasing payment. Migration `n9v1x3z5b7d9` persists the approval-event link,
  backfills only unambiguous tenant-and-approver-matched history, and preserves
  a single Alembic head. The synthetic acceptance harness independently compares
  Trial Balance, Balance Sheet, Profit & Loss, and account-scoped General Ledger
  before and after the AP posting, requires zero unexplained variance, and ties
  the exact journal/source/event IDs into its protected receipt. Seventy-one focused
  source-fact, rule, receipt, API, AP-contract, and harness tests, Ruff, MyPy,
  compilation, Alembic-head, and diff checks pass. PostgreSQL and authenticated
  rendered-runtime qualification remain open and are not inferred.

- AP settlement accounting now admits applied vendor credits and synthetic
  disbursement applications as separate immutable source facts. Credit facts
  debit the primary AP control and credit the exact source-owned AP mapping;
  disbursement facts debit AP and credit the primary bank-cash control. Both
  require a posted source bill, exact tenant/vendor/currency/Branch identity,
  application-event identity, effective controls, positive bounded amounts,
  and evidence-digest agreement. Migration `p0w2y4a6c8e0` links applications
  to source events and backfills only uniquely matched historical credit events;
  preexisting disbursements without genuine application events remain
  unavailable rather than being fabricated. Source finalization marks the exact
  AP subledger entry posted. Posted bills, credit applications, and disbursement
  applications fail closed on direct reversal/unapplication until a governed
  Accounting reversal is supplied. The synthetic harness traces both settlement
  journals, independently recomputes all statement deltas, and reconciles the
  related $80 outflow plus $50 deposit to a $-30 disposable statement balance.
  No provider call or money movement is introduced. Seventy-three focused tests
  plus Ruff, MyPy, compilation, single-head Alembic, and diff checks pass;
  PostgreSQL and authenticated rendered qualification remain open.

- QBO execution successors `5a5b4433257874f80bfd6d977020719243c425b8`
  through `60b1306bafe1214dea6ebd0932382ca81275ddd1` keep an unresolved
  same-provider-version content conflict quarantined across exact replay, exclude
  superseded source versions from the open review queue, reject stale review
  decisions and preserve numeric zero source evidence. Execution now requires a
  protected, configured package receipt SHA-256 and validates every artifact and
  internal decision/plan digest, archive controls, bounded manifest and bounded
  snapshot against the currently selected package before recording unavailable
  families or native dispositions. The receipt, readiness API, execution command
  and execution receipt now carry the same ten-artifact authority. Resealing a
  receipt after changing any family-plan, accountant-register, reconciliation-
  register or archive-control identity fails closed. A later valid packet cannot
  silently replace the approved package, and a changed authority clears the
  operator confirmation. The exact-current serialized frontend regression passes
  180 files / 864 tests. The exact-current QBO evidence suite excluding the
  PostgreSQL native-application file passes 254 tests with 11 explicit skips;
  that file passes its two non-database cases and stops nine database cases at
  setup because `postgres` is unresolved. No protected execution credit is
  claimed.
- QBO projection successor `16e00072cc5f3f7fca03582d752d919ed00bdf2a`
  projects no raw row until its bounded
  envelope body, digest, native identity, snapshot, realm, currency and
  authoritative transaction date are verified. Duplicate identities, count
  drift, post-cutoff transactions, missing/negative invoice balances and
  truncated families fail closed or make the affected aggregate unavailable.
  The archived A/R controls remain exact fixed evidence rather than caller-
  supplied substitutes. Sixty-seven focused admission, projection and snapshot
  policy tests plus Ruff pass. Protected packet reproduction and record-level
  accountant decisions remain external gates.
- Financial-report integrity successors through
  `85a6506b463bbefb0ba1fdb64272603da06300d4` change both ledger cutoff and
  report checksum when monetary values, account classification, posting rule,
  approval or correlation provenance changes. Every line repeats a consistent
  journal header; source identities and SHA-256 evidence are nonempty and
  replay-safe. A governed split is represented by the multiple immutable line
  IDs and ordinals of one versioned journal. The schema has no independent
  JournalLine version; journal version plus immutable line identity, ordinal
  and bound line content is the complete version representation. A reversal is
  accepted only once, against a non-reversal predecessor, with native reversal
  source identity and the exact economic inverse by Account and Branch.
  Duplicate line identities or ordinals fail closed, descriptions and rendered
  account names are bound. Because JournalLine has no independent version
  column, `ledger-line-evidence/v1` explicitly seals immutable line identity,
  ordinal, journal version and the complete rendered/economic evidence as the
  line-version proof. The repository rejects any mismatch between Journal and PostingSource
  system, type, identity, digest or posting-rule evidence.
- Enterprise successor `cfb1fd6e323eb4de481db8100527b4be6a90d455`
  and this candidate now have AST-identical `_line_evidence`, `_manifest`, and
  `_digest` implementations under the same nested `ledger-line-evidence/v1`
  contract. The prior flat proof shape was an intermediate Enterprise commit
  and is not the current convergence target.
- The combined banking, QBO admission, payroll-accounting dependency and
  financial-reporting focused suite passes 117 tests. The complete frontend
  regression now passes 180 files / 860 tests after the banking provenance and
  labeled-statement successors. After host load returned below the six-core
  capacity gate, the exact-current TypeScript/Vite production build passed with
  2,746 modules transformed. Its sole diagnostic was the pre-existing nonfatal
  ineffective dynamic-import warning for `AccessAgreementRoute`. These results
  are isolated technical qualification, not protected-source or actual All
  County financial acceptance.
- Tenant-scoped historical customer search successor
  `db669ab79aadcbb1782b6400785de9cc5d0ab8ab` includes the active Company in
  every HCP history query key and clears the selected source identity
  synchronously on Company change. The complete frontend regression passes 180
  files / 863 tests and the 2,746-module production build passes. This prevents
  cross-tenant source retrieval in the synthetic rendered contract; it is not
  protected-customer acceptance.
- Broad database-independent accounting qualification at successor
  `54bb64d5dfa6a87cce11259021d0c190bc65ad2b` passes 271 tests across native
  Accounting, Accounts Payable, financial reporting, inventory and invoicing.
  Five stale OFX/QFX fixtures were corrected to carry complete synthetic
  institution, account, period and ledger-balance evidence; multi-currency
  statement packets now explicitly assert rejection rather than cross-account
  aggregation. The full collection separately reached 64 database-backed
  setup errors because this isolated host cannot resolve its configured
  `postgres` hostname; those are missing-environment evidence, not passing or
  failing application assertions. Alembic contains 235 revisions with the
  single head `n7r9t1v3x5z7`.
- The QBO source-admission and accounting-migration collection adds 279 passing
  tests and 11 explicit skips. Its remaining nine cases are all
  `test_native_application.py` database workflows and fail during setup at the
  same unresolved `postgres` hostname before an application assertion runs.
  This strengthens offline projection, archive, authority and migration
  evidence; it does not replace PostgreSQL-backed native-application or
  protected-source acceptance.
- Authoritative-baseline compatibility implementation through
  `44d61360379250924ee6a9168889a282bb1daa61` passes the complete frontend
  regression (179 files / 847 tests), the production frontend build, Ruff,
  eight fail-closed acceptance-harness tests, and 48 focused accounting,
  banking, A/P, inventory, invoicing, and release tests. One additional
  inventory test did not enter its assertion because this managed host cannot
  resolve the configured `postgres` service; it is an environment setup error,
  not an application failure. Alembic reports the single head
  `n7r9t1v3x5z7`. Database-backed, authenticated rendered-browser, protected
  QBO, and independent-review gates remain open.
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
- Banking provenance successors through `9133c583e7db8b5b79b3693cc3ac73dff46e7a87` reject absent or contradictory
  OFX/QFX currency, institution, account, period, ledger balance and as-of
  evidence; rejects transactions outside the declared period; and persists a
  compact versioned statement binding containing the preview digest, original
  dates and exact balances. Preview and preparation consume that persisted
  scope rather than deriving authority from minimum/maximum transaction dates.
  Seventy-two backend controls, 17 frontend controls, Ruff, diff checks and the
  2,746-module production build pass. This is isolated technical qualification,
  not bank activation or actual All County statement acceptance.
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
- Journal approval requires Finance approval authority; journal posting remains
  a separately permissioned action.
- `scripts/accounting-operational-acceptance.py` exercises an isolated synthetic
  journal from creation through independent approval and posting, proves exact
  replay does not duplicate, rejects contradictory provenance, and independently
  recomputes four native reports to zero unexplained variance. Its receipt marks
  the fixture synthetic and never claims All County operational acceptance.
- Published harness successor
  `82ae17d2c88378bbeba6d0b9b9f923fab42de822` supersedes
  `7311036b14318cf8cd13788d57551b1c4c5dd2df`,
  `66bd5aeb7d2a62c89f4ad3615b49525b8185e644`,
  `5789d040ef113a8877abcb7645d0e8f65d9f0722` and
  `40753914fbf2ee0d7a3e8ca8e579922ac15fc3cd` and extends
  `ACCOUNTING_ACCEPTANCE=true` in
  `frontend/tests/real-browser-workflow.mjs`. The mode checks rendered operator
  text and captures hashed screenshots for Accounting, account-scoped General
  Ledger, Trial Balance, Balance Sheet, Profit & Loss, Accounts Payable,
  disconnected Banking, and Inventory. Trial Balance must expose integrity,
  reconciliation, debit, and credit evidence; Balance Sheet must expose asset,
  liability, and total evidence; Profit & Loss must expose revenue, expense,
  net-income, and integrity evidence. Before Chromium starts, the harness
  requires a canonical healthy non-production `/backend-health` response whose
  exact 40-character Git SHA matches `OM2B_SERVING_SHA`, the API fixture
  receipt, and the isolated accounting authorization. The Company and Branch
  must agree across authorization and receipt, the browser selects and verifies
  that Company, each financial report explicitly carries the receipt Branch,
  and every final rendered pathname and query scope must match the requested
  route. The API fixture generator now seals the same runtime identity and
  verifies it again during fresh-session readback. Seventeen focused browser
  contract and Financial Reports tests pass, along with Python identity checks,
  shell and Node syntax, lint, and diff checks. Execute it in Laptop Master's
  qualified Chromium runtime with the mode-0600 synthetic credential and
  accounting receipt files. Trial Balance now visibly totals debits and credits,
  Profit & Loss visibly totals revenue and expenses, and the harness requires
  those exact independently reconciled receipt amounts under their correct
  visible labels. General Ledger evidence is tied to the exact account and
  source identity on one visible row; swapped, duplicated, hidden, zero-size,
  or misplaced values fail closed, while unrelated legitimate ledger rows do
  not collide. Twenty-two focused browser-contract and Financial Reports tests
  pass. This
  managed host did not expose a Chrome debugging
  endpoint, so authenticated rendered acceptance remains pending and is not
  inferred from the harness checks.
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
  variance.
- Native journal reversals now persist the separately supplied correction
  evidence digest on the journal itself and require it to match on exact
  idempotent replay. A changed correction-evidence digest under the same
  command key is rejected instead of silently replaying the earlier reversal.
  Migration `n8t0v2x4z6b8` is nullable for preexisting historical journals and
  preserves a single Alembic head; new reversals always populate a canonical
  lowercase SHA-256 digest. Static compilation, Ruff, Alembic head, and diff
  checks pass. The PostgreSQL-backed concurrency/reversal test collected but
  could not execute because this isolated host cannot resolve the configured
  `postgres` service, so database-runtime and authenticated acceptance remain
  explicitly open.
- The isolated operational-acceptance harness now creates and posts a synthetic
  correction, prepares its reversal under separately granted reversal
  authority, requires independent approval, posts the exact inverse, proves
  replay is singular, and requires changed correction evidence to return a
  conflict. Independent report arithmetic distinguishes the additional gross
  Trial Balance activity from the zero-net Balance Sheet and Profit & Loss
  effect. The protected receipt records both journal identities and the inverse,
  replay, contradiction, and actor controls. Nine harness contract tests,
  Python compilation, Ruff, and diff checks pass; this remains synthetic
  qualification pending Laptop Master's authenticated isolated runtime.
## Coordination seams

- OM2-A: protected QBO/HCP evidence custody, manifests, source definitions, and
  historical relationship crosswalks.
- OM1/payroll lane: only accepted payroll posting previews and liabilities;
  this branch does not change payroll calculation or execution.
- OM2 Enterprise and Laptop Master: integration baseline, Golden Workflow
  non-overlap, independent browser review, and all deployment decisions.
- An unpublished OM2 Enterprise draft also touches Financial Reports and the
  browser evidence collector using raw-value projections. Integration must
  choose one receipt contract and preserve OM2-B's visible-value, exact-label,
  source-row, reload, date, Company, and Branch controls; raw attributes alone
  cannot establish rendered acceptance, and duplicate-key projection collapse
  must remain fail-closed.
