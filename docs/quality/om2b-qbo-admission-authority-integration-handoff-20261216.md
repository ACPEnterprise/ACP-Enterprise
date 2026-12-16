# OM2-B QBO admission-authority integration handoff

Date: 2026-12-16

## Exact candidate

- Branch: `work/om2b-moab-accounting-8b7791d9-compat-01`
- Complete-authority implementation: `60b1306bafe1214dea6ebd0932382ca81275ddd1`
- Fresh-transition approval successor: `2f4f406ec4802c244548b24e6f49ae8ee0a91b65`
- External mutation authority: none

Laptop Master and Enterprise own composition, protected execution and deployment.
OM2-B has not called QuickBooks, posted Accounting, moved money or changed a
protected database.

## Integration requirement

The producer, package loader, readiness response, operator request, application
route and execution receipt must carry the same immutable ten-field authority:

1. `source_manifest_sha256`
2. `bounded_snapshot_sha256`
3. `admission_plan_sha256`
4. `admission_plan_digest`
5. `family_plan_digest`
6. `accountant_register_sha256`
7. `accountant_register_digest`
8. `reconciliation_register_sha256`
9. `archive_controls_sha256`
10. `package_receipt_sha256`

The current locally visible Enterprise worktree at
`cfb1fd6e323eb4de481db8100527b4be6a90d455` still declares a six-field
`QboNativeApplicationRequest`. It omits the bounded snapshot, family-plan,
reconciliation-register and archive-control identities even though its package
loader already understands the larger authority. Integrating only the loader or
producer is therefore insufficient.

## Conflict surface

Reconcile these paths as one contract; do not select one side file-by-file:

- `backend/app/qbo_source/admission_authority.py`
- `backend/app/qbo_source/router.py`
- `backend/scripts/prepare_all_county_accounting_admission.py`
- `backend/tests/qbo_source/test_admission_authority.py`
- `backend/tests/qbo_source/test_prepare_accounting_admission.py`
- `frontend/src/api/qboNativeApplication.ts`
- `frontend/src/api/qboNativeApplication.test.ts`
- `frontend/src/routes/QboMigrationRoute.tsx`
- `frontend/src/routes/QboMigrationRoute.test.tsx`

The integrated operator confirmation must be transition-specific. Changing any
of the thirteen values (including population-authority version, digest, and
artifact SHA-256), including an A→B→A return to a previously viewed package,
requires a new explicit confirmation. A changed or resealed receipt must fail
before any native disposition or unavailable-family record is written.

## Qualification evidence

- Authority/package focused backend: 14 passed.
- QBO evidence suite excluding the PostgreSQL native-application file: 254
  passed, 11 explicit skips.
- Native-application file: 2 non-database tests passed; 9 database cases stopped
  during setup because the configured `postgres` hostname is unavailable. No
  application assertion failed or passed in those nine cases.
- Focused frontend API/operator route: 6 passed.
- Complete frontend regression at exact successor
  `2f4f406ec4802c244548b24e6f49ae8ee0a91b65`: 180 files, 864 tests passed.
- Ruff and ESLint: passed.
- TypeScript/Vite production build: 2,746 modules passed.

## Required integration acceptance

1. Generate a package from the integrated producer and load it through the
   integrated authority loader.
2. Change each authority artifact independently, reseal the outer receipt, and
   prove the loader and execution route reject it before service invocation.
3. Run all eleven native-application cases against the designated isolated
   PostgreSQL runtime.
4. Authenticate two distinct authorized actors and verify the rendered operator
   confirmation is cleared by every authority change.
5. Confirm the execution receipt repeats the exact ten values supplied by the
   readiness response and command.
6. Preserve `qbo_write_authority=none`, `posting_authority=none` and
   `external_mutation=false` throughout qualification.

Protected QBO reconciliation and actual All County financial acceptance remain
open until those steps and source-to-ledger zero-variance review are completed.
