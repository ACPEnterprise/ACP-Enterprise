# OM2-B Payroll and Keith consolidated compatibility

Date: 2026-11-29

## Integration identity

- Laptop Master baseline: `6c54088da490dd665b33b447f81ff8a4d66acc6d`
  (`handoff/p0-final-correction-recovery-6783a78`).
- Preserved Payroll source: `fb24a9e56ee2689441cb46c49da2813e7509ba16`.
- Preserved protected-acceptance source:
  `6b379789d211eea662d26eb4fc58f1f9f74729cf`.
- Preserved Keith source: `ca0b89f931c193bd983c938d4af89c80e75ae0fb`.

This successor selectively replays the accepted contributions on the Laptop Master
baseline. It does not merge their obsolete ancestry and does not remove the baseline's
HCP, QuickBooks, mobile, payment, release or platform corrections.

## Keith lineage resolution

The earlier consolidated attempt added the restoration script and tests without the
corresponding `SalesDemoService` preserved-tenant contract. The resulting imports were
incompatible, so Laptop Master reverted the attempt and removed those test imports.

This successor carries the dependency as one compatible unit:

- fixed synthetic Demo Company identity;
- guarded `restore_preserved_company()` service operation;
- mode-0600 identity-file inspection/restoration command;
- database-backed isolation and credential-preservation tests;
- hosted inspection and authenticated browser handoff.

Restoration fails closed for any access-bearing non-Demo membership, incomplete Demo
state, missing existing identity/credential, unsafe runtime, missing mandatory agreement
publication or credential change. Keith receives no Payroll permission and no All County
Company membership through this contribution.

## Payroll compatibility

The successor retains:

- Employee and historical workforce reconciliation;
- operator-facing Workforce, timecard and Payroll navigation;
- employee clock/timecard and issued own-pay-statement experience;
- pay-period setup and non-empty pending-calculation projection;
- regular/overtime, authorized commission/additional earning, tax, deduction and YTD
  calculation paths;
- distinct accepted-review and approval actors;
- idempotent close/seal behavior with payment, provider and posting execution outside
  this authority;
- the protected acceptance packet for management and Lianne.

Lianne's required comparison remains per Employee and Company total for regular pay,
overtime, commissions/other earnings, gross, taxable wages, employee taxes, deductions,
net, employer taxes and YTD at one exact cutoff. Every non-zero variance requires an
authorized explanation; missing information is not zero.

The protected comparison cannot begin until management supplies the effective roster,
roles, compensation authority, commission rules and separate reviewer/approver, and
Lianne supplies the matching spreadsheet period, timecards, tax elections, deductions,
YTD balances and current pay statements. The detailed field-level checklist and nine
acceptance gates remain in
`docs/operations/om2b-protected-payroll-acceptance-preparation-20261129.md`.

## Acceptance boundary

Technical qualification may prove code compatibility and synthetic isolation. It does
not prove that protected All County Employee inputs are complete, that Keith is active
on the hosted Demo tenant, or that real Payroll is accepted. Laptop Master retains sole
authority for hosted mutation, protected authentication, browser acceptance and
deployment. No invitation, credential change, real Payroll execution, payment, filing,
external notification or Accounting posting is authorized by this contribution.

## Reproducible checks

Run complete immutable CI for the exact successor SHA. Independently exercise:

1. Workforce Employee/history navigation, Workday timecard, Payroll preparation and own
   pay-statement routes using isolated records.
2. Distinct reviewer and approver acceptance plus calculation comparison without
   release or posting.
3. Keith sign-in at desktop, tablet and mobile; mandatory agreement; exactly one Demo
   Company; All County application/API denial; synthetic estimate/invoice/payment; and
   all real delivery/provider capabilities disabled.

Any cross-tenant response, real delivery capability, same-actor Payroll approval,
unexplained Payroll variance or protected-data exposure is `FAIL`.

