# OM1-B native pricing engine qualification — 2026-11-29

Status: technical candidate passes; external authenticated browser acceptance pending

## Passed

- Workbook custody: exact read-only SHA-256, byte count, timestamp, worksheet,
  defined-name, formula, and dependency extraction passed for both supplied
  sources. No source workbook was copied into Git or changed.
- Engine/migration unit suite: 12 passed under Linux-compatible Python 3.12
  dependencies.
- Backend quality: targeted Ruff and compile checks passed; application import
  and OpenAPI registration exposed all pricing-intelligence routes.
- Alembic graph: exactly one head, `c8e2g4i6k8m1`.
- Isolated PostgreSQL successor qualification: additive upgrade from the
  composed `b7d9f1h3j5l8` boundary, empty downgrade, re-upgrade, three new
  tables, enabled/forced RLS, and tenant separation under a temporary
  non-owner role passed. Evidence-bearing downgrade failed closed as intended.
- Frontend: TypeScript, targeted ESLint, four route tests, and production build
  passed. The route remains authenticated and permission-aware.
- Workbook parity: recovered break-even dependency chain, tier selection,
  selling labor rate, nearest-five rounding, minimum charge, explicit override,
  member discount, and after-hours ordering have deterministic Decimal tests.
- Safety: no current Price Book selling price, Estimate, Invoice, hosted data,
  external provider, or protected financial record was changed.

## Not accepted yet

Real authenticated browser acceptance is not claimed. Both cached Playwright
Chromium and system Chrome exited before opening their CDP endpoint in the OM1
managed sandbox. The deterministic browser harness is committed for execution
in Laptop Reviewer's supported environment. Required evidence is desktop,
tablet, and mobile screenshots plus a two-objective change showing downstream
financial, capacity, and draft service-price changes.

## Inherited or environment failures

- The broader Price Book/Estimate regression invocation passed six tests, then
  stopped at the first database-backed fixture because host-side Python cannot
  resolve the Docker-only hostname `postgres`. This is an environment wiring
  failure, not an observed assertion regression.
- Full offline Alembic SQL generation stops in inherited revision
  `k9i8g37f4d0b`, which calls `.scalar()` on Alembic's mock connection. Direct
  offline SQL generation for `b7d9f1h3j5l8:c8e2g4i6k8m1` passes. This
  candidate does not modify the inherited revision.

## Acceptance boundary

Actual operational functionality currently means authenticated, permissioned
draft objective and recommendation workflows once the additive migration is
integrated. It does not mean hosted availability, independently accepted
browser behavior, verified All County financial inputs, approved benchmark
statistics, or activated prices. Those remain separate protected gates.
