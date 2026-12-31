# OM1-B Dynamic Estimate and Actual COGS Handoff — 2026-12-31

## Scope

This candidate extends the existing active-catalog pricing contract without
adding a competing database model or migration. It is draft-only and does not
activate a financial policy, publish a price, or mutate inventory.

## Shared estimate interface

`app.pricing_intelligence.estimate_contract` exposes:

- `DynamicEstimateRequest`: active `ServiceCatalogEntry`, labor selling rates,
  material references, markup policy, material overrides, service quantity,
  crew size, labor-duration multiplier, diagnostic charge, discount, and tax
  policy metadata.
- `price_dynamic_estimate(request)`: returns catalog evidence, deterministic
  `PricingLine` values, and the existing `estimates.pricing.PricingResult`.

Quantity scales labor and material requirements. Crew size and duration scale
labor only. Minimum material and service charges are represented as explicit
lines. Discounts and tax are applied exactly once by the existing Estimate
calculator; the catalog contract is called with zero discount for this adapter.
This preserves tax policy IDs/versions and prevents duplicate tax application.

The adapter rejects zero/negative quantity, crew, or duration and preserves
missing catalog costs as `incomplete`. Stable UUIDv5 line keys make repeated
calculations auditable and idempotent without persistence.

## OM1-A integration instructions

1. Import `price_dynamic_estimate` at the Estimate/LIA boundary.
2. Build `DynamicEstimateRequest` only from the active tenant catalog and an
   approved (or explicitly synthetic qualification) policy.
3. Persist the returned line amounts through the existing Price Book snapshot
   workflow. Do not persist a draft as an activated policy.
4. Keep `tax_rate_basis_points`, `tax_policy_id`, and `tax_policy_version` from
   the authorized tax policy. Do not add a second tax calculation downstream.
5. If `catalog.status == "incomplete"`, return the missing-input evidence and
   do not substitute HCP prices or zero costs.

No Alembic revision is required for this pure contract. If the authoritative
baseline adds persistence for component evidence, Master must allocate and
qualify that migration against the consolidated graph before admission.

## Operation Sunday actual-cost handoff

`app.pricing_intelligence.profitability_contract` provides a read-only
`ActualMaterialConsumption` input and `calculate_job_profitability` result.
Actual acquisition cost is intentionally separate from standard reference
cost. A missing acquisition cost yields `status="incomplete"`; it is never
treated as zero. Complete profitability requires actual material costs, actual
labor cost, and other direct cost. This contract can consume the existing
inventory material-issue / receipt evidence after authorized job completion;
it does not post issues, change quantities, or alter protected records.

## Qualification evidence

- Ten synthetic end-to-end service calculations exercised through the shared
  adapter.
- Recalculation checks covered service quantity, labor duration, crew size and
  markup policy changes.
- Discount and tax were verified through the existing Estimate calculator with
  one tax application.
- Complete and missing-cost actual-COGS cases were verified fail-closed.
- Python 3.12 smoke and `py_compile` passed. Python 3.9 cannot collect the
  repository’s existing `slots=True` dataclasses; this is an environment
  limitation, not a new failure.

## Integration status

This remains an unpublished-to-Beta candidate. Laptop Master (UUID
`01a28145-03a2-7b03-bcc9-0a8f767f5f50`) must reconcile it with the current
authoritative baseline and OM1-A’s `handoff/om1a-dynamic-estimate-qualification-df933378`
before consolidated integration. No protected acceptance is claimed.
