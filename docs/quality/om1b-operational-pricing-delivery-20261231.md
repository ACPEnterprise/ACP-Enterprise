# OM1-B operational pricing delivery — 2026-12-31

Candidate: `4411e4da0202d491aa2a62103a2ce26582344c8d`

## Delivered contract

The universal pricing contract now returns draft-only retail, discounted and
wholesale channels from the same deterministic labor/material calculation. It
supports diagnostic charges, minimum material charges, minimum service charges,
tiered markup boundaries, fixed or multiplier material overrides, crew labor
hours, quantity extension and explicit unresolved-input failures. HCP sources
are rejected as inactive catalog inputs.

## Qualification

The isolated Python harness passed 9 tests: the real-catalog qualification
suite (849 materials, 591 services, 812 priced references, 37 unresolved costs,
and ten actual service scenarios) plus deterministic contract coverage for
markup boundaries, overrides, channels, diagnostics, rounding and approval
gates.

## Integration instructions

Laptop Master should cherry-pick or merge this non-force successor only after
confirming the authoritative integration baseline and migration lineage. No
new migration is required by this pure contract increment. The existing
`c8e2g4i6k8m1` pricing migration remains the database prerequisite. Run the
backend qualification suite under the approved Python 3.12/PostgreSQL
environment, then run the frontend/browser suite in the supported environment.
Do not activate synthetic or draft policies during integration.

## Remaining acceptance

Rendered browser acceptance and fresh-session API readback remain external
gates. The local worktree does not have the frontend `vitest` executable, and
the current local refs still do not include the reported Master Beta baseline.
