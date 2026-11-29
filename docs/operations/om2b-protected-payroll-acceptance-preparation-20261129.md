# OM2-B protected Payroll acceptance preparation

Date: 2026-11-29  
Payroll candidate: `fb24a9e56ee2689441cb46c49da2813e7509ba16`  
Keith Demo candidate: `ca0b89f931c193bd983c938d4af89c80e75ae0fb`

## Boundary

This is an acceptance-input and execution packet for Laptop Master. It contains no
employee financial values and authorizes no Payroll execution, payment, tax filing,
Accounting posting, provider write, hosted deployment, invitation, or credential
change. Protected values must remain in approved custody and must not be copied into
Git, chat, screenshots, ordinary logs, or this packet.

The Payroll candidate is synthetically qualified. Actual All County acceptance remains
`NOT_ACCEPTED` until every protected gate below passes against the intended Company and
pay period. Missing, blank, conflicting, or unavailable evidence is never zero.

## Exact protected inputs

### Management or owner confirmation

Management supplies or approves:

1. Intended All County Company and MAIN Branch identities.
2. Payroll population as of the period end: each active Employee, each leave/inactive
   Employee, and each terminated Employee requiring an authorized final or adjustment
   payment. Confirm exact Employee-to-User linkage; a name alone is insufficient.
3. Employment status and effective dates, worker classification, hourly or salary
   basis, approved rate or salary, pay frequency, overtime eligibility and approved
   overtime policy.
4. Every authorized commission/additional-earning plan: earning code, calculation
   basis, rate or amount authority, eligible transactions, earning date, approval
   evidence, caps/thresholds, and effective dates. Absence must be explicitly certified
   as `NOT_APPLICABLE` rather than inferred.
5. Current reviewer and a distinct authorized approver. The person accepting the run
   review cannot approve that run.
6. Approval of the accounting mapping and the variance tolerance used for the
   comparison with the independently accepted spreadsheet result.

Prior repository evidence names seven active roster candidates and two terminated
historical candidates. That is candidate evidence only. Laptop Master must obtain a
fresh protected read-only roster and management must confirm additions, removals,
duplicates, historical identities, status, and exact crosswalks before admission.

### Lianne's protected source packet

Lianne supplies or securely references the existing-process evidence; she should not
re-enter the same Payroll into two live systems:

1. Pay-period start/end, processing date, pay date, frequency, cutoff, and any
   off-cycle designation.
2. Final spreadsheet version for the same Employee population and period, including
   formulas/version identity and a protected digest or controlled source reference.
3. Accepted timecards or authoritative hours by Employee: regular, overtime, paid
   leave, unpaid time, corrections, and approval state.
4. Approved commissions, bonuses, reimbursements, and other earnings with their source
   references and period treatment.
5. Current federal W-4 elections (filing status and applicable Steps 2, 3 and 4), work
   and residence jurisdictions, unemployment jurisdiction, and explicit tax
   applicability states.
6. Each pre-tax, post-tax, garnishment or other deduction/contribution authority:
   type, amount/rate, priority, effective dates, per-period/annual limits, current YTD,
   and explicit `NOT_APPLICABLE` evidence where appropriate.
7. Employee-level YTD wages and taxes, including federal withholding, Social Security
   wages/tax, Medicare wages/tax, Additional Medicare, deductions, contributions,
   other earnings, reimbursements, and net pay, all at one exact cutoff.
8. Prior Payroll/bridge-period coverage through that cutoff and every correction,
   void, reversal or off-cycle payment affecting YTD.
9. Expected gross, employee taxes, deductions, net, employer taxes and Company totals
   from the accepted spreadsheet calculation.

Lianne may identify source locations and reconcile differences; management or the
authorized accountant approves financial authority. No value is inferred from a bank
amount, scheduled duration, address, Employee name, or prior synthetic fixture.

## Acceptance procedure

### 1. Employee roster reconciliation

- Run the approved read-only workforce collector against the protected All County
  Company.
- Reconcile operational Employees, User memberships and historical source identities.
- Classify each crosswalk `EXACT`, `OWNER_CONFIRMATION_REQUIRED`, `UNRESOLVED`, or
  `HISTORICAL_TERMINATED`.
- Require one canonical Employee per included worker and preserve historical records;
  do not reactivate terminated identities to make Payroll pass.
- Record only IDs, presence states, authority versions and digests in the acceptance
  evidence. Any unresolved or duplicate included identity is a hard failure.

### 2. Compensation and commission configuration

- Verify one approved, effective compensation authority covers the whole period or an
  explicitly approved mid-period/proration rule covers each boundary.
- Verify hourly/salary classification, overtime eligibility and pay frequency.
- Reconcile each commission or additional earning to an approved source transaction
  and effective plan. Confirm rejected, cancelled, duplicate and future-period items
  are excluded.
- Require a second authorized person for compensation/earning approval where the
  configured policy demands it. No rate or commission is created from this packet.

### 3. Pay-period configuration

- Create or select exactly one period with start, end, processing date, pay date,
  frequency, timezone and lifecycle matching Lianne's source period.
