# Chase production integration handoff

Status: **implementation qualified synthetically; provider registration, owner authorization, and deployment remain unauthorized**

Candidate base: `f1bd6b9396d47393aa52a2180b671407ee986ceb`

Platform owner: **LHernandez Holdings**. Initial tenant/customer: **All County**.
The Plaid team/application must be owned by LHernandez Holdings and configured as
the commercial TwelveHats multi-tenant platform. It must not be registered as an
All County-owned single-customer application.

## Existing registration audit

Repository source, configuration examples, remote branch history, and deployment
documents were searched. No Plaid application identity, client reference, OAuth
route, callback registration, protected credential mount, or prior provider
registration artifact was found before this handoff. This is not proof that no
Plaid Dashboard team or secret-manager entry exists.

Before creating anything, Laptop Master must check:

1. LHernandez Holdings password manager/SSO directory for an existing Plaid team.
2. Plaid Dashboard team membership, application names, environments, products,
   billing contact, Production request, Compliance Center, OAuth institutions,
   allowed redirects, and API client IDs.
3. The Production secret-manager namespace and host protected directory for an
   existing TwelveHats Plaid client or Item token keyring. List metadata/names
   only; do not print values.
4. Provider invoices/contracts and accounting records for an existing Plaid plan.

If any candidate exists, reconcile legal owner, client ID suffix, application
display name, environment, products, callback origins, and billing authority.
Do not create a second team/application until the existing candidate is formally
classified as reusable, unrelated, or inaccessible by the owner.

## Production and Chase requirements

Plaid Production access—paid or eligible Trial—is required for OAuth. A paid
full-Production application must complete application display information,
LHernandez Holdings company information, the current MSA, Compliance Center, and
Security Questionnaire. Plaid specifically requires the Security Questionnaire
for paid Chase Production access. Verify Chase approval on the Dashboard OAuth
institutions page before presenting authorization to the owner.

Use only Transactions, Balance, and (after separate price approval) Recurring
Transactions. Do not enable Auth, Transfer, Signal, payment initiation, Identity,
or account/routing-number products.

Plaid does not publish the applicable dollar amount before account-specific
Production enrollment. Transactions and Recurring Transactions are monthly Item
subscriptions; Balance is billed per successful request; Transactions Refresh is
per request. Trial may allow up to ten Production Items, but plan eligibility and
the Dashboard quote must be verified. Laptop Master must capture a secret-free
quote containing plan, products, unit/billing model, minimum commitment, billing
contact, renewal/termination behavior, and estimated two-account monthly cost.
Owner approval is required before creating a billable Item or accepting a paid
plan. Transactions subscriptions continue while a valid Item/access token exists
and are not prorated; this must be included in the approval.

## Public application identity and disclosures

Plaid application display name: `TwelveHats` (subject to owner confirmation).
Legal company: `LHernandez Holdings`. All County is the first tenant, not the
provider-account owner. The public application profile must link to TwelveHats:

- privacy policy describing bank account, balance, transaction, category,
  merchant, consent, audit, retention, deletion, and support handling;
- terms of service;
- support/security contact;
- data-use purpose: business cash visibility, reconciliation, and financial
  planning only;
- explicit read-only scope and absence of transfers/payments;
- revocation/deletion procedure, including Plaid Portal/provider revocation;
- tenant isolation and role-based access statement;
- disclosure that Plaid and Chase separately process data under their policies.

Legal/privacy counsel or the authorized owner must approve these public documents
before Production registration. The app must provide the required notice and
obtain consent before Plaid processes end-user data.

## Exact hosted endpoints

With the repository's current Production hostname, register exactly:

```text
https://app.twelve-hats.com/api/v1/accounting/banking/provider/oauth/callback
https://app.twelve-hats.com/api/v1/accounting/banking/provider/webhooks/plaid
```

If Laptop Master selects another owner-approved Production hostname, replace the
origin consistently in DNS/TLS, `PRODUCTION_HOSTNAME`, CORS, allowed hosts, Plaid
Dashboard, and both variables below. Never register a wildcard, Preview URL,
localhost, raw IP, or HTTP URL.

This candidate implements the hosted Link-token, browser Link/OAuth-resume,
server-side public-token exchange, signed webhook, encrypted Item-token and cursor
custody, account crosswalk, synchronization, recovery, and revocation boundaries.
Qualification is synthetic: no Plaid Production Item or All County account has
been connected, and the feature flag must remain disabled until the external
gates below are satisfied.

