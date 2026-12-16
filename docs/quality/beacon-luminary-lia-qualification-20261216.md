# Beacon / Luminary / LIA bounded qualification

## Candidate identity

- Worker branch: `work/beacon-luminary-lia-20261216`
- Protected/base SHA: `8b7791d9c5ff7237423b3c242d7982e25e2e3062`
- Implementation commits: `0f579dcec539b7273bc72ed7907053d16cf6f532`,
  `bad04bf92c2beed9618ecab65725ac67f7d12e14`,
  `421cce6ada0cc4dd7deba958d8f714c2e089bb27`,
  `9c35b2055ed93bd0c6e2c7493314df9f3ac18c6f`,
  `dbb6bdeab8566d6e33257732cd6b3282f16f513e`,
  `fdadd3cc58cba45d8d503332cbc34e1598e196ed`,
  `6d65e34fbb4f64a652c618c44e854c73406758c5`,
  `4f9d2b3395e9186da472f548c3571e3fe3e04f06`,
  `d6581e76bf9f5f059e4820ce0d53a8a75783323e`,
  `944ae673fd54b43b266ec789e04a96dd0f83c974`,
  `7801644fe2aa66cbf3b921e3850ded24df72be65`,
  `2048ccfb05fd57809a4c6326bfb1e261044488d8`
- Final published implementation head: `2048ccfb05fd57809a4c6326bfb1e261044488d8`
- Remote/local state at evidence refresh: `0 / 0`; worktree clean.
- Coordination snapshot: current protected `48f3911f20f8945f0fc183844363999e6d6c9d00`;
  Laptop Master `origin/integration/laptop-master` at
  `3d415c07f4438bbb0cdd93bbf7c6a78f3798457c`; Laptop Reviewer frozen ref
  `origin/review/moab-enterprise-989e89d0-20261214` at
  `28a1abe7c5b715812d19d71538155fe6e7d237bf`; Product A handoff
  `origin/handoff/product-customer-operational-ui-c2066c64` at
  `c2066c6452d11470a3853e3fe5d8639d46fe56c0`. The Product A ref contains
  customer-operations UX work and no acceptance of this intelligence candidate.
- Deployment: none
- Production or Beta mutation: none

## Current authority reconciliation

At the final refresh, `origin/customer-management-v1` was
`48f3911f20f8945f0fc183844363999e6d6c9d00`. The current worker head is a
descendant of that protected commit with merge-base equal to the protected SHA:
`0 behind / 759 ahead`. Laptop Master remains
`3d415c07f4438bbb0cdd93bbf7c6a78f3798457c`; no merge into it was performed.

The latest MOAB browser coordination ref observed was
`45ea8d39100919e0631fe76c2623356de86a1e3c`. Its Intelligence gate remains
`PARTIAL_BROWSER_PASS_PENDING_COMPLETE_AND_INDEPENDENT_REVIEW`; deployment,
exhaustive browser coverage, desktop/mobile acceptance, and independent
exact-SHA review remain open.

This is a Laptop1 worker successor for Laptop Master integration. Laptop Master
remains the integration authority. Laptop Reviewer is the independent exact-SHA
reviewer. Product A ownership is observable through the handoff ref above, but
no Product A acceptance of this intelligence candidate is claimed.

## Bounded correction

LIA retrieval was permission-gated, but several server-created navigation
suggestions were not. Some suggestions omitted `required_permission` and were
returned as available, allowing a consumer to receive a usable internal path
without a server authorization decision.

The shared LIA response boundary now:

- infers the governed permission for known internal routes;
- checks the current `AuthorizationContext` on the server;
- preserves available paths only when authorized;
- clears the path and returns an explicit unavailable reason otherwise;
- prevents web voice navigation from matching unavailable or pathless actions.
- rejects unknown destinations that have neither a known route permission nor an
  explicit server-declared permission.

Employee-safe LIA remains an allowlisted, assignment-scoped route and was not
expanded. Beacon remains recommendation-only; Luminary remains the economic
interpretation authority; LIA remains composition/navigation-only.

The Employee-safe action boundary now uses the actual field routes: `/technician`
for My Day and `/technician/jobs/{job_id}` for an assigned Job. Both are bound
to `COMPANY_JOB_EXECUTE`; when that permission is absent, the server returns an
unavailable action with no usable path and does not emit a misleading next
action. The previous `/my-day` and owner `/jobs/{job_id}` destinations were
disconnected from the Employee route guard.

Direct owner/action destinations now also emit explicit server-owned permission
and source metadata for Price Book, Estimates, Financial Reports, Invoice, and
Time & Attendance. This prevents route inference from collapsing the shared
`/employees` path to the broader Workforce permission.

The shared sanitizer also requires a non-empty internal path before an action
can remain available, preventing an explicitly permitted but pathless action
from reaching Web or Mobile as usable navigation.

Web route buttons and voice-triggered navigation now independently fail closed
when `required_permission` is absent, even if a response contains a path. This
keeps malformed or stale client payloads from bypassing the server-owned action
metadata contract.

## Qualification evidence

Passed:

