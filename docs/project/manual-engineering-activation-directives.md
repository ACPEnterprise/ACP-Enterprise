# Manual Engineering Activation Directives

Status: `MANUAL_COORDINATED — NOT A WORKER CONTROL LEASE`

These directives provide immediate bounded engineering while Worker Control
authentication, credential recovery, and lease issuance are repaired. They are
bound to the authoritative queue in
`development-factory/continuous-engineering-queue.v1.json`. The queue marks the
listed assignments as manually reserved and blocks the automated claim-envelope
path.

## OM1 — Development Factory recovery

Assignment: `OM1-DF-DURABLE-COORDINATION-01`

Work only in OM1's verified isolated worktree. Preserve the existing checkout,
branches, and worktrees. Inspect and extend the existing Development Factory;
do not create a competing orchestration framework.

Work sequence:

1. Verify the queue SHA, machine inventory, clean worktree, and assignment
   reservation.
2. Qualify atomic claim/race behavior, stale-lease fencing, checkpoint
   integrity, crash/restart recovery, network interruption handling, bounded
   retries, resource limits, and secret redaction.
3. Reconcile CI/CD, immutable release manifests, artifact-derived
   configuration, migration-graph, protected-qualification, and recovery
   contracts.
4. Add regression tests for every demonstrated defect.
5. Publish a task branch and machine-generated evidence handoff for Laptop
   Master and independent review.

Stop for security, migration, release-authority, protected configuration,
deployment, or live-data boundaries. No automatic merge, deployment, or
approval is permitted.

## OM2 — Historical data reconciliation

Assignments:

- `OM2-HCP-HISTORY-RECON-01`
- `OM2-QBO-HISTORY-RECON-01`

Work only in OM2's verified isolated worktree and only with custody roots that
the authorized operator confirms are mounted. If custody is unavailable, use
synthetic fixtures and document the external evidence gate; do not copy source
data into ordinary logs or transfer it outside approved custody.

Work sequence:

1. Verify queue digest, machine inventory, clean worktree, and both assignment
   reservations.
2. HCP: reconcile customer/location/job/appointment/invoice/payment lineage,
   preserve provider identities, and produce deterministic held-exception and
   replay evidence.
3. QBO: reconcile sealed accounts and transaction/report relationships,
   preserve source IDs and known exceptions, and qualify read-only projections.
4. Add regression tests for namespace mismatches, duplicate prevention,
   missing-parent handling, and source-provenance loss.
5. Publish separate task branches and evidence handoffs for Laptop Master and
   independent review.

No HCP writes, QuickBooks writes, OAuth, financial posting, payroll, banking,
or live admission is authorized by these directives.

## OM1 — Follow-on overnight reservations

Assignments:

- `OM1-DF-RELEASE-MANIFEST-02`
- `OM1-DF-MIGRATION-GRAPH-AUDIT-02`
- `OM1-DF-SUPERVISOR-RECOVERY-02`

These are independent manual reservations after the completed durable-
coordination checkpoint. Work only in the reserved isolated worktree and only
within the queue's allowed paths. Bind every checkpoint to the exact queue
digest, assignment ID, source SHA, changed-file list, and machine-generated
validation output. Reconcile application/tooling/migration/backup/rollback
identities, exercise failure and restart recovery, and preserve one Alembic
head. Do not rewrite applied migrations, access protected signing keys, issue
approval, merge, deploy, or mutate live data. Automated claims remain blocked.

## OM2 — Follow-on overnight reservations

Assignments:

- `OM2-HCP-JOB-RELATIONSHIP-02`
- `OM2-COMMUNICATIONS-HISTORY-RECON-01`
- `OM2-QBO-REPORT-READBACK-02`
- `OM2-CUSTOMER-HISTORY-UI-RECON-02`

These reservations may proceed independently using synthetic or sealed custody
evidence only. HCP work must preserve source IDs, parent/location relationships,
and held ambiguity; communications work is readback-only; QBO work is
readback-only and preserves all accounting exceptions; customer-history UI work
must remain independent of native customer admission and must not fabricate
historical records. Browser acceptance packets must identify synthetic,
protected, and live evidence separately. No OAuth, provider write, financial
posting, payroll, banking, live admission, or cross-tenant read is authorized.
Automated claims remain blocked.

## OM2-B — Browser and demonstration reservations

Assignments:

- `OM2-B-UI-WORKFLOW-ACCEPT-01`
- `OM2-B-REVENUE-WORKFLOW-ACCEPT-01`
- `OM2-B-KEITH-DEMO-ACCEPT-01`

These reservations are prepared but remain blocked pending OM2-B machine and
resource verification. They are separate from OM2-A source-reconciliation work.
They may use only isolated or synthetic fixtures until protected All County
custody is available. No external invitation, HCP/QBO write, financial action,
or live deployment is authorized.

