# OM1-B Price Book operational acceptance handoff

Date: 2026-11-29  
Branch: `work/om1b-authoritative-pricebook-lia-20261128`  
Published source baseline: `381d9c1f09b8058db63682bceeb636af53c70df8`  
Qualified code checkpoint: `2a918a3144e96da1268626ae183b299f07022782`  
Deployment: **not performed**  
Protected acceptance: **not performed**

## Outcome

The candidate preserves all 793 authoritative HCP items across 50 categories,
with exact source UUID lineage, selling prices, costs, source classifications,
and disclosed omissions. All HCP rows remain drafts. No item, price, or source
tax flag was activated.

The inherited `react-hooks/set-state-in-effect` failure in
`HistoricalCustomerSearch.tsx` is resolved without suppressing the rule. Query
changes now reset the effective page and selection through query-bound state.

The Price Book's existing `custom` pricing method is now operational for
Estimate authoring. A custom-priced item may accept a job-specific selling price
only with a paired reason and Estimate-management permission. The immutable
commercial snapshot retains the source revision price, applied custom price,
reason, quantity, extended amount, and digest. Flat-rate items reject overrides.
This does not mutate or republish the Price Book revision.

## Qualification

- Authoritative HCP, Price Book, Estimates, and LIA backend suites: **81 passed**.
- Frontend regression suite: **175 files / 817 tests passed**.
- Focused Estimate and historical-search frontend suite: **12 passed**.
- Frontend production build: **PASS**.
- Full frontend lint: **PASS**.
- Ruff and formatting: **PASS**.
- Mypy over the five affected Price Book/LIA source files: **PASS**.
- Git whitespace validation: **PASS**.
- Existing SQLAlchemy cleanup noise: **27 warnings**; no functional failure.

The isolated database retained the prior 50-category, 793-item, 793-price,
793-cost-component qualification. Source and financial reconciliation remain:

- services: 317; selling-price total `$266,810.93`; cost total `$106,368.81`;
- materials: 476; selling-price total `$84,343.14`; cost total `$37,160.86`;
- duplicate source UUIDs and normalized item codes: zero.

## Browser acceptance boundary

Authenticated browser acceptance remains **BLOCKED / FAIL**, not passed. System
Chrome exited before exposing a DevTools target. The cached Chromium headless
shell was denied at the macOS Mach-port rendezvous boundary. Safari WebDriver
also exited before exposing its endpoint. No sandbox was weakened and no host
registration was changed. Exact attempt evidence is in
`om1b-pricebook-browser-qualification-blocker-20261129.json`.

Laptop Reviewer must run the integrated candidate from an approved normal host
browser against an isolated authenticated qualification Company. Acceptance must
cover service and material search, category navigation, source price/cost and
available-cost margin, synthetic active Price Book selection in an Estimate,
an authorized synthetic custom-priced line, persistence readback, 1440px desktop,
768px tablet, and 390px mobile screenshots. The 793 HCP rows must remain draft
during this browser run.

## Management review

The concise decision register is
`om1b-pricebook-management-review-register-20261129.md`. Open issues include 40
zero-price records, 53 zero-cost records, 92 missing descriptions, 331 missing
units, one unrecognized unit, 80 missing task codes, 109 missing part numbers,
all lifecycle states, all photographs, equipment absence, effective dates, and
tax approval. The 35 HVAC services remain preserved pending owner disposition.

## Laptop Master migration reconciliation

OM1-B migration `z5a7c9e1g3i6` and OM1-A migration `y4z6b8d0f2h5`
(`expand_manual_payment_methods`) both descend from `x3y5z7a9c1e4`. OM1-A's
published revenue-cycle checkpoint is
`8c620d396f2ffa7fa630c5eecc6de78cfdfd7903` on
`work/om1a-revenue-cycle-readiness-16`.

After combining the two candidates, Laptop Master must either:

1. reparent `z5a7c9e1g3i6` to `y4z6b8d0f2h5` before either sibling is applied to
   a protected database; or
2. add an explicit no-op Alembic merge whose `down_revision` is
   `("z5a7c9e1g3i6", "y4z6b8d0f2h5")`.

Do not add that merge to either isolated branch while its sibling revision is
absent. A read-only three-way merge inspection produced no conflict markers,
but Laptop Master must retain both OM1-A revenue-cycle behavior and OM1-B custom
snapshot fields when assembling the integrated `EstimatesRoute`.

## Integration disposition

The code is ready for consolidated integration review after publication. It is
not ready for hosted deployment, HCP item activation, tax activation, or a
protected operational acceptance claim. The qualified mobile-navigation lineage
and LIA intelligent-estimating architecture remain intact.