- focused web LIA tests: `3 files, 22 tests`;
- Employee-safe LIA server suite: `17 passed`, including route-bound action
  metadata and field-execution denial;
- broader owner-intelligence web suite: `9 files, 77 tests` covering Beacon,
  Command Center, Luminary, Business Economics, LIA, and spoken delivery;
- backend Beacon/Luminary/LIA suite under Python 3.12 compatibility venv:
  `284 passed`; this includes all selected non-database intelligence tests;
- complete available LIA test directory excluding the two PostgreSQL-backed
  contextual/customer-composition files: `252 passed`;
- Beacon and Luminary test directories excluding the PostgreSQL-backed
  evaluation-history file: `197 passed`;
- Business Economics suite: `251 passed`;
- Financial Reporting suite: `9 passed`;
- Analytics suite: 6 fixture cases reached PostgreSQL setup and could not run
  because the admitted environment has no `postgres` hostname; no assertion
  failure occurred before that infrastructure boundary;
- Dispatch suite: `28 passed`; 12 PostgreSQL-backed setup cases were not
  executable because the admitted environment has no `postgres` hostname;
  no assertion failure occurred in those cases;
- complete configured frontend suite: `177 files / 830 tests passed`;
- the Node-only receipt contract is intentionally outside Vitest's `.test.mjs`
  discovery pattern, preventing a false empty Vitest suite;
- affected frontend routing/LIA contract suite: `5 files / 39 tests passed`;
- rendered intelligence qualification harness: `node --check` passed after
  adding fail-closed checks for available/denied LIA navigation metadata;
- offline synthetic-receipt verifier: `node --test
  frontend/tests/verify-synthetic-intelligence-receipt.contract.mjs` passed `3/3`,
  including exact serving-SHA mismatch rejection, missing permission metadata
  rejection, and complete receipt acceptance;
- changed-file ESLint for LIA route and voice-intent files;
- TypeScript project build (`tsc -b`);
- Vite production build (`2745 modules transformed`);
- Ruff: passed for the affected Beacon/Luminary/LIA source and test trees;
- MyPy: passed for 55 affected source files with missing imports ignored;
- Python compilation for `backend/app` and `backend/tests`;
- `git diff --check`;
- secret/private-key scan: no matches;
- focused server contract regression added for authorized and unauthorized
  navigation, unauthorized explicit next-action suppression, canonical
  audit/readiness route permission binding, and mixed authorized/denied
  route-like next-action handling, and canonical permission precedence for
  known routes with colliding paths.
- direct destination metadata correction was statically compiled and covered by
  the added route-collision regression; Python test execution is unavailable in
  this checkout because no compatible pytest environment is installed.
- empty-destination fail-closed correction was statically compiled and covered
  by an added action-metadata regression; Python test execution remains
  unavailable in this checkout.
- Web LIA/voice navigation regression suite: `3 files / 22 tests passed`;
  TypeScript, Vite production build, and affected ESLint passed after requiring
  permission metadata in the client navigation consumer.

The broader suite and the focused Employee-safe contract suite were rerun after
the latest implementation correction. The final published head is the exact
SHA to review and integrate; subsequent changes are limited to this evidence
record.

Not run or not passed:

- canonical pinned backend pytest environment: not reproducible because the
  configured package index does not provide pinned FastAPI `0.141.1`; the
  compatible Python 3.12 environment is recorded above;
- full repository-wide backend Ruff/MyPy: not run; affected intelligence scope
  was run and passed;
- PostgreSQL-backed Beacon evaluation-history tests were intentionally excluded:
  two tests require the `postgres` service and failed DNS resolution when no
  database infrastructure was admitted;
- five additional PostgreSQL-backed LIA contextual/customer-composition tests
  were observed to require the same unavailable `postgres` service; no test
  assertion failure was observed in that group.
- repository-wide ESLint: not run; the affected changed-file scope passed;
- authenticated browser campaign, PostgreSQL, Redis, Docker, and real All
  County acceptance: intentionally not launched without Reviewer admission.
- The rendered intelligence harness has not been rerun for this successor;
  the prior synthetic receipt remains historical and is not credited to this
  SHA.
- The offline verifier validates a receipt only after a runtime campaign has
  produced it; no new runtime receipt was generated in this environment.

The prior exact-SHA synthetic commercial chain remains historical evidence only:
`7ede9b64fe7e86e79c10a0f198c1680310225f17`, receipt
`docs/quality/synthetic-intelligence-browser-qualification-20261216-7ede9b64/qualification.json`.
It is synthetic-only and does not prove this successor or real company
acceptance.

## Acceptance state

- Beacon implementation: present and governed; exact current authenticated
  commercial qualification remains Reviewer-gated.
- Luminary implementation: present with evidence-backed economic findings and
  explicit incomplete/unavailable states; real-data/operator acceptance remains
  open.
- LIA owner: present with governed retrieval, provenance, limitations and safe
  navigation; this successor closes the navigation authorization gap.
- LIA employee-safe: preserved; no owner fallback or data-scope expansion.
- Commercial qualification: not complete; synthetic evidence and independent
  exact-SHA review are still required before any release promotion.
