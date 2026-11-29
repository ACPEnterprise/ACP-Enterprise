# PRICEBOOK.ALLCOUNTY.NATIVE.PRICING.ENGINE.1

Status: phase-one implementation complete; draft calculations only; no price activated or deployed

Owner-directed profitability, benchmarking, capacity, sensitivity, and
cross-domain data contracts extend this plan in
`PRICEBOOK.ALLCOUNTY.PROFITABILITY.INTELLIGENCE.1.md`. The extension preserves
this plan's source, activation, tenant-isolation, and formula-equivalence gates.

## Authority and baseline

This plan is prepared against the qualified revenue-cycle and Price Book
composition `85ee928827f814f860f94b487194ba0910daf23d`. It carries forward the
read-only reconciliation in `PRICEBOOK.ALLCOUNTY.PRICING.FOUNDATION.2` without
changing the composed application, its migration graph, or any Price Book row.

The owner's controlling decision is:

- HCP service names, categories, useful descriptions, and historical source
  prices are catalog and audit evidence. HCP selling prices are not controlling
  TwelveHats prices.
- The original All County calculator methodology and materials foundation are
  the initial pricing-method evidence, subject to formula recovery and explicit
  management policy approval.
- LIA may interpret deterministic calculations and recommend review. It may not
  change a published price, policy, compensation term, or contract clause.

This decision supersedes any earlier wording that described the 793-row HCP
draft as a pricing cutover authority. The 317 HCP services remain catalog
coverage; the 476 HCP materials remain source observations. Existing qualified
import, immutable snapshot, and Estimate integration behavior is preserved.

## Source recovery and formula-verification status

The machine-readable source audit is
`docs/quality/om1b-native-pricing-engine-source-audit-20261129.json`.

| Source | Registered SHA-256 | Current disposition |
|---|---|---|
| `All_County_Break_Even_Calculator.xlsx` | `1ea3d5dcb27ca6d6347d1d9db9246309b917ed7d66af0ddcdeaed6e9dfdca090` | Owner-supplied 25,930-byte source is present read-only on OM1. Its 95 formulas and three names are inventoried. |
| `All_County_Flat_Rate_Price_Book.xlsx` | `8dd5afbfba930cc88d32cc6ff7fd3e25525215593b2003c1471f8e6e0759cb45` | Owner-supplied 71,150-byte source exactly matches the registered identity. All 2,478 formulas and 25 defined-name entries are inventoried. |
| `All_County_Parts_Markup_Schedule.xlsx` | `b4a838b4c490f5da6526549544acf76c3db9c5dbea9900e4a8df4a3a48327d71` | Original bytes unavailable; twelve candidate tiers retained as owner recommendation, not active policy. |
| `pricebook_materials_template.numbers` | `487afcbbce7584471c691507616c2f87464ee2959105b1b03bfe41eee03e92a9` | Canonical bytes unavailable; 361-row/360-identity projection retained. |
| `pricebook_materials_template_hughes supply.numbers` | `0b6914647b7787085e6c598e101f92bf435d0764506382f034e3e58e12ff2487` | A distinct 288,499-byte Desktop file. Fresh read-only parsing confirms its 361-row normalized business projection matches the preserved canonical projection. Its package digest remains distinct, so it is a separate source revision rather than the canonical byte original. |
| HCP services | `8489e81c84684f49441159cbd65c191ed510cb8eb036340a07bff49027858a2c` | 317 catalog records: 282 Plumbing and 35 HVAC. Price is audit-only. |
| HCP materials | `56631fdaaefc0ec6fda17f98f8aa761dfcaeb11faf20c855d2be1e7900bd7823` | 476 material observations. Cost requires source/as-of qualification. |

Build 1 preserves 218 service candidates, including 208 mechanically derived
prices and 10 explicit overrides. Its deterministic builder currently models:

```text
selling_labor_rate = break_even_labor_rate / (1 - target_margin)
calculated = round_to_workbook_5(
    labor_hours * selling_labor_rate
    + aggregate_material_cost * tier_multiplier(aggregate_material_cost)
)
candidate = explicit_override OR max(calculated, minimum_job)
member_candidate = round_to_workbook_5(candidate * (1 - tier_discount))
after_hours_candidate = round_to_workbook_5(candidate * after_hours_multiplier)
```

That is verified against the recovered formula text and named ranges as well as
the sealed Build 1 projection. The read-only extraction and limitation register
are in `PRICEBOOK.ALLCOUNTY.WORKBOOK.FORMULA.RECOVERY.1.md`. Decimal parity is
implemented for the governing break-even dependency chain and service-row
pricing formula. Formula recovery does not turn historical prices into active
policy and does not validate uncited benchmark assumptions.

