# Native owner-directed pricing engine — integration handoff

Status: qualified implementation candidate; no deployment or price activation

## Baseline and composition

- Implementation base: `53c3689137751cb3ea7418d1cf25e03f63468c94`.
- Migration parent: sole composed head `b7d9f1h3j5l8`.
- New additive migration: `c8e2g4i6k8m1_create_native_pricing_intelligence.py`.
- Existing Price Book prices, Estimate snapshots, Invoice history, HCP catalog
  evidence, mobile navigation, revenue-cycle, and banking behavior are not
  modified.

Laptop Master should compose this successor only after confirming the target
candidate still has sole head `b7d9f1h3j5l8`. If a new migration has landed,
re-parent or merge through the authoritative graph; do not edit an applied
revision.

## Delivered contracts

The authenticated management route is
`/price-book/pricing-intelligence`. It centers the experience on desired annual
owner salary and desired net operating profit margin after owner compensation.
Advanced evidence remains separate and missing values stay explicit.

The API prefix is `/api/v1/pricing-intelligence` and provides versioned
objectives, approval, governed benchmarks, immutable draft previews, and
calculation history. Existing economics read/draft/approve permissions are
used. All persistence queries are company-scoped; the three new tables have
enabled and forced PostgreSQL RLS.

Luminary performs deterministic Decimal calculations. Beacon capacity inputs
produce an evidence-based supported-revenue comparison and gap. LIA receives
auditable results, warnings, alternatives, sensitivity thresholds, and source
digests; it receives no mutation or publication authority.

The recovered historical formulas are deliberately bounded:

- owner salary is supplied from the primary objective and cannot also be
  included in overhead;
- the workbook service-pricing gross margin remains distinct from company net
  operating profit;
- service recommendations fail incomplete when Price Book costs or labor
  components are missing;
- market upper prices require a source reference;
- sensitivity uses only management-supplied or verified-company rates;
- all price outputs are draft-only and do not update a Price Book version.

## Integration sequence

1. Confirm this successor branch tip and the target's current Alembic head.
2. Compose application files without replacing newer navigation, Price Book,
   Estimate, revenue-cycle, or banking work.
3. Run `alembic heads`; require exactly `c8e2g4i6k8m1`, or reconcile the graph
   before running any upgrade.
4. Run the targeted engine and migration-contract tests, backend import/OpenAPI
   check, frontend typecheck/lint/unit/build, and workbook audit.
5. In an isolated PostgreSQL qualification database, upgrade, verify forced
   RLS with a non-owner role, downgrade while empty, and re-upgrade.
6. Run `frontend/tests/pricing-intelligence-browser.mjs` in Laptop Reviewer's
   supported Chrome environment at desktop, tablet, and mobile widths. Retain
   screenshots and verify that changing only the two primary objectives changes
   required revenue, hourly requirement, capacity gap, and draft service price.
7. Management separately reviews and approves objectives. No step in this
   handoff authorizes publishing prices or changing protected financial data.

Workbook source bytes remain in owner custody and are not repository artifacts.
The exact identities, extraction method, formula scope, and limitation register
are in `PRICEBOOK.ALLCOUNTY.WORKBOOK.FORMULA.RECOVERY.1.md`.
