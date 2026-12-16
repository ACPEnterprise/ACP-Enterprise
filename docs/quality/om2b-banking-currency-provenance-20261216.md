# OM2-B banking currency successor provenance

Date: 2026-12-16  
Branch: `work/moab-om2-enterprise-browser-20261216`  
Required baseline: `8b7791d9c5ff7237423b3c242d7982e25e2e3062`  
Successor: `466e1069bd4abbebc0e81f59e98c6cb61b28c94c`  
Parent: `a143973693a98c28e4166d879ec49875db09ef2b`

## Scope and provenance

The successor contains twelve banking/accounting files. Four are recovered,
blob-identical components of the previously preserved fail-closed reconciliation
correction at `f57bc162cf7f20f1940d59a8c65961a9e1ad8e3e`:

- `backend/app/accounting/bank_statement_import.py`
- `backend/app/qbo_source/accounting_admission_package.py`
- `backend/tests/accounting/test_bank_provider_runtime.py`
- `backend/tests/qbo_source/test_accounting_admission_package.py`

The remaining eight files are OM2-B banking currency-integrity corrections. They
bind account and statement transaction currencies, reject cross-currency cash
aggregation without an FX basis, require exact account/period canonical-cash
coverage, and render account currency in the Banking interface.

The binary patch from `a1439736` to `466e1069` has SHA-256
`ea7e416ef72e4168224ec5aa9e831d9e8b28758d79504e0de0679f62905b0573`.

## Acceptance status

This receipt records provenance only. It does not claim regression, database,
browser, protected-source, or operational acceptance. Qualification remains held
until the single-heavyweight capacity gate reopens and the successor is tested in
the supported disposable PostgreSQL/Redis topology. Banking-provider activation,
financial posting, money movement, protected mutation, and production deployment
remain disabled and unauthorized.

