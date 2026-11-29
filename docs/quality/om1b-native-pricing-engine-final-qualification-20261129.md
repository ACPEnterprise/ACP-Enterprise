# OM1-B native pricing engine final qualification — 2026-11-29

Status: functional candidate qualified locally; Laptop Reviewer browser and approved Linux acceptance pending

## Identity and publication

- Preserved implementation commit:
  `6e5cbce944ba37a4bddf551453283b5051360e81`.
- Exact remote branch:
  `work/om1b-native-pricing-engine-implementation-20261129`.
- `git ls-remote` returned the exact preserved commit for that branch.
- Final-qualification changes are a non-force successor; the preserved commit
  is not amended.

## Workbook parity boundary

The read-only source audit still verifies 95 formulas and three names in
`All_County_Break_Even_Calculator.xlsx`, plus 2,478 formulas and 25
defined-name entries in `All_County_Flat_Rate_Price_Book.xlsx`. Exact source
digests and the exhaustive extraction procedure remain recorded in
`PRICEBOOK.ALLCOUNTY.WORKBOOK.FORMULA.RECOVERY.1.md`.

Implemented historical parity covers the break-even dependency chain,
productive-hour denominator, selling labor rate, tier lookup, aggregate
material extension, nearest-five rounding, minimum charge, explicit override,
membership discount, and after-hours ordering. Historical limitations remain
visible: potentially duplicated truck payment/depreciation, owner salary
embedded in overhead, fixed treatment of revenue-dependent costs, aggregate
material-tier discontinuities, override bypass of the floor, absent
commissions/payment processing, and uncited benchmark text.

Intentional native improvements isolate owner compensation from overhead,
model price-dependent costs algebraically, keep absent evidence unknown,
preserve component/source snapshots and calculation digests, require governed
market evidence, and prohibit automatic publication. Historical service-level
gross margin is never interpreted as the owner's company-wide net operating
profit after salary.

## Functional management workflow

The authenticated `/price-book/pricing-intelligence` workspace now lets an
authorized owner:

1. Review admitted current Job revenue, labor, materials, contribution, net
   operating result availability, completeness, and allocation readiness from
   the existing Business Economics contract.
2. Review only sourced, dated, defined, approved benchmarks; an empty registry
   is presented as unavailable rather than populated with invented norms.
3. Enter desired annual owner salary and desired company net operating profit.
4. Save and approve versioned management objectives.
5. Review annual/monthly revenue, break-even, cash, and productive-hour
   requirements.
6. Review Beacon-supported capacity and the evidence-based revenue gap.
7. Review commercial warnings and management alternatives.
8. Compare three distinct draft strategies for a selected service.
9. Inspect the historical workbook-method candidate separately.
10. Review catalog services whose versions, labor assumptions, material
    assemblies, or component costs are absent. Missing values are never zero.

The three strategies are:

- **Market competitive:** uses only a management-supplied governed comparable
  price. Without evidence it has no price. Evidence below the financial floor
  is disclosed as financially unacceptable rather than silently raised.
- **Balanced profitability:** a deterministic midpoint between the financial
  floor and full service target. It recovers costs but deliberately falls short
  of the full service-level target.
- **Target profitability:** the deterministic recommendation that achieves the
  stated service-level target under supplied inputs. It makes no claim about
  market acceptance or conversion probability.

Sensitivity thresholds and scenarios continue to use only caller-supplied or
verified-company conversion rates.

## Qualification evidence

Passed locally:

- 15 targeted deterministic, migration, digest, and safety tests.
- 88 combined Pricing Intelligence, Price Book, and Estimate tests with one
  intentional skip in the isolated PostgreSQL qualification database.
- Additive upgrade from existing revenue-cycle revision `a6c8e0g2i4k7` through
  Price Book merge `b7d9f1h3j5l8` to pricing head `c8e2g4i6k8m1`.
- Forced-RLS verification using a temporary non-superuser/no-bypass role: each
  of two company contexts saw exactly its one synthetic objective and no row
  from the other company.
- Calculation replay returns identical canonical payload and SHA-256 digest;
  changing only owner salary changes the digest.
- Python 3.12 tests, Ruff, mypy, TypeScript, ESLint, frontend unit tests, and
  production build.
- No Price Book selling price, Estimate, Invoice, hosted record, provider, or
  protected financial record was changed.

The preserved isolated database is
`acp_pricing_final_qual_20261129` on OM1 local PostgreSQL. It contains only a
clone of local qualification evidence and two added synthetic objective rows.
It is not a protected or hosted database.

## External acceptance gates

OM1's managed process sandbox still prevents both system Chrome and cached
Chromium from opening a DevTools endpoint. Real browser acceptance is therefore
not claimed. Laptop Reviewer should run:

```sh
cd frontend
node tests/pricing-intelligence-browser.mjs \
  /absolute/evidence/path/om1b-native-pricing-browser.json
```

The harness uses a synthetic authenticated tenant, admitted-performance
fixture, sourced benchmark fixture, HCP-name catalog fixture, complete and
incomplete services, two objective revisions, and three strategies. It takes
full-page desktop (1440), tablet (768), and mobile (390) screenshots and fails
on horizontal overflow, missing results, missing strategy evidence, missing
catalog gaps, or lost publication controls.

The approved Linux environment is not exposed to OM1-B. Laptop Reviewer or
Laptop Master must repeat the 88-test database command there and bind the OS,
Python, PostgreSQL, application SHA, and result to the acceptance receipt.
Local macOS/PostgreSQL success is technical qualification, not Linux
acceptance.

## Integration graph coordination

Current consolidated candidate
`6f4bc9de1bb2117dbe280974241064987c3ee784` has 225 unique revisions and sole
head `d9f5h7j1l3n5`. Because published pricing revision `c8e2g4i6k8m1`
branches from its ancestor `b7d9f1h3j5l8`, Laptop Master must add a new
globally unique no-op merge with parents `d9f5h7j1l3n5` and
`c8e2g4i6k8m1`. The protected graph must have one head before upgrade. No
integration or deployment is authorized by this handoff.
