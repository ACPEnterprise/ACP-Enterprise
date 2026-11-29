# PRICEBOOK.ALLCOUNTY.PROFITABILITY.INTELLIGENCE.1

Status: owner-directed architecture and deterministic synthetic demonstration
prepared; no operational price, policy, benchmark, or financial fact admitted

## Authority and owner experience

This extension is based on
`c9e446ac02fe2a67817bfdd43917c4fc0fd47946`, whose qualified application
composition baseline is `85ee928827f814f860f94b487194ba0910daf23d`.
It changes no composed application, migration, database, protected financial
record, published price, Estimate, contract, Invoice, or provider.

The initial owner experience asks two plain-language questions:

1. What annual salary do you want to earn?
2. What net operating profit margin do you want the Company to achieve after
   paying that salary?

The answers create a versioned `OwnerFinancialObjectives` proposal. They do not
become active policy until the owner approves the resulting evidence package.
The flow must show the owner salary separately from distributions and explain
that the profit target is after salary and operating expenses.

The system then retrieves available Company-scoped evidence and asks only for
facts it cannot safely derive. Every dependent calculation identifies which
source supplied labor, material, overhead, payroll burden, cash obligation,
capacity, conversion, and market evidence. Unknown, stale, conflicting, or
unapproved inputs block the affected conclusion rather than becoming zero.

Changing either owner answer creates a new objective version and recalculates
every financial requirement and draft pricing recommendation that depends on
it. It never rewrites an earlier calculation, published price, accepted
Estimate, contract, or Invoice.

## Responsibility and data contracts

The architecture extends existing Economics measurement, Luminary findings,
Beacon evidence quality, Price Book snapshots, and LIA interpretation. It does
not create a competing source of accounting or operational truth.

### `OwnerFinancialObjectives.v1` — Management to Luminary

Required fields:

- Company, optional Branch applicability, currency, effective window;
- desired annual salary and salary treatment;
- target net operating profit margin after salary;
- explicit statement that distributions are excluded;
- draft/approved/superseded state, approver and approval time; and
- version, source answers, evidence digest, and prior-version reference.

Salary burden is not silently inferred from salary. Payroll supplies verified
employer taxes, benefits, insurance, and other burden components. Existing
owner compensation must be identified in the ledger and removed from the
non-owner overhead base before the desired salary is added. This prevents
double counting.

### `FinancialEvidenceEnvelope.v1` — Economics to Luminary

Required categories are revenue, direct labor and burden, materials,
equipment, subcontractors, other direct costs, price-dependent commissions and
processing, non-owner operating overhead, marketing, debt/cash obligations,
owner salary already recorded, and distributions. Each category carries:

- measured, estimated, missing, stale, or conflicting state;
- amount, currency, unit, period, effective/as-of time, and Company/Branch;
- authoritative source identities, record counts, version, and digests;
- accounting classification and whether it is cash, expense, or both;
- allocation policy/version where allocation is required; and
- completeness, freshness, confidence, limitations, and reconciliation state.

Economics retains measurement and allocation authority. It must distinguish:

- gross profit from contribution and net operating profit;
- operating profitability from cash availability;
- salary expense from distributions;
- debt interest expense from principal cash repayment;
- direct Job costs from overhead; and
- fixed costs from price- or volume-dependent costs.

### `BenchmarkEvidenceEnvelope.v1` — Governed external evidence to Luminary

Every benchmark observation must include publisher, original source URL or
document identity, title, publication/retrieval/effective dates, edition,
methodology, sample size if disclosed, statistic/percentile, numerator,
denominator, currency/unit, trade, geography, Company-size band, service mix,
residential/commercial/new-construction scope, limitations, applicability
decision, reviewer, and content digest.

Supported metric identities include material/equipment cost, direct labor,
labor burden, COGS, gross profit, overhead, marketing, net operating profit,
productive/billable utilization, revenue per technician, and revenue per
productive labor hour. A display must preserve the source's exact definition;
similarly named ratios with different denominators cannot be combined.

Benchmarks are context, not automatic policy. No benchmark is admitted by this
plan. Planning assumptions, search snippets, promotional claims, unsupported
percentiles, and values outside their applicability scope are never represented
as verified industry norms.

### `FinancialRequirementsEnvelope.v1` — Luminary output

Luminary deterministically produces, when evidence is complete:

- required annual and monthly revenue;
- accounting break-even revenue;
- required gross profit and contribution;
- target net operating profit after owner salary;
- overhead recovery requirement;
- required productive-labor revenue and selling rates;
- a separate cash-requirement revenue scenario;
- the exact salary/burden treatment and double-count controls;
- feasibility status, warnings, and missing evidence;
- objective, financial-policy, allocation, engine, and calculation digests; and
- immutable intermediate values sufficient to replay the calculation.

