# Session Restart Handoff — QBO Intelligence Reconciliation

Status: CONTINUED — INTELLIGENCE OPERATIONAL; QBO ACCOUNTING ADMISSION REMAINS A GOVERNED EXCEPTION

## Working state

- Source workspace: `/Users/michaelfouse/Development/ACP-Enterprise-QBO-Intelligence-Reconciliation-20261216`
- Clean successor worktree: `/private/tmp/intelligence-successor-yQNWzi`
- Branch: `work/intelligence-successor-laptop-master-20261217`
- Current branch tip: `b086c92f5c76213c938989e313cbfacdd8bed61b`, verified
  locally and against origin.
- Published branch: `origin/work/intelligence-successor-laptop-master-20261217`
- Existing implementation worktree was clean before this handoff record.

## Last completed milestone

Published the read-only QBO reconciliation workspace and Beacon evidence-gap
integration in the QBO successor lineage. It is digest-bound, preserves the current 77 versus
historical 73 unlinked-payment discrepancy, exposes recommended resolutions and
human-judgment requirements, and cannot mutate payments, A/R, Accounting, or
QuickBooks. The latest protected acquisition is 20,864 records with 77
unlinked payments totaling $108,114.91; its historical bounded control is
20,748 records with 73 unlinked payments totaling $85,414.91. The unresolved
population and accountant decisions are preserved as governed exceptions.

Beacon detection, Luminary limitation-aware analysis, and LIA evidence-bound
assistance are operational and are not blocked by those accounting decisions.

The continued implementation closes the remaining cross-surface seam: the
shared QBO Intelligence adapter now feeds the validated register into Beacon,
Luminary, and LIA. Luminary emits the measured governed-exception finding and
LIA exposes a permission-scoped QBO evidence reference with the exact cutoff,
current/historical controls, digest, and no-mutation limits. This remains
read-only and does not require accountant decisions.

Qualification completed for the backend and intelligence surfaces: the exact
pinned Python 3.12 dependencies installed successfully, all migrations applied
to fresh disposable PostgreSQL and Redis services, and the complete backend
suite passed (`4,263 passed, 19 skipped`). Frontend qualification also passed.
A separate disposable synthetic-only assembled runtime also produced a
rendered Beacon→Luminary→LIA receipt at serving SHA
`b478940c6ac16936bbc960cf5dbd1649b3b57f09`: authenticated Demo tenant
isolation, Beacon evidence/drilldown, Luminary evidence-bound analysis, LIA
answer/navigation, estimate drafting, and all three commercial-onboarding
routes passed. The receipt explicitly reports
`all_county_operational_acceptance: false`; the admitted QBO runtime register
and authenticated All County browser acceptance remain pending.

## Outstanding work

The restart record was initially the only change after `23bdc31e`. The resumed
session has since added a read-only payment-crosswalk projection and UI
coverage on top of that published implementation. The changes are intentionally
kept as a new successor commit; do not rewrite or amend `23bdc31e`.

The crosswalk implementation accepts only an explicitly admitted, custody-bound
file. It verifies the QBO manifest digest, file digest, exact record count and
amount total, unique provider payment IDs, ISO dates, USD amounts, source
versions, custody digests, and explicit classifications. It exposes evidence
in Financial Reports and QuickBooks Cutover, while retaining mutation authority
`none`.

Clean successor continuation evidence: backend QBO/HCP/Beacon/Intelligence
regression tests `48 passed, 7 skipped`; direct Beacon/Luminary/LIA sweep `442 passed` with seven host-only
database setup errors; complete frontend suite `169 files / 784 tests passed`; the
TypeScript/Vite build, Python compilation, and `git diff --check` also passed.
The successor receipt verifier also accepted the current Master-side synthetic
browser receipt at serving SHA `7a4bba6aed635e68115fefbef80e04f5bf73f4e6`:
authenticated synthetic-only scope, tenant isolation, and the Beacon → Luminary
→ LIA chain passed. The receipt still explicitly excludes All County acceptance.

Earlier continuation evidence: backend reconciliation/qualification tests `11
passed`; product-router/cross-source tests `5 passed`; complete configured
frontend suite `177 files / 834 tests passed`;
TypeScript/Vite production build passed; full frontend ESLint passed; Python
compilation and `git diff --check` passed.
The standalone read-only register qualification command and its missing-source
test also pass (`5` focused QBO tests total); it correctly exits closed when no
bounded production packet is present.

The successor also adds `qualify_hcp_current_provider_package.py`, which checks
GET-only policy, company binding, every manifest artifact digest, domain counts,
and source identity uniqueness without opening a provider connection or writing
evidence. On the authorized All County HCP v2 packet it verified 12,573
artifacts and the 5,489/6,052/1,389/5,987/444 domain counts, then correctly
returned `PASS_CURRENT_PROVIDER_PACKAGE_WITH_DISCLOSED_LIMITATIONS`: the 998
provider responses are `Archived job` appointment responses, not failed
job-detail responses, and 4,902 additional artifacts are appointment payloads
stored in the same family. Unclassified provider errors still return closed;
no archived appointment is inferred. The focused QBO/HCP regression set is
`11 passed`.

