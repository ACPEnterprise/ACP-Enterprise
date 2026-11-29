# Chase banking shared-runtime integration support

Status: **integration-rehearsed; provider activation remains disabled**

Banking candidate: `0cb8235a321e602f91cd8c8ee9412764ef795b12`

Laptop Master baseline observed on 2026-11-29:
`3e7b227c6fa05792cb8ed4c535d5155a45536018` from
`handoff/p0-final-correction-recovery-6783a78`.

## Final migration consolidation receipt

The identifier `y4z6b8d0f2h5` is duplicated across two published candidates:

- banking: `y4z6b8d0f2h5_create_bank_provider_connections.py`, introduced by
  `0cb8235a321e602f91cd8c8ee9412764ef795b12`;
- OM1-A revenue cycle: `y4z6b8d0f2h5_expand_manual_payment_methods.py`, with
  successor `z5b7d9f1h3j6_complete_revenue_cycle_authority.py`.

Both currently declare `x3y5z7a9c1e4` as their parent. Repository history shows
that the OM1-A identifier was published first and already has a published
successor. The least-disruptive source correction is therefore to retain
OM1-A's identifier and lineage, and assign the banking migration a new unique
revision identifier and Laptop-Master-selected consolidated parent. **No rename
or reparent has been made on this branch:** Laptop Master owns the final graph.

The latest Laptop Master handoff contains no protected-runtime receipt proving
the value of `alembic_version` for this candidate. Repository state and isolated
zero-to-head tests are not evidence of protected-database state. Consequently,
the required assertion that a renamed revision has never been applied to a
protected database is **not yet verified**. Before changing either published
revision, Laptop Master must capture this read-only evidence from every protected
database in scope:

```sql
SELECT version_num FROM alembic_version ORDER BY version_num;
```

The receipt must identify the database/environment without exposing secrets,
record the query timestamp and deployed application SHA, and show whether
`y4z6b8d0f2h5` or the proposed replacement identifier is present. If
`y4z6b8d0f2h5` is present anywhere, it must not be silently repurposed or renamed;
Laptop Master must use a forward-only merge/repair plan based on the migration
actually applied. If it is absent everywhere, the banking source revision may be
renamed before admission, followed by a fresh zero-to-head, `alembic heads`,
`alembic current`, downgrade/re-upgrade, and drift qualification.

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

Laptop Reviewer can reproduce the supported environment without changing the
shared workstation environment:

```bash
docker run --rm -v "$PWD:/workspace:ro" -w /workspace/backend \
  python:3.12-slim sh -eu -c '
    python -m venv /tmp/twelvehats-review
    /tmp/twelvehats-review/bin/python -m pip install --upgrade pip
    /tmp/twelvehats-review/bin/pip install -r requirements.txt
    /tmp/twelvehats-review/bin/python -c \
      "import fastapi, cryptography, xlrd, xlsxwriter; print(fastapi.__version__, cryptography.__version__, xlrd.__version__, xlsxwriter.__version__)"
  '
```

Expected key versions are Python `3.12.x`, FastAPI `0.141.1`, cryptography
`50.0.1`, xlrd `2.0.2`, and XlsxWriter `3.2.9`. Use the approved internal index
in governed qualification after it contains these exact artifacts; the public
index was used only to establish that the unchanged pins are resolvable.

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
