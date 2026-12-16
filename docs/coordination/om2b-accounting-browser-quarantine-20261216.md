# OM2B Accounting Browser Quarantine — 2026-12-16

## Preserved local successor

- path:
  `/Users/michaelfouse/Development/ACP-Enterprise-OM2B-Application-20261125/.om2b-moab-accounting-01`
- branch: `work/om2b-moab-accounting-operational-acceptance-01`
- local HEAD: `e4790f8c68c5b6a27c55c99c71938acf642fcff8`
- parent: `42a6e157b9333ad7e6aa5becf85a1df00b637f6e`
- independently observed remote head at 2026-12-16 15:06 UTC:
  `42a6e157b9333ad7e6aa5becf85a1df00b637f6e` (contains `27b97292`)
- reviewed base: `41543ce4131cd018fe720be230bfac38e78eeb98`
- final frontend delta SHA-256:
  `573311c74ec6655a30fb012dc2f50a1668148e83efd68e5a7935d3a6b9b01e52`
- disposition: published successor observed independently, still quarantined

The exact required baseline
`8b7791d9c5ff7237423b3c242d7982e25e2e3062` is absent, so ancestry,
migration, permission, schema, AuthProvider and reporting compatibility cannot be
established. Publication does not make `27b97292` or `42a6e157` an authorized
application candidate. Do not compose or integrate either until Laptop Reviewer
transfers the baseline and Laptop Master assigns the designated branch.

## Technical evidence only

- exact final frontend delta: 26 focused tests passed;
- expanded offline backend evidence: 148 passed, 1 explicit sealed-custody skip;
- AP/backend focused subset: 14 tests passed;
- earlier subsets: 6 AuthProvider + 5 owner-route tests and 10 financial-report +
  2 financial API tests passed.

No full frontend regression, lint/build, authenticated browser, tenant-negative,
authenticated-browser, hosted or protected acceptance receipt exists. The 148/1
backend and 26 frontend results were independently confirmed, but remain
technical qualification only.

## Remaining browser/security gates

1. Prove explicit `signIn` → post-login protected-cache seed → `signOut` → cache,
   token, Company and authorization denial, then fresh-login readback showing no
   prior-tenant data. Independent jsdom probing now passes this mocked lifecycle,
   including fresh Company-2 login, but rendered authenticated-browser and
   persistence evidence remain required.
2. Prove authenticated browser General Ledger account selection, neutral empty/
   unavailable state, Back/Forward, clear-filter and persistence of account,
   period and Branch URL state.
3. Add a structured server reason for account-scoped 404 or keep neutral UI while
   proving nonexistent, inaccessible, cross-Branch and cross-Company negatives.
4. Bind the scoped result/error to a source receipt; never represent a 404 as zero
   activity or missing native admission.
5. Run full regression/build and independent exact-SHA reproduction after
   required-baseline composition.

Independent URL-remount probing found a concrete navigation defect at
`27b97292`: a Branch-1, February 10–March 20, Account-1 General Ledger URL is
generated correctly, but remounting that URL retains only Account-1; Branch
resets to Company-wide and dates reset to year-to-date. Period and Branch state
must round-trip through the URL before browser navigation acceptance can pass.

The correction is now committed at exact SHA
`e4790f8c68c5b6a27c55c99c71938acf642fcff8`. Independent remount,
clear-filter, Back/Forward and explicit sign-out/relogin probes pass within 30
focused jsdom tests. The migration subtree is unchanged at 228 revisions with one
head. This closes the synthetic navigation defect only; the commit remains
quarantined from integration until required-baseline compatibility and
authenticated rendered-browser acceptance pass.

## Banking currency-integrity hold

An independent Banking Route preview selected a EUR account but rendered the
Statement balance as `$1,125.00`. `ReconciliationResult` currently formats the
ending balance with the default USD currency. The required successor must render
statement, ledger, difference, opening and ending amounts using the selected
Account's currency, reject inconsistent statement/account currency, and prevent
cross-currency consolidation in cash position or cash-flow forecasting unless an
explicit governed FX source and conversion timestamp exist.

Backend synthetic readback at `e4790f8c` also produced false `TIED` and
`COMPLETE` states in two cases: 100 EUR plus 100 USD was summed as 200 with zero
difference; and two closed statements for Account A masked the complete absence
of statement coverage for Account B because only aggregate lengths were
compared. Currency coherence or explicit governed conversion is mandatory, and
coverage must map each account to the exact statement period one-to-one.
Duplicate statements for one account cannot satisfy another account's coverage.

## Financial report integrity hold

The reporting service lineage through remote successor `42a6e157` also has open
synthetic evidence-integrity
findings documented in
`docs/coordination/om2-financial-report-evidence-integrity-contract-20261216.md`.
Those gates must close before Trial Balance, Balance Sheet, Profit and Loss or
General Ledger output can establish zero unexplained variance.
