# Golden Workflow accounting reconciliation v2

The v2 accounting gate consumes source-linked posting receipts from the
governed accounting lifecycle. It does not accept journal lines, synthetic
ledger fixtures, or an application integration receipt with a `GAP` status as
substitutes for posted source evidence.

Contracts:

- Source workflow: `twelvehats.golden-workflow-001/v1`
- Accounting qualification: `twelvehats.golden-workflow-002-accounting/v2`
- Reconciliation: `twelvehats.golden-workflow-002-accounting-reconciliation/v2`

## Required posting receipt

Each `accounting.posting_receipts[]` object must contain:

- `company_id` and `branch_id`, matching the authenticated scenario;
- `source_event_id`, unique within the scenario;
- `source_type` and `source_id`, with `source_id` matching an originating
  customer, job, invoice, payment, inventory issue, timekeeping or commission
  identity;
- `journal_id`, unique within the scenario;
- `journal_version`, a positive integer;
- `policy_version`;
- `status: "posted"`;
- `effective_date` and `posted_at`.

Pending, failed, reconciliation-required or absent receipts fail the gate.
The same `(source_type, source_id)` cannot be recognized more than once.

## Required journal binding

Every accounting journal line must include `journal_id` and `source_event_id`
and must match the corresponding posted receipt's source type, source ID and
source event ID. Journal lines must cover exactly the posted journal receipts,
remain one-sided and non-zero, and balance exactly.

Every non-zero accounting component source ID must have a matching posted
source receipt. A genuinely zero component must be represented explicitly with
`amount: "0.00"` and `source_ids: []`; the validator never turns a missing
amount into zero. The reported unexplained variance must be exactly `0.00`.

## GAP handling

The final receipt must contain `golden_workflow.status: "PASS"`. `GAP`,
`PASS_WITH_*`, unavailable reports, pending approvals and missing source-linked
receipts are failures. The application integration runner retains an explicit
diagnostic mode for setup, but `--require-golden-pass` makes a final invocation
fail closed.
