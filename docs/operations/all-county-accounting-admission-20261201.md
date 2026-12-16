# All County accounting admission package

Baseline: `add2f4d66b10c8741a39d88b15635ed1f009594c`  
Schema: `d9f5h7j1l3n5`  
Target: authorized isolated recovery copy only

## Safe admission boundary

The package accepts exactly 20,748 digest-verified bounded QBO envelopes. It does
not acquire from QBO. Each source record is processed independently.

| Family | Permitted disposition |
|---|---|
| Account, Customer, Vendor | Bind only to an existing exact provider-ID mapping; otherwise hold |
| Bill | Bind only to an existing exact QBO bill identity; otherwise hold |
| Journal Entry | Bind only to an existing exact posting-source identity; otherwise hold |
| Invoice, Payment, Purchase, Deposit, Transfer | Preserve as source-backed evidence and hold pending an approved native transaction contract |
| Workforce, Payroll, tax | Preserve under the separately governed authority |

Balanced report totals are necessary controls but are not permission to infer an
account mapping or create a journal. The current application endpoint durably
records exact bindings and independent holds with replay protection. It does not
represent a held transaction as native Accounting truth.

## Protected-host package creation

Laptop Master supplies protected paths and the corrected manifest digest through
host custody, not chat or Git. The output directory must already exist with mode
`0700` and be outside the repository.

```bash
umask 077
python -m scripts.prepare_all_county_accounting_admission \
  --evidence-root "$QBO_PRODUCTION_EVIDENCE_ROOT" \
  --archive-root "$QBO_MANUAL_ARCHIVE_ROOT" \
  --output-dir "$ACCOUNTING_ADMISSION_OUTPUT" \
  --expected-manifest-sha256 "$QBO_CORRECTED_MANIFEST_SHA256" \
  --expected-company-id "$ALL_COUNTY_COMPANY_ID" \
  --population-authority "$QBO_POPULATION_AUTHORITY" \
  --expected-population-authority-digest "$QBO_POPULATION_AUTHORITY_DIGEST"
```

The command fails closed unless:

- the sealed manifest digest matches Laptop Master's corrected acquisition;
- all bounded manifests, envelopes and raw payloads pass digest validation;
- the independently approved population authority names the exact company,
  realm, source run, cutoff, manifests, populations, and financial controls;
- the sealed evidence matches every count, relationship, and control in that
  selected version (a successor snapshot requires a successor authority); and
- the output directory is owner-only.

It produces idempotently:

- `accounting-admission-plan.json`;
- `accountant-decision-register.json`; and
- `accounting-admission-package-receipt.json`.

Existing files are reused only when byte-identical. A conflicting artifact stops
execution and is never overwritten.

Laptop Master mounts that owner-only output directory read-only into the isolated
application runtime and configures both values from protected custody:

```text
QBO_ACCOUNTING_ADMISSION_ROOT=<absolute read-only package mount>
QBO_ACCOUNTING_ADMISSION_RECEIPT_SHA256=<sha256 of accounting-admission-package-receipt.json>
```

Both values are required together. The application revalidates the receipt, plan,
accountant register, internal decision digests, source manifest, record count and
all artifact links before any application-ledger write.

## Isolated application

After the package receipt is retained, Laptop Master starts the application at
the candidate SHA with the corrected evidence mount, the authorized isolated
Company, schema `d9f5h7j1l3n5`, and no QBO write credential. An authenticated
operator holding `company.accounting.reconcile` first reads the native-application
ledger. The UI then submits the exact manifest, plan, register and package receipt
digests returned by that preflight. A stale or substituted package fails closed
before provider-unavailable or record dispositions are written.

The exact-digest command is submitted once to:

```text
POST /api/v1/accounting/source-evidence/qbo/native-application
```

The resulting durable per-family receipt is retained beside the package. Repeat
invocation must report replays rather than create duplicate current records. This
step may bind exact existing native records and create durable independent holds;
it may not post the contract-held transaction families.

## Accountant decisions

The register contains one A/R control decision and one record per unlinked QBO
Payment. Every payment includes provider ID/version, date, reference, customer
and deposit-account references where supplied, amount, provider-unapplied amount,
source/envelope digests and relationship identities.

The default treatment is `HOLD_PENDING_ACCOUNTANT`. Alternatives describe:

- application to an exact verified Invoice;
- retention as unapplied Customer receipt/credit;
- accountant-approved non-Customer reclassification; or
- proven duplicate, void or refund treatment.

Each alternative states its financial consequence. None is preselected, and a
refund remains outside this package's authority.

## Report verification

Preserve the existing source-backed report workspace while admission proceeds.
After application, compare native results to the sealed controls and require:

- Trial Balance difference `$0.00`;
- Balance Sheet equation difference `$0.00`;
- Profit and Loss provider difference `$0.00`;
- General Ledger amount difference `$0.00`; and
- Journal export difference `$0.00`.

Held transactions remain excluded from native completeness claims. Source-backed
reporting remains visibly labeled and cannot substitute for admitted native facts.
No QBO write, external payment, bank-provider activation or live Beta mutation is
authorized.