- Verify no overlapping open period or competing run exists.
- Bind all time, compensation, tax, deduction, YTD and calculation evidence to this
  same period. A missing or mismatched period is `FAIL`.

### 4. Timecard validation

- Confirm every included hourly Employee has a submitted and supervisor-approved final
  revision; salaried Employees require the configured presence/exception evidence.
- Reconcile clock punches, breaks, manual corrections, paid/unpaid classifications,
  regular hours and overtime. Confirm correction audit actor, reason and timestamp.
- Re-run Payroll readiness after the last correction. Draft, stale, conflicting or
  post-snapshot time is a hard failure.

### 5. Tax, deduction and YTD admission

- Use the deployed readiness report to request only missing Employee fields.
- Distinguish `AUTHORITATIVE_ZERO`, `NOT_APPLICABLE`, `MISSING` and `CONFLICTING`.
- Verify effective 2026 tax-table provenance and YTD wage-base/threshold handling.
- Reconcile every YTD family to one certified cutoff and prove prior-period coverage.
- No Employee may calculate while withholding, jurisdiction, deduction, tax table,
  prior-Payroll coverage or YTD is missing or conflicting.

### 6. Calculation comparison with Lianne's spreadsheet

- Assemble and calculate one isolated protected acceptance run; keep all payment,
  filing, remittance, provider and posting execution disabled.
- Compare per Employee: regular pay, overtime, commissions/other earnings, gross,
  taxable wages by tax, employee taxes, deductions, net, employer taxes and YTD.
- Compare Company totals and Employee population/count. Retain calculation and source
  digests plus a field-level variance report.
- Every non-zero variance requires a documented cause and authorized disposition.
  Rounding tolerance must be approved in advance; it must not conceal configuration or
  population differences.

### 7. Distinct operator approval

- Operator A, holding review authority, reviews the register and accepts or rejects it.
- Operator B, a different User holding run-approval authority, approves only an
  accepted, unchanged run.
- Verify audit evidence contains distinct User IDs, timestamps, reason codes and the
  same immutable run digest. Same-actor approval or changed evidence is `FAIL`.
- Closing/sealing may be tested only with a fresh idempotency key and execution outputs
  disabled. Do not release payment or submit Payroll.

### 8. Employee pay-statement verification

- Verify one statement per included Employee after the reviewed calculation state.
- Compare identity, period, hours/earnings, gross, taxes, deductions, net and YTD to the
  accepted register without exposing another Employee's information.
- Sign in as an isolated Employee acceptance persona and require own-statement-only
  access. Cross-Employee and cross-Company requests must be denied.
- Verify corrected statements are versioned, prior versions remain immutable, artifact
  digest is stable, and the UI offers no payment or submission action.

### 9. Accounting posting preview

- Generate preview only. Verify balanced debit/credit totals and approved mappings for
  wage expense, employer tax expense, employee/employer liabilities, deductions,
  reimbursements, cash/payroll clearing and department/job dimensions where approved.
- Reconcile preview totals to the accepted Payroll register and identify every unmapped
  or conflicting account.
- Verify replay does not duplicate a posting candidate and that no QuickBooks or native
  ledger mutation occurs. Actual posting remains a separate Laptop Master/accountant
  authorization gate.

## Acceptance result

Record one final result: `PASS` only when all nine sections pass for the exact protected
Company, period, population and candidate SHA. Otherwise record `FAIL` with blocker
categories and no partial readiness claim. Synthetic qualification and HTTP success do
not constitute actual operational acceptance.

## Keith isolated sales-training coordination

Preserve `ca0b89f931c193bd983c938d4af89c80e75ae0fb` independently from the Payroll
candidate. Laptop Master must retain these non-negotiable gates:

- Keith's existing identity is read from approved mode-0600 custody; no credential is
  exposed, reset, replaced or committed.
- Accessible companies contain exactly fixed synthetic tenant `TwelveHats Demo
  Services` (`c36895cf-8a6f-5c31-a2ed-474dee8d0fc4`). Any All County membership blocks
  activation.
- Authentication context for the Demo tenant succeeds; an attempted All County context
  returns tenant-access denial at both application and API layers.
- The `SALES_DEMO` agreement gate remains mandatory. No acceptance is fabricated and no
  external invitation is issued.
- All records and transactions remain synthetic. Communications, QuickBooks production,
  payroll/tax execution, banking, external payments, identity delivery and live Ads are
  disabled.
- Desktop, tablet and mobile authenticated browser checks must pass after Laptop Master
  activation. The protected All County tenant ID and test credentials must not appear in
  Git or screenshots.

Failure of any isolation check is `FAIL`: revoke/withhold Keith activation and reconcile
access. Keith must never receive actual All County customer, financial, Employee or
operational records.

## Laptop Master integration handoff

Integrate Payroll candidate `fb24a9e56ee2689441cb46c49da2813e7509ba16` and Keith
candidate `ca0b89f931c193bd983c938d4af89c80e75ae0fb` as separate, reviewed contributions.
This packet may accompany them but does not replace either candidate's immutable CI
evidence, hosted authorization, protected backup, deployment review or authenticated
browser acceptance.
