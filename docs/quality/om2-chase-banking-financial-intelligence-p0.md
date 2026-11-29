# OM2 Chase banking and financial intelligence P0

Status: **INTERNAL 100% PASS / PROTECTED AUTHORIZATION REQUIRED**

Branch: `work/om2-chase-banking-financial-intelligence-p0`

Acceptance used synthetic data only. It did not connect to Chase or Plaid and did
not access actual All County financial information.

## Delivered

- Provider-neutral, Chase-restricted read-only connection contract.
- Opaque protected secret references; inline access tokens and banking passwords
  fail closed.
- Two-checking-account current and available balances plus consolidated company
  cash position.
- Bounded, paginated cursor synchronization with atomic-cursor handoff evidence.
- Posted/pending transaction preservation and pending-to-posted lineage.
- Source digest, account identity, timestamps, acquisition time, and provider
  request evidence preservation.
- Inter-account transfer pairing with zero income/expense effect.
- Historical coverage assessment and explicit CSV/OFX/QFX/statement gap lane.
- QuickBooks/native accounting cross-source dispositions: exact, review-required,
  ambiguous, conflict, unmatched, and internal transfer.
- Existing invoice/payment matching and reconciliation authority retained; matched
  deposits create no additional revenue.
- Recurring capital-loan candidate detection based on three monthly observations.
- Auditable Luminary/LIA/Beacon financial input contract separating actual cash
  from projections and withholding calculations when inputs are absent.
- Hosted, permission-gated Plaid Link and Chase OAuth-resume flow; server-side
  public-token exchange and authoritative Chase institution verification.
- AES-256-GCM Item-token and cursor persistence, tenant-bound account crosswalk,
  provider migration, signed-webhook replay control, bounded historical and
  incremental worker, recovery, and confirmed provider revocation.
- Chase CSV/OFX/QFX gap parser feeding the existing preview/confirm boundary.
- Dedicated provider administration and synchronization permissions; ordinary
  Accounting read access cannot connect, recover, synchronize, or revoke Items.

## Qualification

- Runtime/provider and surrounding financial-intelligence qualification: `137 passed`.
- Existing Banking regressions and rendered provider browser tests: `12 passed`.
- Production frontend build, ESLint, Ruff, and single Alembic head: passed.
- Full pinned environment installation: blocked because the configured package
  index does not provide `fastapi==0.141.1`. The pin was not changed. Qualification
  used an isolated Python 3.12 qualification environment. The already built
  application image reports Python 3.12.13. The mirror must be synchronized; the
  valid pin was not modified.

## External gates

- Confirm/create Plaid production application and complete compliance/institution
  registration.
- Confirm current Chase product coverage in the Plaid Dashboard.
- Owner approves any provider pricing before activation.
- Configure protected secret references and exact approved OAuth redirect.
- Owner completes Chase-hosted authorization for both checking accounts.
- Protected QuickBooks evidence is made available inside approved custody for
  actual cross-source reconciliation.
- Owner supplies Chase exports/statements for verified history gaps.

No deployment, provider write, payment, transfer, withdrawal, accounting posting,
or hosted All County mutation occurred.