Luminary calculates; it does not approve objectives or publish prices.

### `OperationalCapacityEnvelope.v1` — Beacon output

Beacon preserves measured source authority for technician count, available
working hours, productive and billable hours, efficiency, historical revenue,
revenue per technician/productive hour, qualified Estimate volume, conversion,
completed Jobs, average selling price, service mix, and current capacity.

Every metric carries period, cohort, trade/service-mix scope, Company/Branch,
completeness, freshness, confidence, source identities, and digest. Scheduled
hours are not productive hours; productive hours are not automatically
billable hours; booked, completed, invoiced, and collected revenue remain
distinct.

Beacon may calculate capacity at verified historical yield. It cannot predict
that a price change will preserve conversion without admissible response
evidence.

### `NativePricingCalculation.v1` — Pricing calculator output

The native calculator consumes approved objectives and methodology plus the
Luminary and source evidence. For each standard service or job-specific scope it
stores direct labor, materials, equipment, subcontractors, permits,
restoration, other direct costs, approved overhead/cash recovery treatment,
commission/processing, contingency, minimum Job, after-hours, discount,
rounding, negotiation, and profit rules.

The output includes minimum financially acceptable, recommended, and upper
financially supported prices; a full calculation trace; unknown/stale/conflict
findings; policy and source versions; and a digest. Financial support is not a
claim of market competitiveness.

The aggregate Company direct-cost ratio is used to calculate Company revenue
requirements. A service calculation that already contains explicit direct
labor/material/equipment costs must not subtract that aggregate ratio again.
This is a mandatory double-counting guard.

### `CommercialFeasibilityAssessment.v1` — Luminary + Beacon

The assessment compares financial requirements with verified capacity,
historical performance, market evidence, comparable scope prices, and
acceptance evidence. Its conclusion is one of:

- `supported`;
- `conditional_scenario`;
- `capacity_conflict`;
- `market_evidence_missing`;
- `commercial_conflict`; or
- `insufficient_or_conflicting_evidence`.

It reports the gap and alternatives without automatically selecting higher
prices. Claims about comparable companies require an applicable admitted
benchmark. Otherwise the output is explicitly conditional.

### `LiaPricingAssessment.v1` — LIA interpretation

LIA explains the envelopes in owner-friendly language, asks for missing Job
facts, presents approved alternatives, and identifies management decisions.
It preserves exact calculation and evidence digests. `mutation_authority` is
always `none`; LIA cannot change policies, published prices, compensation,
signed Estimates, contracts, or Invoices.

## Methodology classifications

Every calculation identifies exactly one methodology class:

**A — Verified historical methodology.** Raw source formulas and approved test
vectors prove the calculation. The recovered break-even and flat-rate workbook
formulas now qualify for this class for the specifically implemented dependency
chains documented in `PRICEBOOK.ALLCOUNTY.WORKBOOK.FORMULA.RECOVERY.1.md`.

**B — Reconstructed methodology requiring validation.** Build 1's preserved
projection and deterministic builder reproduce 208 formula candidates, 10
overrides, named settings, labor assumptions, minimum Job, tiered markup,
discounts, after-hours multiplier, and workbook rounding. This is verified
historical evidence but not raw-cell formula equivalence.

**C — Newly designed and management-approved methodology.** A mathematically
sound native strategy may proceed without the original bytes when it has clear
definitions, no double counting, deterministic test vectors, complete evidence,
management approval, versioning, and an explicit statement that it is not Excel
equivalence. Class C never rewrites A or B history.

## Deterministic financial relationships

The engine uses decimal arithmetic and versioned policies. A candidate Class C
relationship, requiring management approval, is:

```text
owner_salary_cost = desired_salary + verified_salary_burden
fixed_operating_requirement = non_owner_overhead + owner_salary_cost
contribution_ratio = 1 - direct_cost_ratio - price_dependent_cost_ratio
break_even_revenue = fixed_operating_requirement / contribution_ratio
required_revenue = fixed_operating_requirement /
                   (contribution_ratio - target_net_operating_margin)
```

Non-operating cash obligations are calculated separately. They do not become
accounting expenses merely because they consume cash. The calculation must
explain whether target profit is available for debt principal, capital needs,
or reserves and must not count the same cash requirement twice.

Service calculations use explicit Job/service direct costs and approved
allocation policy. They do not reapply the aggregate direct-cost ratio. Costs
that vary with selling price, such as processing and some commissions, are
solved inside the denominator rather than added again after margin.

