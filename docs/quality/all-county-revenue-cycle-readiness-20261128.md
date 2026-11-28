# All County revenue-cycle completion handoff — 2026-11-28

## Decision

`INTERNALLY_RESOLVABLE_REVENUE_CYCLE=PASS`

`LIVE_REVENUE_CYCLE_OPERATIONAL_ACCEPTANCE=FAIL`

The application-owned revenue-cycle work is complete and qualified for Laptop
Master integration. Live acceptance remains false because no merchant account,
processor credentials, real All County commercial/tax policies, or external
customer-delivery policy was authorized. The application fails closed at those
boundaries; this handoff neither charges money nor invents financial policy.

## Authority and lineage

- Preserved qualified parent: `8c620d396f2ffa7fa630c5eecc6de78cfdfd7903`.
- Exact application candidate: `1f0eba92f2b1dcb1ad96ddcb488311c74427614b`.
- Isolated branch: `work/om1a-revenue-cycle-completion-17`.
- New schema head: `z5b7d9f1h3j6`, descending from `y4z6b8d0f2h5`.
- All acceptance data was synthetic and disposable.
- No hosted deployment, QuickBooks/HCP write, processor call, customer
  communication, bank/card/ACH operation, or protected financial mutation was
  performed.

## Completed application authority

The candidate provides:

1. Estimate creation and revision from immutable Price Book snapshots,
   including customer option sets, service/material cost inputs, flat-rate
   prices, discounts, governed tax classification, and customer-facing terms.
2. Explicit typed-signature approval evidence bound to the Estimate revision,
   signer, time, method, consent text, and immutable SHA-256 digest. Unsigned
   legacy operator decisions remain distinguishable.
3. Estimate-to-Job and Estimate-to-Invoice lineage without re-entry or duplicate
   conversion.
4. Direct Invoice creation without an Estimate or Job, using tenant-validated
   Customer, Location, Branch, and optional Job authority.
5. Custom service, material, and other direct-Invoice lines with explicit
   flat-rate or custom pricing. Estimate lines continue to require governed
   Price Book snapshots; operators may create governed custom services there
   instead of bypassing pricing and tax controls.
6. Residential service, commercial service, and new-construction workflow
   classifications.
7. Standard, deposit, progress, final, and change-order billing. Change orders
   require a parent Invoice. Progress/final/change-order sequences require a
   contract reference and reject duplicate sequence numbers.
8. Due-on-receipt, Net 15/30/45/60, and explicit custom payment terms. Standard
   terms reject contradictory due dates.
9. Partial and multiple manual payment evidence, printable digest-bound customer
   receipts, deposits, payment applications, credits, write-offs, voids, and
   provider-governed refund workflows. Manual evidence never claims settlement.
10. Professional printable Estimate, Invoice, and receipt views with immutable
    evidence digests and preserved 2-pixel red work-card borders.
11. Balanced accounting posting previews with visible unmapped account-role
    exceptions. Preview endpoints explicitly state that no journal was posted.
12. Customer balance, receivables, payment history, and fresh-session readback,
    while retaining the distinction between native transactions and historical
    HCP/QBO evidence.

Tax is never accepted as an arbitrary client-supplied rate. A direct Invoice
may reference only an active tenant-scoped tax classification, and the backend
must resolve exactly one effective governed operational tax policy or fail
closed.

## Payment processor disposition

The existing architecture is provider-neutral and already separates Payment
Intent, Receipt, Application, Refund, Deposit, Settlement, fee, dispute, and
reconciliation evidence. `ExistingProcessorAdapter` intentionally rejects live
collection, refund, and lookup until an admitted provider is configured; tests
use `DeterministicFakeProvider` only.

The smallest supported merchant strategy is to admit one adapter behind the
existing `PaymentProvider` contract for the owner-selected processor, using
provider-hosted checkout/payment links or browser tokenization, opaque provider
identifiers, signed webhooks, and the existing idempotency and reconciliation
controls. TwelveHats must not receive PAN/CVV. A processor brand is not selected
by this engineering handoff.

## Qualification evidence

- Ruff: PASS, zero findings across backend.
- Ruff format: PASS, 1,661 backend files checked.
- MyPy: PASS, zero findings across the 19 changed backend modules/tests.
- Focused backend revenue-cycle suite: 19 passed, zero failed. Ten existing
  SQLAlchemy fixture-cleanup warnings are non-failing.
- Migration lifecycle: fresh PostgreSQL 16 upgrade to `z5b7d9f1h3j6`, one head,
  no generated schema drift. Downgrade fails closed around direct-Invoice and
  signed-decision evidence.
- Frontend lint: PASS.
- Frontend tests: 173 files, 807 passed, zero failed. The seven stale QBO report
  mock failures from the preserved baseline are corrected without changing QBO
  production behavior.
- Frontend production build: PASS on pinned Node 24.22.3.
- Frontend dependency audit: zero vulnerabilities.
- Assembled application: PASS using PostgreSQL 16 and Redis 7, including the
  authenticated revenue API workflow, fresh-session persistence, restricted
  runtime database identity, positive authorization, negative authorization,
  and cross-tenant denial.
- Authenticated browser: 4/4 responsive checkpoints passed for Estimate,
  Invoice/payment history, direct Invoice/document/posting preview, and mobile
  Revenue Cycle.
- Browser receipt SHA-256:
  `20f4f37e29001c7d74d4c664876a9fb81a88acbcc0ca34d43a552515efa7b3e8`.
- Backup and isolated restore: PASS across 429 public tables.

## Integration and rollback

Laptop Master should integrate this branch as a reviewed non-protected handoff,
reconcile `z5b7d9f1h3j6` with the then-current migration graph, and rerun:

```sh
REVENUE_CYCLE_ACCEPTANCE=true ./scripts/qualify-application-integration.sh
```

Deploy application code only after the normal backup and migration gates. For
rollback, restore the prior application first. Migration downgrade is permitted
only when no direct Invoice or signed Estimate decision uses the new columns;
otherwise it must remain blocked and use the candidate-bound database backup.
This packet grants no deployment authority.

## Genuine external decisions and authorizations

1. Owner selection/contracting of the merchant processor and merchant account,
   plus test-mode credential and webhook custody.
2. Approval of live card, ACH, payment-link, refund, fee, payout, dispute,
   settlement, and reconciliation policies.
3. Approval of All County prices, tax jurisdictions/rates, discounts, commercial
   terms, deposit/progress schedules, credit/refund policy, and native/QBO
   account-role mappings.
4. Selection and legal approval of the customer communication and electronic
   signature delivery mechanism.

Until those actions occur, synthetic and manual evidence paths are usable for
qualification, but live money movement and customer communication remain
blocked by design.
