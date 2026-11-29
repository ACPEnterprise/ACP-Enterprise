# OM1-A revenue cycle and Swipe-Pay readiness handoff

## Immutable implementation

- Branch: `work/om1a-revenue-cycle-swipepay-readiness-19`
- Provider-neutral implementation: `af0d3b8c19b4742ace700e78876d33f24bb17a18`
- Preserved qualified merchant candidate: `2d7a3e05d595886943e6b56cd9f71c91c3a9525d`
- Schema head on this branch: `a6c8e0g2i4k7`
- Deployment performed: no
- External provider contact or financial mutation: none

The successor preserves the qualified estimate, direct-Invoice, deposit,
partial-payment, receipt, refund, settlement, Accounting-preview, Mobile, and
document workflows from the parent candidate. Square remains a reference
adapter only. No Square account is an integration prerequisite.

## Added bounded implementation

- An immutable provider-adapter registry now owns credential interpretation,
  hosted-checkout construction, webhook headers, and webhook verification.
- Secret references are exact to environment, provider, and Company. A
  configuration cannot read another Company's credential by sharing a prefix.
- Production OAuth material is fail-closed on credential type, token type,
  expiry, required scope, and exact merchant-account binding.
- Expiring access tokens use protected compare-and-swap refresh. Concurrent
  rotation accepts only a newly valid, correctly scoped winner.
- Webhook-key rotation retains one bounded previous key and reports the matched
  key version. Replay identity remains economic-evidence based, so a legitimate
  key rotation does not turn an exact replay into a contradiction.
- Provision and revoke tools accept protected files only, reject links,
  non-owner files, permissive modes, multiple hard links, and oversized input,
  and never print secret material. Revocation removes webhook authority first
  so partial revocation fails closed.
- Webhook request bodies are limited to one MiB before verification.
- Provider money payloads reject missing event identity, non-positive amounts,
  malformed currency, naive timestamps, and payment/order lineage mismatch.

Swipe-Pay is deliberately **not** registered as an executable adapter. The
admission contract is
`docs/integration/swipe-pay-provider-admission.v1.json`. It lists the official
documentation, identity, OAuth, hosted-payment, PCI, webhook, idempotency, and
state-machine evidence required before an adapter can be implemented without
guessing provider behavior. No Swipe-Pay credential or owner action is needed
until that authoritative material is available.

## Qualification evidence

- Fresh local PostgreSQL database migrated from empty to single head
  `a6c8e0g2i4k7`: PASS.
- Complete estimate, Invoice, payment, and Price Book suites: `149 passed`.
- Focused provider adapter, OAuth lifecycle, custody, and runtime suites:
  `10 passed` after the final hardening change.
- Repository Ruff: PASS, zero findings.
- Repository Ruff format: PASS, `1673 files already formatted` before the
  documentation-only handoff.
- Full backend MyPy: PASS, zero findings across `1046` source files.
- Both machine-readable acceptance documents parse as valid JSON.
- The prior three local database failures were reproduced only against a stale
  qualification database falsely stamped at head while lacking the
  `a6c8e0g2i4k7` provider-routing table and constraint update. The same tests
  passed `27/27` on the fresh migrated database.

Qualification was isolated and synthetic. No protected browser acceptance,
provider sandbox execution, external payment, accounting posting, customer
communication, deployment, or protected-database mutation occurred.

## Required composition with OM1-B

Laptop Master must compose the authoritative Price Book work rather than
duplicating it:

- Price Book foundation: `6bc06386e824cbbd46661a6267dea9f9a21d1661`
- Latest Price Book/LIA successor: `381d9c1f09b8058db63682bceeb636af53c70df8`
- Remote branch: `origin/work/om1b-authoritative-pricebook-lia-20261128`

The Price Book successor has migration `z5a7c9e1g3i6`, a sibling of this
candidate's revenue/merchant chain ending in `a6c8e0g2i4k7`. Laptop Master must
create and qualify one explicit Alembic merge revision with parents
`(a6c8e0g2i4k7, z5a7c9e1g3i6)`. Preserve the immutable estimate line snapshots
and active Price Book revision identifiers already consumed by the revenue
cycle. The current LIA contract is advisory foundation only; it is not authority
to invent estimate language, activate draft prices, or change a frozen quote.

## Required composition with OM2-B

The current payroll/commission baseline is
`fb24a9e56ee2689441cb46c49da2813e7509ba16` on
`origin/work/om2b-all-county-payroll-cycle-02`. Its existing calculation,
contract, model, and focused-test content is already byte-identical in the
preserved merchant parent for the reviewed interfaces.

Do not manufacture commission earnings from a payment receipt. No approved
payment-to-job-to-employee attribution, basis, split, timing, refund, or
chargeback reversal policy exists. The future boundary is an independently
approved adapter that emits immutable `ApprovedAdditionalEarning` evidence and
supersession evidence; it is not part of merchant capture authority.

## Protected acceptance and integration

1. Integrate this exact handoff without modifying protected authority directly.
2. Compose the two reviewed Price Book commits and add the explicit migration
   merge; retain both sides of any real-browser workflow conflict.
3. Run the full integrated backend, frontend, Mobile, migration, drift, RLS,
   backup/restore, and immutable-artifact qualification.
4. Execute the residential, commercial, and new-construction scenarios in
   `docs/quality/om1a-revenue-cycle-operational-acceptance-scenarios.v1.json`
   with disposable identities and synthetic money. Require authenticated
   browser persistence, role denial, cross-tenant denial, and restart readback.
5. Leave merchant processing disabled unless a separately admitted adapter,
   protected credentials, owner policies, sandbox authority, and Release GO are
   all present. Revenue-cycle workflows that do not require a processor remain
   available through governed manual payment evidence.
6. Roll back the application with the prior immutable artifact. Preserve the
   additive merchant evidence tables after any use. Schema downgrade to
   `z5b7d9f1h3j6` is permitted only before merchant configuration or economic
   evidence exists; otherwise restore the independently verified pre-migration
   backup.

No live payment, refund, ACH debit, accounting posting, provider write,
deployment, or customer communication is authorized by this handoff.