Revenue shortfall and capacity pressure may change the alternatives presented;
they can never lower an approved financial floor or substitute for a missing
cost.

## Deterministic objective demonstration

`scripts/pricing_objective_scenarios.py` and
`docs/quality/om1b-owner-objective-pricing-scenarios-20261129.json` provide a
side-effect-free synthetic demonstration. The inputs are not All County facts,
industry norms, or active policy. Only the two owner answers change:

| Output | Salary `$100,000`, net margin `10%` | Salary `$240,000`, net margin `20%` |
|---|---:|---:|
| Required annual revenue | `$1,420,000` | `$2,160,000` |
| Required monthly revenue | `$118,333.33` | `$180,000` |
| Required cash revenue scenario | `$1,620,000` | `$2,410,000` |
| Required revenue/productive hour | `$177.50` | `$270.00` |
| Capacity at unchanged historical yield | `$1,700,000` | `$1,700,000` |
| Capacity gap | `-$280,000` | `$460,000` |
| Synthetic service financial minimum | `$502.63` | `$543.16` |
| Synthetic service recommendation | `$561.76` | `$688.00` |
| Synthetic service upper financial support | `$589.85` | `$722.40` |
| Disposition | Plausible; market review still required | Capacity conflict; alternatives required |

The higher objective cannot be presented as achievable through pricing alone.
There is no admitted market evidence or customer-response model in the vector.
The constructive response is to quantify the gap and compare selective pricing,
overhead/material reduction, productivity, conversion, service mix, staffing,
capacity, and revised objectives.

## Price sensitivity and conversion

The system never invents acceptance probability. Given verified baseline quote
volume, acceptance, price, and variable contribution cost, it can calculate the
acceptance thresholds for a proposed price:

```text
revenue-preserving acceptance = baseline acceptance * baseline price /
                                proposed price
contribution-preserving acceptance =
    baseline acceptance * (baseline price - baseline variable cost) /
    (proposed price - proposed variable cost)
```

The synthetic vector uses 100 qualified Estimates, baseline price `$500`,
baseline acceptance `60%`, proposed price `$600`, and variable cost `$250`.
The revenue-preserving threshold is `50%`; the contribution-preserving threshold
is `42.8571%`. Conservative `40%`, expected-input `50%`, and favorable `60%`
cases are explicit scenario inputs—not predictions.

Production sensitivity requires comparable scope, stable qualification rules,
sufficient sample size, effective-date alignment, and separation of service
mix, technician, lead source, geography, seasonality, and discount changes.
Sparse evidence produces thresholds and limitations, not a fitted probability.

## Management alternatives

When capacity or market evidence conflicts with the objectives, the assessment
evaluates versioned scenarios for selective price increases or reductions,
overhead reduction, material/vendor improvement, productivity, conversion,
higher-contribution service mix, staffing, additional productive capacity, and
revised objectives. Each alternative shows financial, cash, capacity, customer,
and evidence consequences. No alternative is automatically approved.

Good/Better/Best remains scope- and value-based. Each option has its own direct
costs, customer benefit, eligibility conditions, price calculation, and
profitability evidence. Arbitrary price multipliers are not valid options.

## Continuous reassessment

New owner objectives, material/supplier costs, Payroll burden, overhead,
productive capacity, workforce, debt, conversion, or verified outcome evidence
create a new immutable assessment. Completed Job learning compares estimated
and actual labor, materials, equipment, commissions, callbacks, collections,
and realized contribution/profit.

The system may recommend a new policy or price proposal. Management must approve
and separately publish it. Prior calculations, decisions, signed Estimates,
contracts, and Invoices remain immutable.

## Original-source recovery and distinct Numbers revision

Two formula-bearing sources are now present under `~/Desktop/ACPL docs` and
were inspected read-only. They were not copied into Git:

| Registered filename | Bytes | SHA-256 | Last modification |
|---|---:|---|---|
| `All_County_Break_Even_Calculator.xlsx` | 25,930 | `1ea3d5dcb27ca6d6347d1d9db9246309b917ed7d66af0ddcdeaed6e9dfdca090` | 2026-05-02 15:52:39 -0400 |
| `All_County_Flat_Rate_Price_Book.xlsx` | 71,150 | `8dd5afbfba930cc88d32cc6ff7fd3e25525215593b2003c1471f8e6e0759cb45` | 2026-05-02 16:43:22 -0400 |
| `All_County_Parts_Markup_Schedule.xlsx` | 26,250 | `b4a838b4c490f5da6526549544acf76c3db9c5dbea9900e4a8df4a3a48327d71` | Unknown; not inferred from ingestion time |
| `pricebook_materials_template.numbers` | 287,208 | `487afcbbce7584471c691507616c2f87464ee2959105b1b03bfe41eee03e92a9` | Unknown; not inferred from ingestion time |

