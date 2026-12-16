# OM2 Enterprise Integration Contract — 2026-12-16

## Authority and frozen state

Laptop Master remains the sole integration and protected-execution authority.
Laptop Reviewer remains the independent qualification authority. This contract
does not grant a Worker Control lease, deployment authority, provider authority,
source-write authority, financial-posting authority, or access to credentials.

The current application candidate is
`989e89d08046083067fc345862a124b8ba5557bb`; its review packet is frozen at
`28a1abe7c5b715812d19d71538155fe6e7d237bf`. Existing OM2A, OM2B and OM2
Enterprise worktrees, published commits, evidence, and the two active disposable
Compose campaigns must not be rewritten, cleaned up, or repurposed.

## Nonconflicting ownership

- **OM2A** owns read-only HCP packet interpretation, customer/source identity
  crosswalks, attachment custody reconciliation, appointment failure
  classification, and immutable provenance evidence. It does not admit protected
  rows or write HCP.
- **OM2B** owns QBO/accounting admission packaging, record-level accounting
  exception handling, source-to-native report reconciliation, preserved offline
  Chase import qualification, and financial workflow evidence. It does not write
  QBO, post financial activity, activate a banking provider, or implement native
  payroll.
- **OM2 Enterprise** owns the durable queue, resource arbitration, contract
  conformance, successor composition proposal, and evidence index. It does not
  supersede Laptop Master or Laptop Reviewer.
- **OM1** retains exclusive native payroll implementation ownership. OM2 may use
  frozen payroll evidence only as a regression dependency and must not create a
  competing implementation.

## Shared data contract

`twelvehats-historical-read/v1` and
`twelvehats-accounting-report-read/v1` remain the integration floor. Every
record must retain provider, source object ID, source/acquisition timestamps,
canonical ID only when exactly bound, evidence digest, transformation version,
authority, relationship lineage, and `aggregation_safe`. Unknown or unavailable
source data is never converted to zero, absence, or a guessed relationship.

Financial facts additionally require source currency, signed amount, transaction
date, posting/status state, account and counterparty binding disposition,
duplicate/overlap disposition, and an immutable evidence reference. Source
reports are never relabeled as native reports. A financial family may advance
independently only when its debits and credits balance, its dependencies are
complete, replay is idempotent, and unexplained variance is exactly zero.

## Evidence and successor rules

Each executable receipt must bind the candidate SHA, migration head, company and
tenant identity, source manifest digest, configuration with secrets redacted,
record counts by disposition, monetary control totals, test/browser results,
start/end timestamps, and output digest. Actual protected evidence, sanitized
evidence, synthetic qualification, and unavailable evidence must be labeled
separately.

No completion claim is valid without:

1. record-level source traceability and complete exception dispositions;
2. zero unexplained financial variance;
3. idempotent replay or rollback-safe recovery evidence;
4. authenticated rendered-browser qualification for historical, accounting and
   banking workflows;
5. regression, permission, security, and cross-tenant negative tests;
6. independent Laptop Reviewer reproduction against the exact successor SHA;
7. Laptop Master acceptance of the successor integration packet.

## Resource policy

This 6-core, 16-GB host permits one heavyweight campaign and at most two light
lanes. Test parallelism is capped at two workers. Simultaneous full browser
suites, full frontend suites, database restores, or Docker image builds are not
permitted. The existing `om2_csr_p0` and `om2b_real_browser_history_02` Compose
projects and their ports are reserved and must remain undisturbed. Protected-host
accounting admission is the initial heavyweight campaign; local work remains
light until that campaign completes or is explicitly released by Laptop Master.

The machine-readable execution order and dependency gates are in
`docs/coordination/om2-enterprise-execution-queue-20261216.json`.
