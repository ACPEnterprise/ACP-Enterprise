# Chase read-only banking authorization

## Scope and status

This candidate is qualified with synthetic data only. No All County bank account,
balance, transaction, Plaid Item, or Chase authorization was accessed. The
repository contains no verified Plaid production registration or protected token
reference. Production connection therefore remains externally gated.

The allowed products are `transactions`, `balance`, and, when enabled by the
provider, `recurring_transactions`. Transfer, Auth/payment initiation, account
number retrieval, withdrawals, payments, journal posting, and automatic
accounting posting are outside this authorization.

## Owner authorization procedure

1. Laptop Master verifies or creates the TwelveHats Plaid production application,
   completes Plaid's compliance and institution-registration requirements, and
   confirms Chase Transactions and Balance availability in the Plaid Dashboard.
   This may have provider cost and therefore requires owner approval before
   activation.
2. A security administrator stores the Plaid client configuration in the approved
   secret manager. Application configuration receives opaque secret references
   only. Never enter a Chase username, password, MFA value, Plaid secret, public
   token, or access token in Codex, source control, logs, tickets, or chat.
3. Configure an exact HTTPS OAuth redirect URI for the approved TwelveHats
   environment. Do not use a wildcard or an unapproved hosted environment.
4. Create a company-scoped Link token for All County with country `US`, product
   `transactions`, optional `balance` and `recurring_transactions`, and
   `transactions.days_requested=730`. Do not request Transfer or payment products.
5. The owner opens Plaid Link, selects Chase, and is redirected to Chase. The owner
   authenticates only on the Chase-controlled screen, selects both business
   checking accounts, grants read-only data access, chooses the desired consent
   duration, and returns through the registered redirect.
6. The backend exchanges the one-time public token server-side. The resulting
   access token and incremental cursor are AES-256-GCM encrypted with tenant-bound
   authenticated data using the protected keyring; plaintext is never persisted
   or returned. Plaid client credentials remain protected files.
7. Read back the two selected masked account identities. The owner confirms they
   are the intended All County checking accounts before the first acquisition.
8. Run the bounded `banking-readonly` worker to complete initial Transactions
   Sync, acquire distinct current/available balances, and atomically commit the
   encrypted cursor with transaction evidence. Signed Plaid webhooks are replay-
   protected; schedule or trigger the same worker for incremental acquisition.
9. Compare the earliest provider transaction for each account with the requested
   business-history start and monthly statement inventory. An early transaction
   is not proof that a month is complete.
10. For gaps older than provider retention, the owner downloads Chase account
    activity or official statements for each account. Use CSV/OFX/QFX when
    available and retain PDF statements as statement evidence. Preview imports,
    validate account and period identity, and confirm only after duplicate and
    reconciliation review.
11. Reconcile bank evidence to protected QuickBooks evidence by explicit bank
    lineage first. Exact amount/date/account candidates without explicit lineage
    remain review-required. A bank deposit that clears an existing invoice payment
    has zero new-revenue effect. Paired transfers between the two Chase accounts
    have zero company income/expense effect.
12. An authorized finance reviewer accepts or holds exceptions and separately
    closes reconciliations. The connection remains read-only.

Revocation is initiated only by a provider administrator in Banking. TwelveHats
first confirms Plaid Item removal and then marks the local connection revoked;
admitted evidence is retained. `ITEM_LOGIN_REQUIRED` and consent-related webhooks
hold the connection until the owner completes hosted Link update mode.

## Historical acquisition contract

Plaid documents a 90-day default and 730-day maximum initial request. TwelveHats
must request 730 days when Transactions is first initialized. Plaid retains later
transactions for the life of the Item, so preserved cursor continuity is required.
If Transactions was initialized with a shorter window, changing
`days_requested` later does not expand it; relinking would require a deliberate
owner decision. Chase exports/statements are the supplemental source for older or
provider-missing periods.

Every imported row preserves source system, external identity, source digest,
acquisition and source-as-of timestamps, posted/effective dates, pending/posted
state, account identity, and pending-to-posted relationship. Replays are
idempotent, digest drift conflicts fail closed, and unsupported identity mappings
are held.

## Luminary, LIA, and Beacon boundary

The contract exposes actual current and available cash with an `as_of` timestamp
separately from projected cash. Projected obligations, payroll requirements,
debt service, collections, operating break-even, shortfalls, and collection
targets remain `null` when their authoritative inputs are absent. Luminary may
calculate from the evidence packet; LIA may explain the calculation and evidence
limitations; Beacon may warn on admitted conditions. None may invent an input,
move money, post accounting, or override bank/Accounting authority.

## Provider references

- Plaid OAuth and Chase app-to-app behavior: https://plaid.com/docs/link/oauth/
- Plaid Transactions history and 730-day maximum: https://plaid.com/docs/transactions/
- Plaid Transactions Sync and webhooks: https://plaid.com/docs/api/products/transactions/
- Chase transaction/statement download capability: https://www.chase.com/business/support/payments/standalone-solutions/business-online
