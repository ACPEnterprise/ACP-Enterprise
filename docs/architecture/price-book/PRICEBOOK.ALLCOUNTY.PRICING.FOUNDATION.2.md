# PRICEBOOK.ALLCOUNTY.PRICING.FOUNDATION.2

Status: source reconciliation prepared; no pricing authority activated

## Baseline and boundaries

This packet is based on Laptop Master's consolidated handoff tip
`3e7b227c6fa05792cb8ed4c535d5155a45536018`. Its frozen application/source
candidate remains `1681f5c88d01a8310d7cd1b2474efbb6f7857233` with hosted schema
`x3y5z7a9c1e4`.

The published Price Book candidate `84b34cdfe420d2c6191667ecbe905c04a5db6d85`
and revenue-cycle handoff `ac8756b7a2dc374ae30331e87aa28487260771fe`
remain unchanged. This work creates no Price Book item, selects no controlling
price, changes no policy, performs no import, and does not deploy.

The recovered 793 HCP items are catalog and source evidence. HCP selling prices
are not All County's controlling pricing authority.

## Original source recovery

The original owner directory documented by Build 1,
`~/Desktop/ACPL docs`, is not present on OM1. Spotlight, the current Downloads
directory, Development worktrees, shared temporary locations, and Git object
history contain no byte copy of the three primary source packages below. Git
correctly contains only their deterministic projections and custody metadata.

| Required original | Bytes | Registered SHA-256 | Current state |
|---|---:|---|---|
| `All_County_Flat_Rate_Price_Book.xlsx` | 71,150 | `8dd5afbfba930cc88d32cc6ff7fd3e25525215593b2003c1471f8e6e0759cb45` | Original absent; complete Build 1 projection preserved. |
| `All_County_Parts_Markup_Schedule.xlsx` | 26,250 | `b4a838b4c490f5da6526549544acf76c3db9c5dbea9900e4a8df4a3a48327d71` | Original absent; 12-tier candidate schedule preserved. |
| `pricebook_materials_template.numbers` | 287,208 | `487afcbbce7584471c691507616c2f87464ee2959105b1b03bfe41eee03e92a9` | Canonical original absent; 361-row projection preserved. |

A formerly observed Downloads representation,
`pricebook_materials_template (1).numbers`, had SHA-256
`c9707e9abfc40a46be2ab0d234d7149857b5e7d9605a6aa747e152bb094c0712`
and was mechanically equivalent to the canonical Numbers projection. It is also
absent now and must not be substituted for canonical Build 1 byte authority.

One later operational document states a conflicting canonical Numbers digest
beginning `487afc22…`. The Build 1 registration, canonical replay packet,
material-provenance packet, and migration-reconciliation packet independently
agree on `487afcbb…`. The conflict is recorded rather than silently corrected;
re-supplying the owner original permits direct resolution.

Owner assistance is required to restore read-only copies of the three primary
files. A restored file is accepted as the original only when its full SHA-256
and byte size match the registration above. A nonmatching file becomes a new
versioned source and never rewrites Build 1 history.

## Build 1 policy classification

The committed Build 1 packet at SHA-256
`09b9b3f132b38c5882ea2b338860f68df5fe6efaec8ec8f69a9853ab2ccac08c`
preserves 218 services across 16 categories, 208 formula-derived prices, 10
explicit workbook overrides, 218 configured labor estimates, and 361 material
rows representing 360 source identities.

These values are source-authentic candidates, not activated Company policy:

| Evidence | Preserved value/state | Authority disposition |
|---|---|---|
| Workbook explicit prices | 10 overrides | Explicit owner-supplied workbook evidence; separately approve before publication. |
| Workbook formula prices | 208 candidates | Mechanically reproducible, but controlling inputs remain owner-review required. |
| Break-even labor rate | `$233.12` | Workbook assumption; not verified actual labor burden. |
| Selling labor rate | `$333.03` | Candidate formula input; not active policy. |
| Target margin | `30%` | Candidate target; management approval required. |
| Minimum job | `$129.00` | Candidate floor; management approval required. |
| Rounding | next workbook five-dollar increment | Candidate method; management approval required. |
| Member discounts | Essential `10%`, Plus `15%`, Premier `20%` | Workbook/customer-facing evidence; reconcile with Service Agreements and approve. |
| After-hours multiplier | `1.5` | Candidate policy; management approval required. |
| Material markup | 12 tiers | Owner recommendation, not approved cost or selling-price policy. |
| Configured labor hours | 218 estimates; 10 zero-hour rows | Estimating assumptions, never actual Job duration or Payroll evidence. |
| Aggregate material allowances | 194 services; 24 without component cost | Incomplete planning evidence, not component-level or current supplier authority. |

No tax classification, membership term, material mapping, pricing policy, or
activation was approved by the prior engineering qualification. `OWNER_SOURCE`
describes provenance; it does not mean `OWNER_APPROVED_ACTIVE_POLICY`.

## HCP reconciliation

The deterministic report is
`docs/quality/om1b-pricing-foundation-reconciliation-20261129.json`. It was
created by `scripts/pricebook_foundation_reconcile.py` from the sealed Build 1
packet and the three owner-downloaded HCP exports.

### Services

- Build 1: 218 service candidates.
- HCP: 317 service records, including 282 Plumbing and 35 HVAC records.
- Exact unique code or normalized name/description review links: **0**.
- Disposition: all 218 Build 1 services and all 317 HCP services require a
  governed semantic crosswalk. They must not be loaded as 535 automatically
  distinct services, nor merged by fuzzy/name-only inference.
