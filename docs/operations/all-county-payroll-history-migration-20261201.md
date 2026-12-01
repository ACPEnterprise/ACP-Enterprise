# All County payroll history migration — 2026-12-01

## Authority and scope

This package admits the custody-verified All County manual QuickBooks paycheck
history to an isolated recovery copy. It does not run payroll, post accounting
entries, change compensation, contact employees, or write to QuickBooks or the
hosted Beta database.

The successor package requires application baseline
`add2f4d66b10c8741a39d88b15635ed1f009594c`, source schema
`d9f5h7j1l3n5`, admission schema `e1g3i5k7m9o1`, and reconciliation schema
`f2h4j6l8n0p2`. It preserves the payroll
implementation descended from `95984dbcb3d796ad100cf50b4ad0a0e380189ba0`.

## Source truth and limitations

The sealed paycheck report is expected to contain exactly 709 rows and 30
distinct payroll names. It supports pay date, employee display name, gross pay,
net pay, payment method, check number, and source status. It does **not** support
employee or employer tax detail, deductions, compensation basis/rate history,
commission detail, timecards, or authoritative YTD detail. Those values remain
unpopulated and visibly labeled unavailable; they must not be inferred. Labeled
Employee-level tax, deduction, and YTD values from the sealed Payroll Summary or
Deductions report are admitted separately with their source row and digest.

The reported 2026 gross value of `$302,958.77` is a P&L wage control, not a
value written by the migration. The command locates the exact labeled P&L row,
records its source digest and source period, and compares it with 2026 gross
computed from admitted paycheck rows. The known Payroll Summary versus
paycheck-history variance (gross
`$41,734.39`; net `$35,846.00`) remains an open source-coverage conflict and
must not be hidden by a matching aggregate.

## Laptop Master isolated execution

1. Restore the authorized recovery database on loopback port 18290 and mount
   the protected archive locally. Do not expose either resource publicly.
2. Confirm the database is an authorized protected recovery copy. A fresh copy
   begins at `d9f5h7j1l3n5`; an already admitted copy begins at `e1g3i5k7m9o1`.
3. Run the existing workforce reconciliation before payroll admission:

   ```sh
   PRODUCTION_ACCESS_ENABLED=false \
   TARGET_ENVIRONMENT=payroll_recovery \
   DATABASE_URL='postgresql+asyncpg://<local-custody-reference>@127.0.0.1:18290/<recovery-db>' \
   PYTHONPATH=backend backend/.venv/bin/python backend/scripts/reconcile_historical_workforce.py
   ```

4. Run a read-only payroll dry run while the database remains on the source
   schema:

   ```sh
   PRODUCTION_ACCESS_ENABLED=false \
   TARGET_ENVIRONMENT=payroll_recovery \
   DATABASE_URL='postgresql+asyncpg://<local-custody-reference>@127.0.0.1:18290/<recovery-db>' \
   QBO_MANUAL_ARCHIVE_ROOT='<protected-local-archive>' \
   PYTHONPATH=backend backend/.venv/bin/python backend/scripts/migrate_all_county_payroll_history.py \
     --company-id '<authorized-all-county-company-id>'
   ```

5. Preserve the dry-run JSON. For the already admitted protected copy, do not
   reacquire or delete the 709 paycheck rows. Upgrade in place from
   `e1g3i5k7m9o1` to `f2h4j6l8n0p2` using the standard Alembic command.
6. Apply admission with the additional explicit guard:

   ```sh
   PRODUCTION_ACCESS_ENABLED=false \
   TARGET_ENVIRONMENT=payroll_recovery \
   PAYROLL_HISTORY_APPLY=AUTHORIZED_ISOLATED_COPY \
   DATABASE_URL='postgresql+asyncpg://<local-custody-reference>@127.0.0.1:18290/<recovery-db>' \
   QBO_MANUAL_ARCHIVE_ROOT='<protected-local-archive>' \
   PYTHONPATH=backend backend/.venv/bin/python backend/scripts/migrate_all_county_payroll_history.py \
     --company-id '<authorized-all-county-company-id>' --apply
   ```

7. Repeat step 6. Both runs against the admitted copy must report zero created
   identities and zero created paychecks; the command updates only deterministic
   associations and reconciliation evidence. The second result must report zero
   created identities and zero
   created paychecks. Any digest drift, count mismatch, non-loopback database,
   schema mismatch, Lianne identity mismatch, or employee-count mismatch is a
   hard failure.

Credentials and protected paths belong in the approved secret store or process
environment. They must not be committed or pasted into an evidence receipt.

## Required reconciliation evidence

Record, without exposing private payroll values in Git:

- eight operational employee rows and exclusion of the one disposable synthetic row;
- Lianne Hernandez as `EMP-0006`, Office Manager, with her existing active
  membership, authorized email identity, and `COMPANY_ADMINISTRATOR` role;
- one active Alex Donahue match, with the inactive legacy record retained and no
  duplicate employee created;
- 709 admitted paycheck rows, 30 admitted historical identities, and the exact
  count of matched, unresolved, and quarantined identities;
- per-identity source row count, gross, net, earliest date, latest date, tax,
  deduction, supported YTD values, and native employee resolution decision;
- aggregate gross/net and separately computed 2026 gross/net;
- a documented disposition for every unresolved or quarantined identity;
- a second idempotency run showing zero new records.

Aggregate equality alone is not acceptance. Every historical identity must be
resolved or explicitly retained as unresolved with its source associations.

## Application acceptance

An authenticated user with Payroll reporting-read permission opens Payroll and
reviews **Historical Payroll**. Verify employee filtering, year filtering,
paycheck count, gross/net totals, pay dates, references, and visible source
limitations. Verify an unauthorized user receives no history. This is protected
migration acceptance only after execution against the authorized recovery copy;
synthetic automated tests are technical qualification, not All County acceptance.

## Upcoming cycle inputs genuinely still required

The archive cannot establish current compensation rates/basis, commission rules
or approved amounts, current-period timecards/corrections, withholding elections,
deductions, tax jurisdiction/setup, authoritative YTD balances, or the distinct
operator/approver assignments. Management and Lianne should provide only values
that are absent after protected reconciliation, using Lianne's current spreadsheet
and provider records as comparison evidence. No duplicate payroll entry is needed
until Laptop Master schedules a controlled comparison.