The cross-source command `qualify_all_county_hcp_qbo_reconciliation.py` now
builds a digest-bound, secret-free receipt from the HCP package and sealed QBO
register. The authorized run returns `PASS_WITH_DISCLOSED_EXCEPTIONS` and
records the HCP imported-payment count of 1,448 versus QBO payment count 1,237
as an exact-ID crosswalk exception (`+211`), 19 HCP refunds without provider
identity, the QBO `$100,801.91` A/R bridge difference, and the 73 unlinked QBO
payments totaling `$85,414.91`. It explicitly refuses to compare aggregate HCP
and QBO rows without a shared cutoff and does not admit Accounting facts.
The complete pinned Beacon/Luminary/LIA qualification passes within the full
backend result above. The earlier rendered synthetic receipt used the approved
Demo agreement source and was verified against its exact serving SHA; it is
historical evidence, not a receipt for the current candidate. The current
candidate's receipt contract, route tests, and assembled application
acceptance pass; a fresh browser receipt was not promoted after the
disposable backend was OOM-killed during navigation. Its disposable database,
Redis, frontend, backend, credentials, and project were removed. No shared
Docker project or application database was used.

Exact Accounting-lane dependency:

1. Operations/Reviewer must admit `reconciliation-register.json` and the
   per-payment crosswalk into the authorized QBO evidence root.
2. Its `source_manifest_sha256` must match the selected bounded manifest.
3. An accountant must classify the 77 items and certify the same-cutoff A/R
   bridge.
4. Run the authenticated accountant workflow after Reviewer admits the
   protected evidence. This does not gate Intelligence operation.

## Master and Reviewer admission coordination

Laptop Master should consume the exact successor identified in
`docs/quality/intelligence-successor-laptop-master-20261216.md` only after
verifying its candidate parent, branch tip, and clean read-only scope.
The narrow draft admission PR is #578; the earlier oversized draft #577 was
closed as superseded and must not be merged.
Reviewer should admit the protected runtime separately: mount the latest QBO
handoff read-only, bind the fresh and bounded manifest digests, bind the HCP
provider namespace explicitly, and verify the financial-reconciliation route
returns disclosed exceptions with mutation authority `none`. Do not restart or
replace Master's heavyweight runtime from this worktree. Protected admission
is an external coordination gate; it is not a reason to mark Intelligence
blocked.

## Protected runtime state observed on 2026-12-16

The preserved All County preview backend/frontend are healthy on their existing
ports. Its deployed QBO source-evidence endpoint is read-only and exposes the
sealed `qbo-production-20261119T235000Z` archive, custody manifest
`f6640c0d531eaa8a822e82f697b3aaead65c8ae7b52a3c527e9616642c4d4f4a`, and
snapshot digest
`dc682d25fa20327ee0c7663835a99f61feefdc93e1161466a5f0528c37d998ed`.
The deployed image does not yet include the successor cross-source route or
mount the HCP source packet. The route implementation therefore requires the
explicit `HCP_SOURCE4_PROVIDER_COMPANY_ID` binding before it can run; the HCP
provider namespace and ACP Company UUID are different identities. A local
read-only proof against both preserved evidence lanes returned
`PASS_WITH_DISCLOSED_EXCEPTIONS`, four named exceptions, and zero external
mutations. This is implementation proof, not protected-runtime acceptance.

The deterministic post-change checks passed: focused reconciliation/router,
core, and platform/configuration checks `44 passed`, including startup with an
unset optional HCP binding; Ruff, compose interpolation, and `git diff --check`
also passed. The broader host-only migration sweep
was not a valid full-suite run because 21 database-backed tests and one setup
test require the Docker service hostname `postgres`, which is unavailable from
the host shell; no runtime was started or changed to mask that dependency.

## Background ownership and shutdown

This session owns no active qualification executor, Docker project, container,
network, port, database, or background process. No process was stopped. Shared
Docker projects, application databases, volumes, synthetic-intelligence
projects, and protected evidence were deliberately preserved because they may
belong to other sessions.

## Exact restart procedure

```sh
cd /Users/michaelfouse/Development/ACP-Enterprise-QBO-Intelligence-Reconciliation-20261216
git status --short --branch
git log -2 --oneline
git fetch origin --prune
git rev-parse HEAD
git rev-parse origin/work/intelligence-successor-laptop-master-20261217
sed -n '1,260p' docs/quality/qbo-intelligence-reconciliation-workspace-20261216.md
```

After the evidence is admitted, run the pinned repository qualification only
after Reviewer/runtime admission. Preserve the fail-closed behavior if the
register or crosswalk is absent, malformed, or digest-mismatched. The rendered
synthetic Beacon→Luminary→LIA receipt is closed for the exact current serving
SHA above. It does not qualify the real All County workflow; the authenticated
All County receipt remains open until the protected runtime and current
evidence are available. Do not deploy,
mutate accounting, write QuickBooks, move money, or stop another session's
runtime.
