# All County QBO Intelligence Reconciliation Workspace

Status: `ENGINEERING_IMPLEMENTED_RUNTIME_EVIDENCE_REQUIRED`

Branch: `work/qbo-intelligence-reconciliation-workspace-20261216`

This successor is read-only. It does not apply payments, change A/R, post
Accounting, write QuickBooks, move money, or create native identity bindings.

## Authorized evidence currently established

Company: All County Plumbing and Leak  
Realm: `9130357972400696`  
Cutoff: `2026-11-19`  
Run: `qbo-production-allcounty-20261216T200709Z`  
Fresh manifest: `0f3c62dab4c70e0439ac263aab66000e4b6ceb1781c32cb98cc2707ab10ae18c`  
Fresh population: `20,864` records  
Historical bounded population: `20,748` records  
Historical archive population: `20,702` records

Population delta:

- Customers: `+5`
- Deposits: `+14`
- Invoices: `+15`
- Items: `+4`
- Payments: `+8`

Payment discrepancy:

- Current: `77` unlinked payments totaling `$108,114.91 USD`
- Historical control: `73` totaling `$85,414.91 USD`
- Difference: `4` payments and `$22,700.00 USD`

The current source package must include a `reconciliation-register.json` whose
`source_manifest_sha256` exactly equals the selected bounded manifest digest.
If it is absent, the UI reports the current register as unavailable. If it is
present but mismatched, the server rejects it closed.

When individual payment evidence is ready, the register may set
`individual_payment_evidence` to `ADMITTED` and point `payment_crosswalk` at a
same-custody JSON file. The file must carry the selected manifest digest and
one record per unlinked payment with a unique provider payment ID, USD amount,
ISO transaction date, customer reference, invoice-candidate evidence, source
version, custody digest, and an explicit classification. The server verifies
the file digest, manifest binding, cutoff-bounded dates, exact record count,
exact amount total, and duplicate IDs before projecting it. A valid crosswalk remains read-only
evidence; it never applies a payment, binds an identity, or posts Accounting.

## HCP source qualification

The authorized All County HCP packet was checked with the new read-only
qualification command:

```sh
PYTHONPATH=backend python backend/scripts/qualify_hcp_current_provider_package.py \
  --package-root /protected/hcp/migration-company-source-20261127/current-provider-history-package-20261127-v2 \
  --expected-company-id f8b460b4-e08c-4437-abc0-f8fd17ad8966
```

Manifest digest `114c6c90848e409df4c964d79a8589c0ea7299ad267bdb56287ddd178477185b`
has 12,573 present, hash-valid artifacts and unchanged domain counts of 5,489
Customers, 6,052 Jobs, 1,389 Estimates, 5,987 Invoices, and 444 Appointments.
The packet is not admitted as complete: 6,052 job-detail objects coexist with
4,902 appointment payloads and 998 provider-error payloads in the job-detail
artifact family. The qualifier therefore returns
`BLOCKED_SOURCE_INVALID` with `job_detail_provider_error_payloads`; this is a
source completeness blocker, not a permission to infer or repair records.

## Implemented behavior

### Reconciliation workspace

The existing QuickBooks Cutover surface now renders the current register when
admitted by the server:

- fresh versus historical population counts;
- current versus historical unlinked-payment count and amount;
- population family deltas;
- A/R and source-crosswalk exception descriptions;
- recommended resolution for each exception;
- evidence references and source cutoff;
- explicit `NOT_ADMITTED` individual-payment evidence state;
- exact admitted payment crosswalk rows and classification counts when the
  custody-bound crosswalk is supplied;
- human-judgment warning and mutation authority `none`.

No browser action can resolve, bind, write off, apply, post, or mutate a
payment. The accountant must review provider payment ID, customer/invoice
relationship, amount, date, and source evidence before disposition.

### Beacon

When the digest-bound register is present for the authorized Company, Beacon's
active recommendation path emits:

`QBO payment and A/R reconciliation requires accountant review`

The recommendation preserves the measured 77-payment discrepancy, source
manifest digest, cutoff, affected capabilities, evidence quality, and the
normal QuickBooks migration/reconciliation destination. It explicitly states
that no loss, recovered revenue, or cash impact is inferred. It is an evidence
gap recommendation, not an accounting mutation.

Without the admitted register Beacon remains `ADAPTER_GATED`; it does not
infer a financial exception from the absence of a file.

### Luminary

Luminary's existing accounting completion reasoning remains authoritative for
economic interpretation. The new workspace supplies the accountant-facing
source discrepancy and preserves the existing distinction between source
evidence, reconciled Accounting authority, Cash Health, and Economic Health.
Until the A/R bridge and payment crosswalk are accepted, Luminary must remain
partial or unavailable for conclusions that depend on reconciled accounting.

### LIA

Existing LIA composition can explain the Beacon recommendation and direct an
authorized owner/accountant to `/accounting/quickbooks-migration`. It must
preserve the cutoff, source digest, measured discrepancy, limitations, and
human-review requirement. Employee-safe LIA must not expose owner/accountant
reconciliation destinations.

## Required human resolution

The exact missing dependency for individual resolution is the admitted fresh
payment crosswalk: one record per unlinked provider payment containing the
provider payment ID, amount, transaction date, customer reference, invoice
candidate evidence if any, source version, and custody digest. An accountant
must then classify each item as matched, ambiguous, source-only, duplicate,
refund/reversal, or another approved disposition. No fuzzy identity matching
is permitted.

The A/R bridge also requires the same-cutoff source control, invoice
population, customer credits/unapplied payment treatment, and accountant
certification. The existing source report does not prove native ACP A/R
reconciliation.

## Qualification status

The read-only register gate can be run without the application or database:

```sh
PYTHONPATH=backend python backend/scripts/qualify_qbo_reconciliation_register.py \
  --evidence-root /var/lib/acp-qbo-production-evidence
```

It exits nonzero and reports the exact closed state when the bounded packet,
register, or crosswalk is unavailable or invalid. It exits zero only after the
register and admitted crosswalk pass their digest, cutoff, population, and
amount controls. The receipt always reports mutation authority `none`.

Passed locally:

- Python compilation for the changed QBO/Beacon modules and tests.
- HCP current-provider qualification tests: `3 passed`; protected v2 artifact
  check completed with the disclosed 998-error fail-closed result.
- Read-only digest-bound register projection smoke logic was statically checked.
- Focused backend QBO reconciliation/qualification tests: `5 passed` in a
  temporary pytest environment.
- Complete configured frontend suite: `177 files / 832 tests passed`.
- TypeScript project build, Vite production build, and full frontend ESLint.
- `git diff --check`.

Not executable in this checkout:

- Full pinned backend pytest: the checkout does not have the approved pinned
  Python dependency environment; the focused QBO tests use only a temporary
  pytest environment.
- PostgreSQL-backed qualification: not launched.
- Authenticated All County browser acceptance: not launched.

The prior qualification environment remains separate and was not interrupted.

## Next exact action

Operations/Reviewer must admit the fresh reconciliation register and its
per-payment evidence into the authorized QBO evidence root, with the manifest
digest binding above. Then run the repository-pinned backend/frontend suites
and the authenticated accountant workflow. Until that happens, the workspace
is operationally prepared but cannot claim that the 77 items are individually
resolved or that Accounting is reconciled.