## OM2 — Replenished historical-accessibility reservations

Assignments:

- `OM2-HISTORY-DETAIL-READBACK-03`
- `OM2-IMPORT-MAPPING-02`
- `OM2-RECONCILIATION-EXCEPTIONS-02`
- `OM2-QBO-HISTORY-NAVIGATION-03`
- `OM2-COMMUNICATIONS-TIMELINE-02`
- `OM2-BROWSER-HISTORY-ACCEPT-03`

These reservations are manually coordinated and bound to the queue file. They
may use only synthetic or sealed custody evidence. Historical detail must retain
source identifiers, provenance, unresolved relationships, and unavailable-state
explanations. CSV/XLSX mapping must be replay-safe and cannot admit records by
itself. QBO work is source-backed read-only; no OAuth, posting, banking, payroll,
or financial execution is authorized. Browser acceptance must explicitly label
synthetic, protected, and live evidence. Automated claims remain blocked.

## OM1 — Replenished platform reservations

Assignments:

- `OM1-DF-CI-ARTIFACTS-03`
- `OM1-DF-PROTECTED-REHEARSAL-03`
- `OM1-DF-FAILURE-INJECTION-04`
- `OM1-DF-ROLLBACK-RECOVERY-03`
- `OM1-DF-CROSS-MACHINE-QUAL-03`
- `OM1-DF-SUPERVISOR-CONTINUATION-03`

These assignments are manually reserved and dependency-aware. They may use only
isolated or synthetic environments and existing approved evidence. They must
preserve immutable candidate identity, fail-closed authorization, rollback
integrity, queue supersession, machine-specific ownership, and secret-free
evidence. No private signing-key access, automatic approval, merge, deployment,
live database mutation, or protected credential use is authorized. Automated
claims remain blocked.

## OM2-A — Replenished source and reconciliation reservations

Assignments:

- `OM2-A-HCP-PACKET-RECOVERY-04`
- `OM2-A-SOURCE-REGISTRATION-04`
- `OM2-A-POPULATION-RECON-04`
- `OM2-A-ACCOUNTING-ARAP-READBACK-04`

These assignments remain manually reserved to OM2-A. HCP packet recovery is
evidence-blocked until the missing admissible packet and current execution
authority are legitimately available. Source registration and reconciliation
must remain tenant-scoped, read-only, provenance-preserving, and explicit about
missing records. QBO A/R and A/P work must preserve source-version and
unapplied-payment exceptions; no OAuth, posting, banking, payroll, or financial
execution is authorized.

## Laptop continuation

Laptop Master continues its reserved All County workflow assignments and may
integrate only independently reviewed OM1/OM2 branches. Worker Control
activation recovery proceeds separately and does not block safe isolated work.

## Directive 90044 — Universal catalog independence

The TwelveHats engine is catalog-independent. Subscriber catalog rows are fuel
for normalized engine contracts, not application architecture. Admission,
pricing, intelligence, and qualification logic must not require a fixed number
of services or materials, specific identities, categories, labor rates, or
All-County pricing values. The historical `218/361` packet is not an active
contract, and the current All County `591/849` source population must not be
turned into a new universal count requirement.

For All County, the active catalog source is explicitly limited to the two
owner-supplied workbooks:

- `~/Desktop/Plumbing Parts Price List.xlsx`
- `~/Desktop/Plumbing Services List.xlsx`

Earlier catalogs remain historical reference only. They must not participate in
active catalog search, standard costing, service selection, or new estimate
calculation. If an active workbook is unavailable or a required value is
missing, the engine must report the governed deficiency and never fall back to
historical data or coerce an unknown amount to zero. Existing transactions keep
their original pricing snapshots.

## Directive 90055 — Source manifests and intelligence independence

Each subscriber catalog must be validated through its own source adapter and
manifest, including source identity, worksheet/schema binding, row identities,
formula/cache coverage, and data-integrity results. Different spreadsheet
structures are supported through adapters and mappings; application code must
not be changed for a subscriber's catalog shape.

Luminary, Beacon, and LIA consume normalized company-specific data through the
same universal logic engine. They must not depend on All County catalog
identities, row counts, or hard-coded prices. A valid assessment or calculation
must continue when unrelated data is absent, while the affected output remains
clearly marked unavailable, assumed, or owner-review-required.

The active workbook adapter keeps `Your cost with tax` as actual acquisition-
cost evidence and records the owner-authorized `Average price with tax` values
as `AUTHORIZED_STANDARD_COST` evidence for the 812 usable material rows. These
standard costs are tax-inclusive workbook inputs for estimating, not actual
supplier acquisition costs and not customer selling prices. The 37 rows without
usable prices remain governed exceptions. Source-bound material drafts may be
searched and costed from authorized standard costs; selling-price activation
still requires the approved company markup and pricing policy.
