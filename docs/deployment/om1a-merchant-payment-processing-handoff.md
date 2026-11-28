# OM1-A merchant payment processing handoff

## Immutable candidate

- Branch: `work/om1a-merchant-payment-processing-18`
- Application candidate: `de0d9f04fd3ceaf44bf8c7dfd042b80990f0c86f`
- Merchant implementation commit: `a973cb94e9c3b47ea7811f2b7e5568ea6b2c7482`
- Parent revenue-cycle handoff: `46add3cd97682710cc08242f38a7642cdb4c6cfa`
- Preserved revenue-cycle implementation: `1f0eba92f2b1dcb1ad96ddcb488311c74427614b`
- Preserved original bounded revenue candidate: `8c620d396f2ffa7fa630c5eecc6de78cfdfd7903`
- Schema transition: `z5b7d9f1h3j6` to `a6c8e0g2i4k7`

The candidate is not deployed and has not contacted a merchant provider. All
provider responses, webhooks, payments, refunds, payouts, and disputes used in
qualification were synthetic and confined to disposable databases.

## Qualified behavior

- Provider-independent hosted-checkout and payment-provider contracts with a
  first Square adapter.
- Hosted card/debit and eligible ACH links on desktop and technician Mobile;
  TwelveHats never collects PAN, CVV, or bank credentials.
- Server-derived technician payment authority: the Mobile request contains no
  Company, Branch, Customer, Invoice, amount, currency, or payment instrument.
- Invoice-bounded full or partial collection, replay-safe idempotency, signed
  webhook completion, one receipt, and deterministic Invoice application.
- Refund submission against the captured provider payment ID. A signed final
  webhook, not the synchronous response, establishes success and reverses the
  exact Invoice application.
- Deposit preparation, payout/fee settlement evidence, retained variances,
  chargeback reconciliation, duplicate-event prevention, and receipt history.
- Tenant-scoped merchant metadata with opaque credential references and a
  protected secret-custody writer. Credential values never enter database rows,
  APIs, client bundles, logs, Git, or this handoff.
- Forced-RLS provider routing. A `NOSUPERUSER NOBYPASSRLS` probe proved the
  company-scoped opaque route visible with no Branch context, the economic
  refund invisible, and only the exact routed Branch visible after selection.
- Existing Accounting/Banking payment, refund, deposit, settlement, and fee
  projections remain the downstream authority for Luminary and Beacon.
  Technician commission eligibility remains owner-policy gated.

## Qualification evidence

- Backend payment/field/Invoice/Accounting/Beacon regression: `118 passed`.
- Backend merchant-focused rerun after the RLS route correction: `6 passed`.
- Mutation-coverage, Invoice, and merchant regression after hosted CI identified
  missing classifications: `37 passed`. All six merchant mutations and the
  preserved direct-Invoice mutation now have explicit replay classifications
  bound into the platform contract fingerprint.
- Repository Ruff: PASS, zero findings.
- Repository Ruff format: PASS, `1668 files already formatted`.
- MyPy on all 13 merchant-changed backend source files: PASS, zero findings.
- Full repository MyPy: PASS, zero findings across `1044` source files. The
  candidate includes a behavior-neutral local narrowing for optional Invoice
  Job lineage that cleared the three prior economics findings; its focused
  native-evidence regression is `2 passed`.
- Frontend: `173` test files / `808` tests PASS; lint PASS; build PASS (`2741`
  transformed modules).
- Mobile: `20` suites / `163` tests PASS; typecheck and lint PASS.
- Frontend dependency audit: zero vulnerabilities.
- Mobile dependency audit: zero vulnerabilities.
- Fresh PostgreSQL migration: PASS; downgrade to `z5b7d9f1h3j6`: PASS; forward
  re-upgrade: PASS; single head `a6c8e0g2i4k7`.
- Alembic drift check: PASS, no new upgrade operations detected.
- Local frontend execution used Node `22.23.1`; the repository and hosted CI
  remain pinned to Node `24.22.3`. Laptop Master must retain the pinned runtime
  for integrated qualification.

## Protected configuration prerequisites

Laptop Master must bind all values through the candidate release manifest:

- `MERCHANT_PAYMENTS_ENABLED=true` only in the approved sandbox/Beta runtime.
- `MERCHANT_RUNTIME_ROOT` as an absolute protected mount outside the repository.
- `MERCHANT_REPOSITORY_ROOT` as the immutable application root.
- `MERCHANT_CHECKOUT_RETURN_ORIGIN` as the exact HTTPS application origin.
- Files and directories owned by the runtime identities with directory mode
  `0700` and secret-file mode `0600`.

Use `backend/scripts/provision_merchant_secrets.py` with protected input files,
never command-line secret values. Then an authenticated actor with
`COMPANY_PAYMENT_FINANCE_APPROVE` supplies only the verified Square merchant ID,
location ID, accepted methods, and mobile policy. The server derives secret
references and the exact webhook URL; activation fails closed until protected
readback succeeds.

## Merchant authorization required from the owner

Before actual Square sandbox acceptance, the owner must approve and provide:

1. An owner-controlled Square Developer application and All County sandbox
   seller, plus authoritative merchant and location identities.
2. Protected custody transfer of the sandbox access token and webhook signature
   key. Do not paste either value into chat, Git, `.env`, or a command argument.
3. OAuth scopes limited to `MERCHANT_PROFILE_READ`, `ORDERS_READ`,
   `ORDERS_WRITE`, `PAYMENTS_READ`, `PAYMENTS_WRITE`, and `PAYOUTS_READ`.
4. The exact generated webhook URL and subscriptions for payment, refund,
   payout, and dispute events listed in the architecture decision.
5. Accepted card/ACH methods, merchant pricing, settlement account and schedule,
   refund limits/approvers, chargeback operations, fee/clearing mappings, and
   technician commission basis/reversal policy.
6. A sandbox-only Release GO for authenticated acceptance. This must cover
   hosted card, pending/completed ACH, partial payment, refund, duplicate
   webhook, payout/fees, chargeback, provider outage, and cross-tenant denial.

An OAuth refresh-token rotation implementation and evidence are mandatory
before any production seller connection. The qualified static sandbox-token
path is not production credential lifecycle authority.

## Integration and rollback

1. Integrate the exact commit without modifying protected authority directly.
2. Re-run Node `24.22.3` frontend/Mobile qualification and full integrated
   backend gates.
3. Take and independently restore a fresh database backup before migration.
4. Upgrade through `a6c8e0g2i4k7`; verify one head, no drift, forced RLS, secret
   mounts, and runtime identity restrictions.
5. Keep merchant payments disabled until the protected configuration, sandbox
   credentials, webhook registration, and owner-approved policies are present.
6. For application rollback, disable merchant payments and restore the prior
   immutable application artifact. Leave the additive merchant tables in place
   so payment evidence is never destroyed. Schema downgrade is intentionally
   permitted only before any merchant configuration, checkout, or routing
   evidence exists; afterward it fails closed.
7. If migration itself fails before evidence exists, downgrade to
   `z5b7d9f1h3j6` or restore the verified pre-migration backup.

No deployment, live payment, card charge, ACH debit, refund, communication, or
financial-record mutation is authorized by this handoff.
