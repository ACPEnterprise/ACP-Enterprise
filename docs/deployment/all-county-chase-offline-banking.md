# All County Chase offline banking handoff

Status: **qualified for owner-exported evidence; no automatic bank connection**

Scope: All County Plumbing & Leak's two Chase business checking accounts only.
The preserved commercial Plaid implementation remains disabled with
`BANKING_PROVIDER_ENABLED=false`.

## Connectivity determination

Chase's Digital Services Agreement permits third-party tools to access account
data through approved APIs with the customer's authorization and prohibits use
of customer login credentials by third-party tools. Chase's Account Data Sharing
API materials are expressly aimed at third-party developers with an existing
Chase partnership. No Chase source reviewed establishes a self-service,
read-only API for a single business to connect its own accounts directly to a
privately operated application without an approved third-party application or
Chase partnership.

Chase Access & Security Manager can grant a separately identified human user
`view only` access to selected business accounts. That is useful for controlled
human review and export, but it is not an application API and must not be used
for credential-based automation.

Accordingly, automatic TwelveHats connectivity is held. The immediate supported
method is owner-generated Chase activity/statement export followed by the
existing TwelveHats preview/confirm import. This requires no provider
registration, purchase, shared Chase credential, or external write permission.

Primary references:

- [Chase Digital Services Agreement](https://www.chase.com/content/dam/legal-agreements/library/en/dsa_la/versions/dsa_la.pdf)
- [Chase Account Data Sharing API demo](https://apidemo.chase.com/)
- [Chase business Access & Security Manager](https://www.chase.com/business/support/banking/account-management)
- [Chase account activity download guide](https://www.chase.com/content/dam/chaseonline/en/legacy/content/secure/sso/document/cco_account_activity_quick_reference-lores.pdf)
- [QuickBooks Online manual transaction upload](https://quickbooks.intuit.com/learn-support/en-us/help-article/import-transactions/manually-upload-transactions-quickbooks-online/L0rE9OXBz_US_en_US)

## Owner-operated acquisition procedure

1. The owner signs in to Chase directly. No Chase username, password, one-time
   code, cookie, or trusted-device evidence is entered into TwelveHats, Codex,
   chat, source control, or a support ticket.
2. Select the first checking account and download the maximum activity offered
   by Chase. Prefer QBO/OFX or QFX because their bank transaction identifiers
   are stronger replay evidence; CSV remains supported. Record the exact offered
   start and end dates.
3. Repeat separately for the second checking account. Do not combine the files.
4. Download monthly statement PDFs for periods not covered by activity exports.
   PDFs are custody/control evidence; they are not automatically parsed by this
   workflow. Obtain CSV/OFX/QFX activity for admission wherever possible.
5. Store the original, unedited exports in approved protected custody and retain
   filename, account mask, acquisition timestamp, coverage dates, byte size and
   SHA-256 digest. Never email or paste protected files into chat.
6. In TwelveHats Banking, select the canonical account matching that file, open
   **Import**, choose the file, and review the parsed date range and count.
7. Run **Preview import**. Review new, replay, duplicate, conflict and invalid
   dispositions. Do not confirm a file mapped to the wrong account or with an
   unexplained conflict.
8. Confirm only the reviewed preview. Exact replays remain idempotent; conflicting
   evidence is quarantined instead of overwriting accepted evidence.
9. Repeat files oldest-to-newest for each account, with overlapping boundary
   periods when Chase permits them. Overlap is intentional evidence for replay
   qualification, not a reason to delete source rows.
10. Enter the statement ending balance in **Reconcile statement**, select cleared
    transactions, calculate the difference, and use the existing independent
    prepare/review/close controls. Nothing is automatically posted externally.

## Balance and historical coverage limits

CSV/OFX/QFX export is historical evidence, not a live balance feed. The most
recent transaction or statement balance must not be labeled a current or
available balance. Current and available balances remain owner-observed Chase
values until an approved API connection exists. Record the Chase observation
time and account mask if those values are used operationally.

Chase materials confirm selectable account-activity downloads, but the reviewed
business documentation does not guarantee a fixed maximum history period.
Capture the actual coverage offered for each account. Use monthly exports and
statement evidence to identify gaps; classify a gap as unavailable evidence,
not a zero-activity period.

## Reconciliation and financial intelligence

- Import each account into its own canonical bank account. Account identity is
  never inferred from a filename alone.
- Existing source identity/digest controls prevent exact replay and flag changed
  evidence.
- Existing transfer matching pairs opposite-direction, equal-amount transactions
  across the two owned accounts. Transfer candidates remain reviewable and are
  excluded from revenue/expense reconciliation to avoid double counting.
- Reconcile protected QuickBooks evidence by source identity, date, amount,
  direction and account. Description similarity alone is insufficient for an
  authoritative match.
- Luminary may consume accepted actual transaction evidence and reconciled
  statement balances for categorization, recurring-expense analysis, debt
  service and 7/14/30/60/90-day forecasts. Forecast values remain projected;
  owner-observed bank values remain actual as-of observations.
- No import creates a transfer, withdrawal, payment, Chase mutation, or automatic
  QuickBooks/accounting posting.

## Qualification receipt

Preserved implementation: `0cb8235a321e602f91cd8c8ee9412764ef795b12`.

On Linux Python 3.12 with unchanged dependency pins:

- banking parser/connectivity/operator tests: **18 passed**;
- rendered Banking route and API tests: **13 passed**.

The tests cover Chase CSV and QFX/OFX normalization, source identity and digest,
preview/confirm behavior, replay/duplicate handling, transfer identification,
reconciliation contracts, and the rendered file-selection workflow. They use
synthetic evidence and are technical qualification, not actual Chase acceptance.

## External actions and holds

Owner action is limited to protected, direct Chase export and custody of the two
accounts' files, plus confirmation of their canonical account masks. No provider
registration or purchase is required for the offline workflow.

Laptop Master may integrate this handoff after the frozen operational release
and after resolving the banking migration graph. No deployment, provider
activation, protected-file acquisition, or Production mutation is authorized by
this document.
