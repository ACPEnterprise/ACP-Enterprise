# OM2-B banking provenance convergence handoff

Date: 2026-12-16

## Candidate identities

- OM2-B branch: `work/om2b-moab-accounting-8b7791d9-compat-01`
- OM2-B published head at review: `ddd2d55c8b87f76216910e79dfd986ee7d3bf299`
- OM2-B compact statement authority: `9133c583e7db8b5b79b3693cc3ac73dff46e7a87`
- Enterprise complete-provenance authority: `690c4c91b7a9f097b6f6595db56a2c2642d9aae2`
- Enterprise reviewed head: `cfb1fd6e323eb4de481db8100527b4be6a90d455`

Laptop Master owns final composition and protected execution. Neither candidate
authorizes bank activation, provider mutation, posting, money movement or
deployment.

## Why a single contract is required

Both candidates correctly reject incomplete statement membership and non-zero
variance, but persist different statement authorities:

- OM2-B stores a compact `v2` binding containing a stable semantic digest,
  original period, opening and ending balances, and ledger-balance date. It can
  revalidate reconciliation without caller-resupplied metadata and keeps exact
  re-acquisition stable when custody timestamps change.
- Enterprise binds the import preview to a digest of the complete statement
  provenance document and requires that exact provenance again at
  reconciliation. This retains institution, account, format, raw-content,
  currency, declared-period and balance evidence instead of reducing custody to
  the fields needed for arithmetic.

Selecting either implementation wholesale loses an accepted control. The
integrated contract must preserve both complete provenance and deterministic
legacy disposition.

## Required integrated behavior

1. New imports use one versioned binding that seals:
   - statement identity;
   - account and Company identity;
   - stable import-preview digest;
   - complete normalized provenance digest;
   - declared period;
   - opening and ending balances;
   - ledger-balance as-of date; and
   - currency.
2. Acquisition timestamps remain custody evidence but are excluded from the
   semantic binding, so byte-identical reacquisition is replay, not conflict.
3. Reconciliation obtains the complete provenance from a persisted authority
   record or an exact resupplied document whose digest matches the binding. It
   must never trust unbound request metadata.
4. Existing OM2-B `v2` bindings remain exact-replay compatible. They may
   reconcile only when their embedded original scope and balances validate; an
   older digest-only binding remains replayable but not reconciliation-ready.
5. Existing Enterprise preview/provenance bindings remain exact-replay
   compatible only when the complete provenance document is available and
   validates.
6. A changed institution, account, raw-content digest, currency, declared
   period, ledger balance, balance date, row identity, row digest or represented
   amount is conflict—not replay.
7. Selected transaction IDs must equal the complete governed statement set.
   Net-zero omitted rows are not a permitted shortcut.
8. Preview and prepare recompute the same beginning, book, cleared, outstanding
   and difference values from exact Decimal evidence.

## Conflict surface

An offline patch check of the Enterprise banking sequence through
`690c4c91b7a9f097b6f6595db56a2c2642d9aae2` against the OM2-B candidate found
semantic conflicts in:

- `backend/app/accounting/banking.py`
- `backend/app/accounting/banking_operator.py`
- `backend/app/accounting/banking_schemas.py`
- `frontend/src/routes/BankingRoute.test.tsx`

The API type and portions of the rendered route apply mechanically, but they
must not be integrated separately from the backend authority. Also review:

- `backend/app/accounting/banking_router.py`
- `backend/app/accounting/bank_statement_import.py`
- `frontend/src/api/banking.ts`
- `frontend/src/routes/BankingRoute.tsx`

## Mandatory convergence matrix

The exact integrated SHA must prove all of these before protected comparison:

- identical CSV, OFX and QFX reacquisition at a later custody time is replay;
- changed row amount with retained digest is rejected;
- changed BANKID, ACCTID, CURDEF, DTSTART, DTEND, BALAMT or DTASOF is rejected;
- missing required OFX/QFX provenance is rejected;
- widened, narrowed, reversed and transaction-derived statement periods are
  rejected when they differ from the declared period;
- persisted account opening and prior closed ending balance are checked against
  statement opening authority;
- duplicate selected IDs and incomplete governed membership are rejected;
- net-zero omitted transactions are rejected;
- mixed account, Company, Branch or currency evidence is rejected;
- legacy digest-only rows cannot become reconciliation-ready;
- exact preview/prepare replay remains one authority through ready, submitted
  and closed states; and
- displayed amounts retain exact decimal strings and account currency.

Qualification remains synthetic until the integrated candidate is exercised
through authenticated rendered UI against an authorized isolated database and
then compared with protected statement evidence. HTTP success or component
tests alone are not operational acceptance.
