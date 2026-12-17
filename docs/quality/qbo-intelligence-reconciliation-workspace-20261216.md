# All County QBO Intelligence Reconciliation Workspace

Status: `INTELLIGENCE_OPERATIONAL_GOVERNED_EXCEPTIONS_ACCOUNTING_ADMISSION_PENDING`

Branch: `work/intelligence-successor-laptop-master-20261217`

This successor is read-only. It does not apply payments, change A/R, post
Accounting, write QuickBooks, move money, or create native identity bindings.
Pending accountant decisions are preserved as governed exceptions and do not
block Beacon detection, Luminary analysis, or LIA assistance.

## Authorized evidence and current custody state

Company: All County Plumbing and Leak  
Realm: `9130357972400696`  
Cutoff: `2026-11-19`  
Historical archive run: `qbo-production-20261119T235000Z`  
Historical archive manifest: `b9a8bd5139bf70e80131c0c8096459e4f1c65576049ee58d91b683d8eeb5378f`  
Historical archive population: `20,702` records

The latest protected handoff is the authoritative evidence basis for this
workspace: run `qbo-production-allcounty-20261216T200709Z`, fresh manifest
`0f3c62dab4c70e0439ac263aab66000e4b6ceb1781c32cb98cc2707ab10ae18c`, fresh
population `20,864`, and historical bounded population `20,748`. The current
mounted preview runtime still exposes only the older sealed 20,702-record
archive; that runtime mismatch is disclosed and never silently substituted for
the protected handoff.

Population delta:

- Customers: `+5`
- Deposits: `+14`
- Invoices: `+15`
- Items: `+4`
- Payments: `+8`

Protected handoff payment discrepancy, retained as a governed exception:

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

## Protected runtime inspection — 2026-12-16

The preserved All County preview services are healthy at the existing local
runtime endpoints (`18184` backend and `18185` frontend). The deployed QBO
source-evidence endpoint is read-only and reports the sealed archive snapshot
`qbo-production-20261119T235000Z`, cutoff `2026-11-19`, custody manifest
`f6640c0d531eaa8a822e82f697b3aaead65c8ae7b52a3c527e9616642c4d4f4a`, and
snapshot digest
`dc682d25fa20327ee0c7663835a99f61feefdc93e1161466a5f0528c37d998ed`.
It reports 20,702 QBO records and the sealed source-report controls balance,
but retains the following unresolved source limitations: five zero-net
presentation rows in the GL comparison, a `$100,801.91` invoice-to-A/R bridge
gap, 73 provider-identified payments without a linked transaction, 102 pending
AMEX rows with four exact repeats, payroll summary/history disagreement, and
accounting-only scope with no detailed payroll evidence. The endpoint exposes
no mutation authority; its aged-receivables report remains temporarily
unavailable.

The current protected image predates the successor financial-reconciliation
route and does not mount the HCP source package, so the route is intentionally
not presented as deployed runtime functionality yet. The successor now
requires an explicit `HCP_SOURCE4_PROVIDER_COMPANY_ID` binding: the HCP
provider namespace (`f8b460b4-e08c-4437-abc0-f8fd17ad8966`) is distinct from
the ACP Company UUID. A local route proof against the preserved HCP v2 packet
and QBO register returned `PASS_WITH_DISCLOSED_EXCEPTIONS`, four named
HCP/QBO exceptions, and zero external mutations; deployment remains gated on
Operations mounting the authorized HCP package and binding both source
identities in the protected runtime.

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
The packet contains 6,052 job-detail objects plus 4,902 appointment payloads
and 998 `Archived job` responses from the appointment endpoint in the same
artifact directory. The qualifier distinguishes these known archived-job
appointment limitations from actual job-detail errors and returns
`PASS_CURRENT_PROVIDER_PACKAGE_WITH_DISCLOSED_LIMITATIONS`. No appointment is
inferred for an archived job, and any unclassified provider error remains a
closed qualification.

The HCP/QBO cross-source qualification can be run against the authorized
evidence lanes without opening either provider connection:

```sh
PYTHONPATH=backend python backend/scripts/qualify_all_county_hcp_qbo_reconciliation.py \
  --hcp-package-root /protected/hcp/migration-company-source-20261127/current-provider-history-package-20261127-v2 \
  --qbo-register /protected/qbo/reconciliation-register.json \
  --expected-company-id f8b460b4-e08c-4437-abc0-f8fd17ad8966
```

The protected run returns `PASS_WITH_DISCLOSED_EXCEPTIONS`, not Accounting
admission. It records 1,448 HCP payments marked `imported_from_quickbooks`
against 1,237 QBO payment records, a `+211` exact-ID crosswalk exception; 19
HCP refunds without provider identity; the QBO A/R bridge difference of
`$100,801.91`; and the QBO 73-payment / `$85,414.91` unlinked-payment review.
Because the HCP manifest has no source cutoff, aggregate HCP and QBO counts are
explicitly not treated as row matches. Resolutions require provider IDs,
same-cutoff evidence, and accountant review; the receipt has no mutation or
Accounting authority.

