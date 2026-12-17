# QBO native migration verification

`DISPOSITION_PACKAGE_READY` means only that the sealed package can be processed
through its independently committing, resumable admission phases. It does not
mean those phases ran and does not establish native accounting parity.

The stronger `NATIVE_MIGRATION_VERIFIED` state is produced only by
`backend/scripts/verify_qbo_native_migration.py` from an owner-only,
authenticated protected-runtime readback. The readback is bound to the exact
Company, Branch, candidate SHA, package receipt, admission completion receipt,
source run, population authority, currency, and cutoff.

The verifier requires checksum-bound native readback for General Ledger, Trial
Balance, Profit and Loss, Balance Sheet, Cash Flow, Accounts Receivable,
Accounts Payable, and opening balances. Each control must state its exact
authoritative source total, native total, computed variance, and unexplained
variance. Every required transaction family must also account for every source
record as admitted or held, with no unexplained hold. Legitimate held records
remain disclosed as explained or approved exceptions.

An authenticated independent reviewer, distinct from the preparer, must attest
the exact canonical readback digest. Missing controls, incomplete family
coverage, stale or cross-scope evidence, nonzero variance, unexplained holds,
or a failed/mismatched review produces `REVIEW_REQUIRED`; it can never be
converted into a verified result by materiality or rounding.

This verifier is evidence-only. It performs no database mutation, journal
posting, QBO write, external provider operation, or deployment. The checked-in
All County acceptance record intentionally remains unverified until the
protected runtime and independent review supply this receipt.

The required family list includes credit_card_payment and tax_payment. A family
with no records still needs a zero-count disposition. The entire source
population cannot be empty. The reviewer must use a distinct session and
attest at or after capture with a timezone-aware timestamp. Any unresolved
verification issue prevents a zero-unexplained-variance assertion.

Disposition coverage also includes the master, dimension and commitment
families listed in dimension_master_admission_models.FAMILIES. Their
dispositions document source coverage without authorizing any journal.
Use regular owner-only input and receipt files. Duplicate JSON fields,
symlinked input files or output directories, and public receipt replays
are rejected.