The workbook evidence also does not yet establish all inputs required by the
owner's native engine: burden composition, productive/billable capacity,
overhead allocation, equipment, subcontractors, permits, other direct costs,
commission, processing fees, cash requirements, contingency, or the exact
relationship among those values. Missing values remain `UNKNOWN`; they are
never coerced to zero.

## Catalog reconstruction contract

The native service identity is tenant-owned and independent of any provider.
HCP UUID, Build 1 service code, historical Estimate/Invoice line identity, and
future supplier identifiers bind to it through immutable source bindings.

The 218 Build 1 candidates and 317 HCP services must pass a governed semantic
crosswalk. The current exact code/name/description link count is zero, so no
automatic merge or 535-item union is allowed. Each review decision records:

- Company, reviewer, time, source identities, source digests, and rationale;
- `confirmed_same`, `confirmed_distinct`, `held_conflict`, or `unreviewed`;
- canonical service name, scope, exclusions, category, and aliases;
- whether a Build 1 labor assumption or material allowance applies;
- whether historical HCP prices are merely comparable or not comparable.

HVAC services remain preserved and inactive pending owner disposition. A
catalog decision never activates a selling price or tax classification.

Each confirmed native service may receive versioned assemblies for labor,
materials, equipment, subcontractors, permits, restoration, and other direct
costs. An assembly line requires quantity, unit, source, effective time,
completeness, and cost provenance. Aggregate workbook material allowances may
be retained for comparison but cannot masquerade as component-complete
assemblies.

## Native deterministic engine

### Tenant-owned versioned inputs

The successor implementation should add tenant-scoped, immutable records for:

1. **Pricing methodology version** — calculation strategy, currency, effective
   window, Branch applicability, state, approval, and source digests.
2. **Labor policy version** — wage/burden components, productive and billable
   capacity, unit, source, effective date, and completeness.
3. **Overhead and cash-requirement policy version** — explicit allocation bases
   so overhead, debt/cash obligations, and profit remain distinguishable.
4. **Material markup version** — ordered nonoverlapping tiers, rounding rule,
   freight/special-order treatment, and source/approval evidence.
5. **Commercial policy version** — minimum job, target contribution/profit,
   after-hours treatment, approved discounts, commissions, processing fees,
   negotiation bands, contingency, and management thresholds.
6. **Service assembly version** — source-bound quantities and cost observations
   for a native service revision.
7. **Calculation run** — immutable canonical inputs, formula/engine version,
   intermediate values, warnings, result band, digests, and actor/context.

Draft, approved, published, superseded, and rejected states are separate.
Approval of a policy does not publish a service price. Publishing a
`PriceBookPriceVersion` remains a separate permissioned action.

All tables and queries must carry `company_id`; Branch-scoped variants must use
the existing composite Company/Branch foreign-key pattern. Forced RLS and
cross-tenant negative tests are mandatory. All County values must not appear in
global defaults, demo data for other Companies, logs, or cross-tenant learning.

### Calculation order and double-counting controls

The engine must use decimal arithmetic, explicit currency/units, versioned
rounding, and a canonical serialization digest. A calculation proceeds only
when every policy-required input is verified and current:

1. Validate source identity, units, currency, effective times, Company/Branch,
   and completeness. Stop with typed missing/stale/conflicting findings.
2. Compute fully burdened labor from approved components and service labor
   quantity. Productive-capacity recovery is applied exactly once according to
   the approved labor methodology.
3. Compute raw direct materials from versioned quantities and cost
   observations. Apply either the approved tiered markup method or an approved
   contribution method—never both to the same economic requirement.
4. Add equipment, subcontractor, permit, restoration, and other direct costs
   under distinct source identities.
5. Allocate overhead and cash requirements using their approved bases. A
   direct cost cannot also enter an overhead pool for the same run.
6. Solve price-dependent commission and processing expenses within the formula
   rather than adding them twice after a margin calculation.
7. Apply the approved profitability/contribution rule and financial floor.
   Revenue pace and capacity may inform the supported recommendation band but
   may never reduce the floor.
8. Apply minimum-job, after-hours, discount, negotiation, and rounding policies
   in the approved order. The calculation trace must show the pre- and
   post-policy values.
9. Emit minimum financially acceptable, recommended, and upper supported
   prices with warnings and approval thresholds. Any `UNKNOWN` required input
   suppresses the band and falls back only to an already published price.

No specific formula beyond the sealed Build 1 candidate method is approved by
this plan. Formula choice and ordering remain management decisions until the
original workbooks and policy evidence are reviewed.

