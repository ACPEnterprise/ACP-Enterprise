# Golden Workflow accounting reconciliation contract

Contract: `twelvehats.golden-workflow-002-accounting-reconciliation/v1`

This contract is a validation boundary for the first authenticated Golden
Workflow scenario (`GW001-001`). It is not a transaction generator, posting
engine, or fixture loader. A receipt must be emitted by the rendered
authenticated workflow and must use the actual customer, job, estimate,
invoice, payment, inventory, timekeeping, commission, and LIA identities
created or observed by that workflow.

## Required receipt binding

- `application_candidate` must equal the qualified candidate under test.
- `company_id` and `branch_id` must be the authenticated tenant binding.
- `authenticated_rendered_ui` must be `true`.
- `provenance` must include `source_receipt_sha256`, matching tenant IDs, and
  `captured_from: authenticated_rendered_ui`.
- `operational_ids` must contain unique values for `customer_id`, `job_id`,
  `estimate_id`, `invoice_id`, `payment_id`, `inventory_issue_id`,
  `timekeeping_entry_id`, `commission_id`, and `lia_report_id`.

## Accounting trace

`accounting.components` must contain five legs:

- `revenue`: amount and source IDs; amount must match the scenario manifest.
- `ar_payment`: invoiced, paid, outstanding amounts and source IDs; invoiced
  must equal revenue and paid plus outstanding must equal invoiced.
- `inventory_cogs`: amount and source IDs; amount must match the manifest.
- `labor`: amount and source IDs; amount must match the manifest.
- `commission`: amount and source IDs; amount must match the manifest.

Every component source ID must be one of the operational IDs above. Every
journal line must contain an entry ID, source type, source ID, debit and credit;
lines are one-sided and non-zero, source-traced, and entry IDs are unique.
Reported debit and credit totals must equal calculated journal totals and each
other. `unexplained_variance` must be exactly `0.00`.

## Incremental daily receipt

Each validated scenario result can be appended to a daily receipt through the
same candidate/company/branch binding. The daily receipt rejects duplicate
scenario IDs, source receipt digests, and accounting entry IDs. It reports
component totals, debit, credit, variance, source digests, and a deterministic
`daily_receipt_sha256`.

The validator fails closed when no operational receipt is supplied. It does not
create IDs or accept synthetic accounting evidence as a substitute for a real
workflow receipt.