## Runtime configuration and custody

Non-secret Production environment:

```text
BANKING_PROVIDER_ENABLED=false
BANKING_PROVIDER_IDENTITY=plaid
BANKING_OAUTH_REDIRECT_URI=https://app.twelve-hats.com/api/v1/accounting/banking/provider/oauth/callback
BANKING_WEBHOOK_URI=https://app.twelve-hats.com/api/v1/accounting/banking/provider/webhooks/plaid
BANKING_TRANSACTIONS_DAYS_REQUESTED=730
```

Container-only protected file paths:

```text
/run/secrets/twelve-hats/banking/plaid-client-id
/run/secrets/twelve-hats/banking/plaid-secret
/run/secrets/twelve-hats/banking/item-token-keyring.json
```

Host paths belong below:

```text
/opt/twelve-hats-production/shared/secrets/platform/banking/
```

Directories must be owned by the named Production secret operator, mode `0700`;
files mode `0400` or `0600`; no symlinks; readable by the backend container's
effective UID but not other host users. Preserve the existing read-only mount at
`/run/secrets/twelve-hats`. Never put values in `.env.production`, Compose,
arguments, logs, database migrations, GitHub Actions, or release evidence.

Banking evidence uses the existing read-only application mount
`/var/lib/twelve-hats-evidence/banking`. A separate acquisition worker that must
write sealed raw evidence requires a narrowly scoped read-write submount and a
non-root UID; do not make the backend's whole evidence mount writable. Create and
permission the directory before container startup to avoid the HCP/QBO host-volume
ownership regression. The runtime remains read-only, drops all capabilities, and
uses `no-new-privileges`.

## Database and permission integration

Migration `y4z6b8d0f2h5` adds tenant-scoped provider connections, explicit
provider-to-canonical account bindings, immutable balance snapshots, and signed
webhook replay receipts. It contains only:

- company ID, provider and non-secret Item ID;
- encrypted Item-token ciphertext, key ID and algorithm/version;
- consent expiration and connection lifecycle;
- selected provider account IDs/masks;
- sync cursor ciphertext or protected opaque state;
- last-success/error codes and evidence digests;
- webhook replay identities and timestamps.

Never store the Plaid client secret or plaintext Item access token. Require unique
`(company_id, provider, item_id)`, row-level Company isolation, immutable audit,
and idempotent webhook/sync identities. Migration runs once through the governed
`acp_migrate` identity while traffic is closed. The application identity receives
only required DML grants; it receives no schema ownership or migration role.

Provider connection administration must require a dedicated permission derived
from finance administration; ordinary `COMPANY_ACCOUNTING_READ` may view admitted
balances/transactions but cannot initiate Link, exchange tokens, reconnect,
disconnect, or change selected accounts. Synchronization runs as a scoped system
principal. Reconciliation remains `COMPANY_ACCOUNTING_RECONCILE`; closure remains
`COMPANY_ACCOUNTING_FINANCE_APPROVE`. No permission grants money movement.

## Implemented hosted flow Laptop Master must integrate and qualify

1. Authenticated Company-scoped finance administrator requests a single-use Link
   token. Server loads protected client files and sets `transactions` with
   `days_requested=730`, `US`, exact redirect/webhook URIs, depository checking
   filters, stable tenant-scoped user identity, and no write-capable product.
2. Frontend launches Plaid Link. Chase authentication and account selection occur
   only on Plaid/Chase-hosted pages. Select both All County business checking
   accounts.
3. Backend receives the one-time public token and exchanges it server-side. It
   immediately encrypts the access token using the protected keyring and persists
   only ciphertext. Responses/logs never contain either token.
4. Read back Item/institution/account metadata and require owner confirmation of
   two intended masked checking accounts before acquisition admission.
5. Run initial Transactions Sync to exhaustion. The worker commits its encrypted
   cursor in the same database transaction as the partition. Added/modified rows,
   removal counts, pending-to-posted lineage, provider digests, and signed webhook
   replay identities are preserved.
6. Retrieve current/available balances under bounded policy; Balance calls can be
   billable, so do not poll indiscriminately. Record provider `as_of` separately.
7. Handle `SYNC_UPDATES_AVAILABLE`, consent-expiration/disconnect, Item login
   required, account deselection, cursor pagination mutation/restart, and bounded
   retry without unchanged retry loops.
