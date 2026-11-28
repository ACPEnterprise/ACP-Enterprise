# Provider-hosted merchant processing — Square reference adapter

## Decision and boundary

TwelveHats retains a provider-independent Payments domain and admits Square as
the first hosted-checkout adapter. Square Checkout owns card/debit-card and ACH
payment-instrument collection. TwelveHats receives only opaque checkout, order,
payment, refund, payout, and dispute identities plus allowlisted financial
evidence. PAN, CVV, raw bank-account data, unrestricted provider payloads, API
tokens, and webhook signing keys are prohibited from application storage,
events, logs, Git, and client responses.

The adapter uses the provider's hosted payment-link API. Desktop and mobile
clients open the provider HTTPS URL; neither client embeds or proxies payment
fields. The backend derives Company, Branch, Customer, Invoice, amount, and
currency from authenticated authority. A technician device supplies only its
assigned Job identity, allowed payment methods, and an idempotency key.

This candidate does not activate a merchant, contact Square, move money, or
deploy. All qualification uses synthetic provider responses and disposable
PostgreSQL data.

## Runtime controls

- `PaymentProvider` and `HostedCheckoutProvider` remain the application
  contracts. A second provider can be added without changing Invoice,
  Accounting, Banking, Luminary, or Beacon authority.
- One active merchant binding is permitted per Company. The binding holds only
  provider, environment, merchant/location IDs, payment-method policy, exact
  webhook URL, and opaque secret references.
- API and webhook secrets live under an absolute protected runtime root with
  `0700` directory and `0600` atomic files. References are deterministically
  Company- and environment-scoped.
- Production merchant credentials cannot be resolved outside the production
  application environment. Merchant payments also require an explicit runtime
  enable flag and HTTPS application origin.
- Merchant activation requires `COMPANY_PAYMENT_FINANCE_APPROVE`; collection,
  refunds, deposit preparation, and reconciliation retain separate permissions.
- Every checkout/refund uses a stable provider idempotency key. Reuse with
  different economic input is rejected. Timeouts and nonterminal provider
  results enter reconciliation and are never reported as success.
- Square webhook signatures are verified with constant-time HMAC-SHA256 over
  the registered notification URL plus exact raw request bytes before parsing
  or mutation. Company and merchant identity, event type, event identity, and
  bounded evidence are revalidated. Exact replay is a no-op; contradiction
  opens reconciliation evidence.
- After signature and merchant verification, a company-scoped routing index
  containing only provider reference, provider/merchant identity, and Branch
  UUID selects one exact Branch. Economic checkout, Invoice, Customer, amount,
  receipt, and refund data remain behind forced Branch RLS; the webhook never
  enumerates all Company Branches.

## Economic flows

1. A hosted checkout is limited to the current Invoice open balance. Partial
   payments and deposits are permitted; overcollection is rejected.
2. Only a verified `COMPLETED` payment webhook creates a Payment Receipt and
   Invoice payment fact. Pending ACH is not cash and creates no receipt.
3. Authorized refunds use the original opaque provider payment ID and never
   the payment instrument. Pending/unknown outcomes require reconciliation.
4. Operational deposits group immutable receipts without claiming bank
   settlement.
5. Payout evidence retains gross payments, refunds, disputes, processing fees,
   adjustments, net payout, provider payout ID, and source digest. A variance
   is accepted only as `reconciliation_required`; it cannot be forced to pass.
6. Chargeback webhooks open a provider-evidence reconciliation item. An
   authorized reconciler binds that evidence to the exact receipt using an
   expected version before its available balance changes.
7. Payment receipts, refunds, deposits, settlements, disputes, and posting
   receipts remain the source facts consumed by Invoice/AR, Accounting,
   Banking, technician-commission policy, Luminary, and Beacon. No consumer may
   infer settlement or commission eligibility from checkout creation alone.

Technician commissions remain policy-gated. A verified Payment Receipt can be
an input only after the owner approves commission basis, timing, exclusions,
refund/chargeback reversals, and employee attribution. This candidate does not
invent those financial policies.

## Owner and merchant-account authorization requirements

The following evidence is required before sandbox activation:

1. An owner-controlled Square developer application and All County seller
   sandbox account, with the legal business and authorized representative
   verified by Square.
2. The exact Square merchant ID and location ID for the intended All County
   tenant. These are non-secret metadata but must be supplied through the
   Finance-approved merchant-configuration workflow.
3. A sandbox access token delivered as a `0600` local input file through
   approved credential custody. It must never be pasted into chat, a command
   argument, logs, `.env`, or Git.
4. A webhook subscription for the exact server-generated notification URL and
   these events: `payment.created`, `payment.updated`, `refund.created`,
   `refund.updated`, `payout.sent`, `payout.paid`, `payout.failed`,
   `dispute.created`, and `dispute.state.updated`. Its signature key follows the
   same protected-file custody rule.
5. OAuth approval, for a tenant-connected seller account, limited to
   `MERCHANT_PROFILE_READ`, `ORDERS_READ`, `ORDERS_WRITE`, `PAYMENTS_READ`,
   `PAYMENTS_WRITE`, and `PAYOUTS_READ`. These permit merchant/location
   verification, hosted payment-link creation, payment/refund evidence,
   authorized refunds, and payout/dispute reconciliation. Do not request
   customer, bank-account, stored-card, employee, or additional-recipient
   scopes. OAuth refresh-token rotation must be admitted before production; a
   static sandbox token is qualification-only.
6. Owner approval of accepted methods (card and/or eligible ACH), mobile
   collection, processor pricing, settlement bank account, payout schedule,
   refund limits/approvals, chargeback handling, processing-fee account mapping,
   and bank-clearing reconciliation policy.
7. Approved native Accounting mappings for undeposited funds or processor
   clearing, bank cash, fees, refunds, disputes, customer overpayments, and any
   commission accrual/reversal. Missing mappings remain explicit exceptions.
8. Separate sandbox Release GO followed by authenticated acceptance for hosted
   link creation, completed card, pending/completed ACH, duplicate webhook,
   partial payment, refund, payout/fees, chargeback, cross-tenant denial, and
   provider outage recovery.

Production credentials, a production seller connection, live checkout, and
real money movement require a later owner authorization and governed release.
They are not authorized by this document.

## Credential provisioning

The custody script accepts only protected input files and prints generations,
never values:

```sh
python -m scripts.provision_merchant_secrets \
  --runtime-root /protected/runtime \
  --repository-root /app \
  --environment sandbox \
  --company-id COMPANY_UUID \
  --access-token-file /protected/intake/square-access-token \
  --webhook-signature-key-file /protected/intake/square-webhook-key
```

Laptop Master must substitute the qualified tenant and protected paths through
its release manifest. Input files must be regular `0600` files outside the
repository. Rotation requires both expected generation values; stale rotation
fails closed. After custody succeeds, an authenticated Finance approver submits
the merchant/location IDs and payment-method policy. The server derives both
secret references and the exact webhook URL and activates only when protected
readback succeeds.

## Provider references

- [Square CreatePaymentLink](https://developer.squareup.com/reference/square/checkout/create-payment-link)
- [Square Checkout payment methods](https://developer.squareup.com/docs/checkout-api/optional-checkout-configurations)
- [Square webhook signature validation](https://developer.squareup.com/docs/webhooks/step3validate)
- [Square OAuth](https://developer.squareup.com/docs/oauth-api/overview)
- [Square OAuth permissions](https://developer.squareup.com/docs/oauth-api/square-permissions)
- [Square webhook event catalog](https://developer.squareup.com/docs/webhooks/v2webhook-events-tech-ref)
