# Chase banking shared-runtime integration support

Status: **integration-rehearsed; provider activation remains disabled**

Banking candidate: `0cb8235a321e602f91cd8c8ee9412764ef795b12`

Laptop Master baseline observed on 2026-11-29:
`6c54088da490dd665b33b447f81ff8a4d66acc6d` from
`handoff/p0-final-correction-recovery-6783a78`.

## Integration result

The baseline Alembic head is `x3y5z7a9c1e4`. Banking migration
`y4z6b8d0f2h5` is its direct successor. A disposable integration rehearsal
applied the preserved banking lineage in this order:

1. `f1bd6b9396d47393aa52a2180b671407ee986ceb`
2. `82f8b4452fbbe8ff433e7dc6c054c0121e7e6057`
3. `0cb8235a321e602f91cd8c8ee9412764ef795b12`

All three applied without conflict when kept in order and produced the single
Alembic head `y4z6b8d0f2h5`. Applying only the final commit is invalid because it
depends on the first two and conflicts with files absent from the selected
baseline. Integrated targeted qualification passed: `25 passed`.

Keep `BANKING_PROVIDER_ENABLED=false`. Rendering Production Compose still
requires the documented Plaid-compatible CSP, but no provider secret or Item is
loaded while the feature is disabled. The Chase CSV, OFX and QFX parser and the
existing preview/confirm admission boundary remain available independently of a
live provider connection.

## Supported Python environment

`backend/requirements.txt` continues to pin `fastapi==0.141.1`; do not modify it.
Public PyPI resolved that exact release. The recurring FastAPI failure is caused
by an internal package index that does not mirror the pinned release.

A clean, production-aligned `python:3.12-slim` environment resolved the complete
integrated requirements unchanged, including:

- FastAPI `0.141.1`
- cryptography `50.0.1`
- SQLAlchemy `2.0.54`
- Alembic `1.20.0`
- xlrd `2.0.2`
- XlsxWriter `3.2.9`

The local x86 macOS Python 3.12 interpreter is not the supported build reference:
it has no compatible wheel for `cryptography==50.0.1` and attempts a Rust source
build. Laptop Reviewer should use the governed Linux Python 3.12 builder/image,
or an approved native environment for which every pinned artifact is mirrored.

Required package-index correction:

1. Mirror the exact pinned artifacts for the governed Linux/Python platform from
   the approved upstream.
2. Record filenames and SHA-256 hashes in the build provenance.
3. Install with dependency pins unchanged and without an extra fallback index in
   Production.
4. Run the complete backend suite and immutable image build from that mirror.
5. Reject any unexpected source build unless its compiler toolchain and source
   artifact are separately approved and reproducible.

## Concise owner checklist

1. Confirm whether LHernandez Holdings already owns a TwelveHats Plaid team and
   application; do not create a duplicate.
2. Review the Plaid Dashboard quote for Transactions and Balance, including Item
   subscription, per-request charges, minimums and cancellation terms. Approve
   costs before enabling Production or creating an Item.
3. Approve the TwelveHats legal identity, privacy notice, terms, support/security
   contact, retention/deletion policy and strictly read-only use statement.
4. Complete Plaid Production, Compliance Center, Security Questionnaire and Chase
   OAuth institution approval.
5. Approve the exact hosted OAuth callback and webhook URLs documented in the
   production handoff.
6. Authorize the security operator to install the Plaid client files and AES
   keyring through protected custody; never send bank passwords or secrets in
   chat, source control or tickets.
7. After Laptop Master integrates, migrates and deploys with the provider still
   disabled, separately authorize activation.
8. In an owner-attended hosted session, authenticate only through Chase/Plaid,
   select both All County checking accounts, verify both masks and approve their
   canonical mappings.
9. Review actual provider coverage dates and authorize Chase CSV/OFX/QFX or
   statement supplementation only for verified gaps.

No Chase connection, external bank access, money movement, accounting posting or
Production mutation was performed during this integration support work.
