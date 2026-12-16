# OM2 Financial Report Evidence Integrity Contract — 2026-12-16

This contract records a synthetic integrity defect against accounting reporting
code observed at `0efa551cec0fc60c9efceafc0c8879f449ded716`. It authorizes no
application change before the required baseline
`8b7791d9c5ff7237423b3c242d7982e25e2e3062` is transferred and verified.

## Observed fail-open behavior

- Balanced ledger values scaled from `$1.60` through `$19,752.00` produced the
  same report manifest checksum when journal/line IDs, versions and source
  digests were unchanged.
- Empty source digests were accepted.
- A contradictory journal header total on a non-first line was accepted.
- Identical automated source evidence replayed under new Journal and Line IDs
  increased Trial Balance totals without rejection.
- Approval identity, correlation identity, Journal type and account
  classification changes left the checksum unchanged.
- Reuse of the same source under a different Posting Rule version was accepted.
- A same-direction entry labeled as a Reversal with a predecessor link was
  accepted even though it was not the economic inverse by Account.

These are synthetic projection findings, not protected database reproduction.
They invalidate use of the current manifest checksum as proof of financial
content identity and keep zero-variance/report acceptance open.

## Required successor behavior

The ledger cutoff and report checksum must bind, for every contributing line:

- Company, Branch and report scope;
- Journal ID/version/type, Line ID/ordinal and Posting Rule version;
- Account ID/code/classification and functional currency;
- effective date, debit, credit and all per-line journal header totals;
- source system/type/identity and nonempty evidence digest;
- correlation, approval and reversal provenance.

Changing approval/correlation identity, Journal type, account classification or
Posting Rule version must change the checksum. The same source identity/digest
under a different Posting Rule version is a replay unless an explicit governed
allocation or supersession proves otherwise. A Reversal must be the economic
inverse of its predecessor by Account and currency, not merely carry a
`reversal_of_id`.

Every line in a Journal must repeat header totals consistent with the computed
Journal debits/credits. A repeated automated source identity/digest under new
Journal or Line identities must fail closed unless an explicit governed split,
supersession or reversal contract proves why the repetition is legitimate. A
reversal must bind its predecessor; a split must preserve a deterministic source
allocation identity and total.

## Acceptance

After the exact required baseline is available, one owner may implement the
correction in the designated OM2B branch. Qualification must include the four
negative probes above, positive split/reversal cases, repository-backed
Company/Branch isolation, authenticated rendered Trial Balance, Balance Sheet,
Profit and Loss and General Ledger navigation, and unchanged source-to-report
totals with exactly `$0.00` unexplained variance. Laptop Reviewer must reproduce
the exact successor SHA before Laptop Master integration.

The sanitized reviewer chain covering these probes is sealed at
`fa784eea2c730d41fea078dcf7a56869554d9c1cf2656de97524c14e263be7a7`.
Several legacy unit fixtures generate inconsistent per-line approval/posting
headers; successor tests must separate fixture repair from the production
integrity change and retain positive governed split/reversal coverage.
