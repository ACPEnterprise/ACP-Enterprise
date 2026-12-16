# OM2-B native Payroll qualification checkpoint

Date: 2026-12-16  
Assignment: `OM2-B-NATIVE-PAYROLL-QUAL-20261216`  
Candidate branch: `work/moab-om2-enterprise-browser-20261216`  
Candidate SHA: `8b7791d9c5ff7237423b3c242d7982e25e2e3062`

## Scope and authority

The owner assigned native Payroll qualification to coordinated OM2 execution while
OM1 is offline. Laptop Master retains final integration authority. This checkpoint
does not authorize or report a production deployment, protected Employee mutation,
Payroll payment, provider activation, Accounting posting, filing, money movement,
or financial execution.

The exact baseline already contains the accepted native Payroll implementation and
the patch-equivalent December 1 historical Payroll migration and identity
reconciliation changes. No older Payroll branch was replayed or cherry-picked.

## Isolation

- The candidate worktree was clean before qualification.
- The backend attempt used the repository-pinned Python image identified by
  `backend/Dockerfile`, with the source mounted read-only.
- Locked development requirements were installed inside the disposable container.
- No existing acceptance, historical-recovery, or Accounting container was changed.
- No protected source, provider, production endpoint, or real Employee data was
  supplied to the attempt.

## Bounded backend attempt

The selected regression covered `backend/tests/payroll`, the Payroll/timekeeping
acceptance tests, the Business Economics Payroll adapter, and LIA Payroll readiness.

Observed result:

- 167 passed
- 14 failed
- 59 setup errors
- elapsed time: 95.40 seconds

This is **not** a valid regression result. The one-off container was not attached to
a disposable PostgreSQL service or Compose network. Database-backed fixtures used
the supported hostname `postgres`, which could not resolve in that topology. The
failures and setup errors therefore remain untriaged; they must not be waived or
represented as application defects or passes.

The earlier host-side dependency attempt was also discarded as qualification
evidence: the macOS sandbox prevented the pinned `cryptography==50.0.1` build helper
from acquiring its cache lock, and the host Node version was below the repository's
required `24.22.3`. No dependency pin or security control was changed.

## Capacity hold

Laptop Reviewer closed the heavyweight-admission gate while this bounded backend
stage was running because load exceeded the six-core capacity and free memory
worsened. The already-running stage was allowed to finish. No frontend regression,
image build, application-integration Compose run, or rendered browser stage was
started afterward.

## Required continuation

After Laptop Reviewer re-admits the sole heavyweight slot, rerun the backend suite
inside the repository's disposable Compose topology with PostgreSQL and Redis. Only
after that suite passes should OM2-B run the exact-SHA frontend Payroll regression
under Node `24.22.3` and one disposable authenticated rendered Payroll browser
campaign with:

```text
OM2B_SERVING_SHA=8b7791d9c5ff7237423b3c242d7982e25e2e3062
PAYROLL_BROWSER_ACCEPTANCE=true
```

Acceptance remains fail closed until all selected regressions pass and the rendered
receipt binds to the exact candidate SHA, disposable authentication, tenant
isolation, restart persistence, separate reviewer/approver controls, and disabled
payment/provider/posting boundaries.