8. The hosted Banking workspace displays connection health, last successful
   update, account masks, two-account binding, recovery, manual sync and
   revocation—not secrets. Run the bounded `banking-readonly` worker after
   verified update webhooks and on an owner-approved schedule; it does not poll or
   remain resident by itself.

## Historical acquisition and QuickBooks reconciliation

Request 730 days on first Transactions initialization. Record, per account:
requested start, earliest/latest provider row, initial/historical-update completion,
monthly day/statement coverage, removed/modified rows, and actual missing periods.
An earliest row is not proof the intervening period is complete.

For gaps, owner exports each Chase account separately in CSV, OFX, or QFX and
provides official PDF statements as statement evidence inside protected custody.
Use the Banking CSV/OFX/QFX parser followed by the existing preview/confirm import
boundary. Preserve original files sealed and hash them; normalize into
source-specific identities; never overwrite Plaid rows. Cross-source duplicates
are reconciled, not deleted.

Protected QuickBooks evidence is matched by explicit bank lineage first. Same
amount/date/account without explicit identity remains review-required. Invoice
payment clearing creates zero new revenue; purchase/settlement clearing creates
zero new expense; paired equal/opposite legs across the two Chase account IDs are
company-cash neutral. Ambiguous or conflicting records remain held.

## Financial intelligence acceptance

Produce five evidence-bound horizons: 7, 14, 30, 60, and 90 days. Each packet
separately carries:

- actual current and available balances with provider `as_of`;
- posted and pending bank activity;
- scheduled AP, payroll, tax, loan/debt, and other admitted obligations;
- projected collections and other projected activity;
- operating and cash-flow break-even inputs;
- recurring expense/debt candidates with evidence identities;
- completeness, freshness, limitations, source digests, projected cash and
  shortfall.

If any required projected input is absent, the horizon is `MISSING_INPUTS` and no
cash result, shortfall, collection target, or revenue target is invented.

## Deployment gates and regression prevention

1. Integrate onto Laptop Master's selected protected SHA; do not deploy this task
   branch directly.
2. Build immutable images and verify their labels/digests equal that SHA.
3. Pre-create secret/evidence directories with explicit UID/GID and modes. Confirm
   inside a disposable container before migration; never rely on Docker creating
   root-owned host directories.
4. Keep `BANKING_PROVIDER_ENABLED=false`; render Compose and run all configuration,
   migration, tenant-isolation, webhook-replay, OAuth-state, encryption, and
   read-only route tests.
5. Back up/verify recovery, close traffic, run the one-shot migration with
   `acp_migrate`, verify the exact single head, then start backend.
6. Verify callback/webhook external TLS, proxy forwarding, CORS/hosts, CSRF/OAuth
   state, security headers, redacted logs, and authenticated permission denial.
7. Enable only after owner cost approval and Chase registration approval. Run one
   owner-attended connection. Do not automatically post Accounting entries.
8. Rollback is disable flag + traffic closure + retained encrypted connection and
   evidence. Do not downgrade schema or delete Item/token evidence without owner
   revocation authority; losing a token can leave a billable subscription.

## FastAPI pin finding

`backend/requirements.txt` pins `fastapi==0.141.1`. Public PyPI contains that
release, a universal wheel, and declares Python `>=3.10`. The local configured
package index used during qualification exposed releases only through `0.128.8`,
causing resolution failure. This is a package-mirror synchronization/supply-chain
gate, not evidence that the pin is invalid. Do not change the pin arbitrarily.
Laptop Master must either synchronize/approve the mirror artifact or configure the
governed builder to use the approved public artifact with recorded hash, then run
the full locked build and regression suite. No Production integration should rely
on the temporary qualification environment's 0.128.8 fallback.

## Owner-attended authorization checklist

The owner is shown the provider plan/quote, application identity, requested data,
retention/deletion policy, both redirect URLs, consent duration, and read-only
scope. After explicit approval, the owner signs into the hosted TwelveHats app,
chooses **Connect Chase**, completes authentication only on Chase/Plaid, selects
the two business checking accounts, chooses the desired Chase consent duration,
returns to TwelveHats, verifies both masked accounts, and approves initial history
acquisition. No credential is spoken, pasted into chat, or handled by an engineer.

The owner then reviews actual coverage and exceptions with the authorized finance
reviewer. Separate approval is required for supplemental exports and any provider
plan/price change.