## Existing product seams to preserve

- `PriceBookServiceItem` remains the native catalog identity.
- `PriceBookPriceVersion` remains the separately approved/published commercial
  price; calculator results start as proposals, not active versions.
- `PriceBookComponent` currently supports labor, material, and other direct
  cost. The engine must not overload it with overhead, cash obligations, or
  profit; those belong in the pricing calculation snapshot/policy layer.
- `PriceBookCommercialSnapshot` and Estimate line snapshots preserve the exact
  selected published price. Later calculator or policy changes must not rewrite
  accepted Estimates or Invoices.
- The v1 LIA contract continues to interpret a Luminary pricing envelope. The
  native engine/Luminary produces the digested calculation; LIA does not
  recalculate it.
- Beacon contributes measured capacity, conversion, callbacks, cycle time, and
  outcomes only after source admission. Beacon never sets price.
- Good/Better/Best options require genuine scope/value differences and an
  independent calculation for each option; a multiplier alone is invalid.

## Implementation sequence

### Gate 0 — source and policy recovery

1. Restore read-only copies of both `.xlsx` originals and the canonical
   `.numbers` source. Verify full digest and byte size before use.
2. Extract and register every relevant workbook formula, named range, table,
   calculation setting, and cached value. Produce signed-off calculation
   vectors covering each material tier, the minimum job, every rounding edge,
   overrides, discounts, and after-hours treatment.
3. Treat a nonmatching source as a new immutable version. Never rewrite the
   registered Build 1 evidence.
4. Record management decisions for the controlling methodology and every
   financial input. Unapproved Build 1 settings remain comparison candidates.

### Increment 1 — pure calculation domain

Implement typed input/output contracts and a side-effect-free decimal engine.
It must produce a full trace and digest, fail closed on incomplete evidence,
and prove no double counting through unit/property tests. Include Build 1
compatibility mode only after Gate 0 vectors prove equivalence.

### Increment 2 — governed persistence and authorization

Add pricing-policy, source-binding, assembly, and calculation-run persistence
through a collision-free Alembic successor based on Laptop Master's then-current
sole head. Qualify fresh, hosted-schema-to-head, downgrade/re-upgrade, drift,
tenant isolation, forced RLS, stale-write, idempotency, and audit behavior.

### Increment 3 — governed catalog crosswalk

Build the review workflow for 218 Build 1 versus 317 HCP services. Admit only
reviewed native identities and versioned assemblies. Preserve every source row,
conflict, missing scope, and explicit override as evidence.

### Increment 4 — Luminary/LIA and Estimate composition

Luminary consumes approved policy and verified facts to create the existing
digested envelope. LIA interprets it, asks for missing job facts, and presents
approved scope alternatives. Estimate selection creates the existing immutable
commercial snapshot and stores the calculation/recommendation references.

### Increment 5 — outcomes and governed learning

Admit completed-job labor, material consumption, commissions, callbacks,
collections, and realized profitability only through verified source lineage.
Learning may propose assumption or policy review; management approval and a new
version are required before any published price changes.

## Qualification and acceptance

No increment is operationally accepted until all applicable checks pass:

- exact workbook formula/vector replay and deterministic digest replay;
- boundary vectors for tier thresholds, minimums, discounts, after-hours,
  rounding, price-dependent fees, and missing/stale/conflicting inputs;
- proof that direct cost, overhead, cash requirements, and profit are distinct;
- 218/317 crosswalk row accounting with no silent merge or disappearance;
- immutable historical Estimate/Invoice prices after policy and catalog change;
- Price Book, revenue-cycle, Luminary, Beacon, Workforce, Payroll, and LIA
  regression suites;
- Company/Branch authorization, forced RLS, and cross-tenant negative tests;
- fresh and hosted-schema migration qualification with a single Alembic head;
- authenticated desktop, tablet, and mobile browser acceptance using isolated
  Company data; and
- independent review that distinguishes technical qualification from owner
  approval and protected operational acceptance.

## External decisions and dependencies

Owner action is required to supply the three registered source originals or
explicitly accept a new version, approve the semantic service crosswalk,
identify current supplier-cost sources/effective dates, and approve the labor,
overhead, cash, profit, markup, minimum-job, discount, after-hours, commission,
processing, contingency, negotiation, rounding, and tax policies.

Laptop Master must name the authoritative implementation baseline and sole
Alembic head before Increment 2. Revenue-cycle composition must retain immutable
commercial snapshots. No implementation increment authorizes price activation,
hosted deployment, provider mutation, or financial-record mutation.