- Because there is no exact identity link, no service selling-price conflict is
  asserted yet. Conflict calculations require an owner-approved item crosswalk.

### Materials

- Build 1: 361 rows / 360 unique source identities.
- HCP: 476 material records.
- Exact part-number plus normalized-description review links: 361 Build 1 rows
  to 360 HCP materials.
- The duplicate Build 1 part number remains one held duplicate source row, not a
  second catalog identity.
- All 361 linked source costs agree to the cent. This corroborates preservation
  of the earlier material evidence; it does not establish current supplier cost.
- HCP contains 116 additional material records without an exact Build 1 link.
- Build 1 supplied no material customer selling prices. HCP material selling
  prices therefore remain noncontrolling observations, not conflict winners.

## Separate provenance authorities

| Source family | Present evidence | Admissible use | Missing gate |
|---|---|---|---|
| Original All County pricing workbook | Complete immutable Build 1 projection and custody hash; raw package absent | Primary service-pricing candidate and methodology evidence | Restore original; approve policies and item crosswalks |
| Original materials list | Complete 361-row projection and custody hash; raw package absent | Material identity/cost candidate evidence | Restore original; identify vendor, manufacturer, pack, and effective date |
| HCP Price Book | Three current local exports; 317 services and 476 materials | Catalog/reference evidence and secondary cost corroboration | Never presume daily selling-price authority; management crosswalk required |
| Historical Estimates and Invoices | Protected HCP SOURCE.4 evidence: 1,307 Estimates and 5,756 Invoices; current GET overlay reports 1,348 and 5,854 | Read-only historical offered/sold/collected evidence after exact identity and line provenance admission | Pricing-specific, PII-minimized projection not yet admitted; status is not acceptance/conversion by itself |
| Current supplier pricing | None admitted | Future vendor/version/effective-date cost authority | Owner/vendor source required; Build/HCP cost is not assumed current |
| Verified labor and Job cost | Economics contracts exist; available only for admitted Jobs | Actual labor/material/other-direct outcome evidence | Labor burden, productive-time, attribution, and allocation remain partial/policy gated |
| Luminary | Read-only economics calculations with completeness/provenance | Deterministic break-even and financial-floor inputs when complete | Approved burden, overhead, debt/cash policy, and complete current facts |
| Beacon | Operational condition/readiness intelligence | Capacity, callbacks, cycle time, and outcome context | Beacon does not set price and cannot substitute missing financial evidence |

Every observation must retain Company, source family, source identity, source
version/as-of, digest, units/currency, completeness, and admission status. A
derived recommendation never replaces its source observations.

## Governed successor architecture

The next implementation should extend the existing tenant-scoped Price Book,
Economics, Luminary, and Beacon contracts without changing the current
operational integration candidate.

1. **Pricing foundation version.** A Company-owned immutable version binds
   approved methodology, effective period, Branch applicability, currency,
   status, reviewer, and source registrations. Draft, approved, published, and
   superseded are separate states.
2. **Catalog source bindings.** A native item can have multiple immutable source
   bindings. Candidate links carry `unreviewed`, `confirmed_same`,
   `confirmed_distinct`, or `held_conflict`; no source overwrites another.
3. **Cost observations.** Labor, material, equipment, subcontractor, permit,
   restoration, commission, processing, complexity/contingency, and callback
   observations retain source, as-of, completeness, and confidence. Missing is
   `UNKNOWN`, never numeric zero.
4. **Approved policy inputs.** Financial floors, target contribution, rounding,
   discounts, after-hours treatment, markup, negotiation bands, and approval
   thresholds are versioned management policy. Luminary calculates from them;
   it does not approve them.
5. **LIA recommendation snapshot.** Each minimum/recommended/upper result stores
   exact inputs, formulas, source digests, missing-data warnings, policy version,
   Job context, capacity context, and approval requirement. Revenue pace cannot
   lower the approved floor.
6. **Commercial snapshot boundary.** An Estimate retains the selected Price
   Book revision and recommendation snapshot. Later policy, supplier, or Price
   Book changes cannot rewrite an accepted Estimate or Invoice.
7. **Outcome learning.** Presented/accepted/rejected Estimates, completed labor,
   material consumption, commissions, callbacks, collections, and realized
   profitability become separately admitted outcomes. Models may recommend a
   policy review; only management may change policy or publish prices.
8. **Good/Better/Best.** Options require documented scope and customer-value
   differences plus independently calculated economics. A price multiplier
   alone cannot create an option.

All persistence and reads must be Company-scoped and protected by existing
tenant authorization/RLS patterns. All County policy and financial values must
never enter global defaults, demo fixtures for other tenants, cross-tenant
analytics, logs, or recommendation payloads visible outside All County.

## Next bounded work

No application implementation should begin until Laptop Master confirms the
successor baseline and the originals are restored or explicitly accepted as an
external source gate. The safe next steps are:

1. Restore and hash the three original files without modifying them.
2. Produce an owner-reviewed service crosswalk between the 218 Build 1 and 317
   HCP services, preserving confirmed-same and confirmed-distinct decisions.
3. Admit a PII-minimized historical Estimate/Invoice pricing projection through
   existing protected HCP identity lineage.
4. Obtain current supplier cost evidence and approved labor/burden policy.
5. Record management decisions for controlling methodology before implementing
   tenant pricing-foundation persistence or LIA recommendation authority.

Until those gates close, the existing Price Book remains technically qualified
but has no final All County pricing-authority claim.