The same receipt is available at
`GET /api/v1/migration/source-history/financial-reconciliation` for callers
with `COMPANY_ACCOUNTING_RECONCILE`. QuickBooks Cutover renders its aggregate
exception seam in the Exceptions section and keeps the provider-ID crosswalk
and all mutation actions in the governed accountant workflow.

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
economic interpretation. Its evidence package now consumes the same validated,
digest-bound QBO register used by Beacon and emits a measured
`SOURCE_READINESS` finding containing the current 77 / `$108,114.91` control,
the historical 73 / `$85,414.91` control, exception classes, and exact review
next steps. This preserves the distinction between source evidence, reconciled
Accounting authority, Cash Health, and Economic Health. Until the A/R bridge
and payment crosswalk are accepted, conclusions that depend on reconciled
accounting remain partial or unavailable; the finding does not block unrelated
Luminary analysis.

### LIA

LIA now retrieves the validated QBO register through the Accounting permission
boundary and returns a separate `qbo` evidence reference with cutoff, current
and historical controls, custody digest, governed-exception count, and explicit
no-payment/no-posting/no-resolution limits. It navigates an authorized owner or
accountant to `/qbo-cutover`; it does not expose that destination without the
required permission. Employee-safe LIA still cannot expose owner/accountant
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

## Intelligence qualification status

The combined Beacon → Luminary → LIA behavior is operationally qualified on
authorized synthetic evidence without requiring accountant decisions:

The clean Laptop Master successor was requalified after the historical archive
integration: the focused backend QBO/HCP/Beacon set passed `39` tests with `7`
environment-gated skips; the complete frontend suite passed `169` files and
`784` tests; and the TypeScript/Vite build, Python compilation, and whitespace
checks passed. These checks include the read-only historical catalog, report,
record-search routes, and archive UI. No protected runtime was restarted or
mutated.

A direct Beacon/Luminary/LIA sweep passed `442` tests. Seven additional cases
were unable to set up because the host shell cannot resolve the Docker service
hostname `postgres`; they are environment setup errors, not assertion failures.

The current Master-side synthetic browser receipt was verified using this
successor's `verify-synthetic-intelligence-receipt.mjs`: authenticated synthetic
tenant, foreign-tenant denial, Beacon evidence/drill-down, Luminary evidence,
and LIA explanation/navigation all passed. Its serving SHA is
`7a4bba6aed635e68115fefbef80e04f5bf73f4e6`; the receipt explicitly reports
`all_county_operational_acceptance: false`. It is qualification evidence only,
not protected All County acceptance.

- backend intelligence qualification: `471 passed`; seven host-only setup
  errors were database-backed tests unable to resolve the unavailable Docker
  hostname `postgres`, not assertion failures;
- configured frontend intelligence/route suite: `13 files, 112 tests passed`;
- exact-SHA synthetic receipt contract: `3/3 passed`, including available
  navigation permission metadata and fail-closed SHA validation;
- disposable assembled application acceptance: `PASS`, including protected
  principal lifecycle, tenant isolation, restore, and application integration.

The authenticated browser runner was corrected to accept an isolated tenant
whose access-agreement endpoint explicitly reports `required: false`. Its live
rerun was not retained as a receipt because the disposable backend was
OOM-killed during browser navigation (exit 137); the disposable project and
credentials were removed. This is a host-resource qualification limit, not an
Intelligence behavior failure. No current receipt claims All County
operational acceptance.

## Accounting admission qualification

The protected-runtime handoff now includes an executable, read-only admission
qualifier at
`backend/scripts/qualify_protected_intelligence_admission.py`. It composes the
existing QBO register qualification and requires the exact latest manifest and
exception-register digests, cutoff, and 77/73 payment controls. It returns
`PASS_PROTECTED_QBO_INTELLIGENCE_ADMISSION` only when every control matches;
the currently mounted historical runtime returns `BLOCKED_SOURCE_UNAVAILABLE`.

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
- HCP current-provider qualification tests: `4 passed`; protected v2 artifact
  check completed with the disclosed archived-job appointment limitation.
- HCP/QBO cross-source reconciliation tests included in the focused set; the
  protected run returned `PASS_WITH_DISCLOSED_EXCEPTIONS`.
- Complete pinned Beacon/Luminary/LIA intelligence qualification: `471 passed`
  after all migrations applied to a fresh disposable PostgreSQL 16 instance;
  this verifies recommendation evidence, accounting limitations, evaluation
  history, contextual composition, and safe LIA conversation behavior without
  provider or financial mutations.
- Complete pinned backend suite: `4,263 passed, 19 skipped` with all migrations
  applied to disposable PostgreSQL 16 and authenticated Redis 7 services; the
  run was launched from the repository root with both application import roots.
- Read-only digest-bound register projection smoke logic was statically checked.
- Focused backend QBO reconciliation/qualification tests: `5 passed` in a
  temporary pytest environment.
- Complete configured frontend suite: `177 files / 834 tests passed`.
- TypeScript project build, Vite production build, and full frontend ESLint.
- `git diff --check`.

Not executable in this checkout:

- Authenticated All County browser acceptance: not launched.

The prior qualification environment remains separate and was not interrupted.

## Next exact action

Operations/Reviewer must admit the fresh reconciliation register and its
per-payment evidence into the authorized QBO evidence root, with the manifest
digest binding above. The repository-pinned backend/frontend qualification is
complete locally; after admission, run the authenticated accountant workflow.
Until that happens, the workspace is operationally prepared but cannot claim
that the 77 items are individually resolved or that Accounting is reconciled.