Formula text, names, dependencies, inputs, settings, the 12-tier markup table,
16 category sheets, Quick Reference, All Items, and Quote Builder are now
inventoried. The flat-rate workbook does not contain cached formula results.
Still missing are independently verified current inputs for burden, capacity,
overhead, cash, commission, processing, contingency, tax treatment, and cited
industry benchmarks. Those values remain unknown rather than zero.

The distinct Desktop file
`pricebook_materials_template_hughes supply.numbers` is 288,499 bytes with
SHA-256 `0b6914647b7787085e6c598e101f92bf435d0764506382f034e3e58e12ff2487`.
Its current filesystem modification time is `2026-10-02T08:14:52-04:00`.
A fresh read-only parse using the repository-pinned `numbers-parser==4.16.3`
confirmed 361 rows, 360 unique identities, and the exact duplicate part number
`828627` at rows 43 and 64. Its normalized material business projection matches
the preserved canonical projection. This makes it useful corroborating source
evidence, but its different package digest means it is a separate source
revision. Vendor identity and effective cost dates remain unresolved.

## Implementation sequence

1. **Owner objectives and evidence readiness.** Add draft/version/approval
   contracts and read-only source adapters; do not calculate when classification
   or completeness is unresolved.
2. **Benchmark registry.** Implement source custody, applicability review,
   immutable metric definitions, expiration, and role-based access before any
   benchmark appears in recommendations.
3. **Luminary financial requirements.** Extend deterministic Economics outputs
   with salary, objective, break-even, contribution, cash, and replay traces.
4. **Beacon capacity.** Admit productive/billable capacity, yield, Estimate,
   conversion, and service-mix evidence with quality and cohort rules.
5. **Native calculator.** Implement approved Class B/C methods, source-bound
   assemblies, double-count guards, price bands, and immutable runs.
6. **Feasibility and sensitivity.** Add thresholds first; fit empirical response
   only after sample/readiness gates pass.
7. **LIA owner experience.** Present plain-language findings, conditional
   scenarios, questions, alternatives, and approval boundaries.
8. **Price Book and Estimate composition.** Create draft proposals and immutable
   snapshots; activation remains a separate management permission.
9. **Continuous outcome review.** Admit verified actuals and propose, never
   auto-apply, policy or price revisions.

Persistence work starts only from Laptop Master's then-current integration SHA
and sole Alembic head. It must reuse existing Company/Branch authorization,
forced RLS, Economics, Beacon quality, Price Book revision, Estimate snapshot,
and audit patterns.

## Acceptance tests

- Only the two owner answers change while all source digests remain constant;
  required revenue, productive-hour requirement, and every dependent draft
  price band change deterministically.
- Salary already embedded in overhead, distributions treated as salary, missing
  burden, missing cost, conflicting period, stale source, and incompatible
  units all fail closed.
- Accounting profit, contribution, overhead recovery, and cash requirements
  reconcile independently with no duplicate component lineage.
- Benchmark provenance, definitions, applicability, expiry, and tenant scope are
  enforced; no benchmark default exists.
- Capacity gaps and infeasible objective/rate combinations produce constructive
  alternatives, not automatic increases or fabricated customer response.
- Sensitivity thresholds replay exactly; scenario cases are labeled inputs and
  empirical models require sufficient verified outcomes.
- Flat-rate, residential, commercial, new-construction, sewer, labor, material,
  equipment, minimum Job, after-hours, discount, negotiation, and legitimate
  option vectors cover every approved methodology.
- Published Price Book revisions and accepted Estimate/Invoice snapshots remain
  unchanged after objectives, costs, policies, or models change.
- Cross-Company reads, writes, benchmark leakage, model-training leakage, and
  logs containing proprietary pricing are denied and tested under forced RLS.
- Fresh and hosted-schema migrations, one Alembic head, downgrade/re-upgrade,
  drift, stale-write, idempotency, audit, API, browser, and independent owner
  acceptance all pass before any protected activation claim.

## Current acceptance state

The architecture contracts and synthetic deterministic vectors are technically
qualified only. No real All County objectives, financial envelope, capacity
envelope, industry benchmark, market-response model, or new selling price has
been admitted. Operational pricing acceptance and protected activation remain
false.
