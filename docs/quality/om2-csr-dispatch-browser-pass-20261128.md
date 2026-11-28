# OM2 CSR and Dispatch Rendered-Browser Acceptance — 2026-11-28

## Verdict

**100% PASS** in the isolated, disposable working-company qualification environment.

This supersedes the browser-environment failure recorded for checkpoint `27fbb845ad63afd902436a2fc823a602cf10a0cf`. That checkpoint and its evidence remain preserved.

## Qualified candidate

- Branch: `work/om2-csr-scheduling-dispatch-p0`
- Candidate implementation commit: `e03b7d583c73a392a84e5488ccc9bb47fecabf02`
- Browser image: `mcr.microsoft.com/playwright:v1.57.0-noble`
- Browser image digest: `sha256:3bed4b1a12f2338642f3d8cba28e291deef3c66bd4a964bbeb3e57bbff511dbd`
- Browser: Playwright Chromium 143 in an isolated Linux container
- Application: production frontend/backend images with PostgreSQL and Redis, exposed only through the disposable Compose network and loopback port
- Fixture classification: synthetic, isolated, non-production

## Rendered workflow demonstrated

An authenticated CSR used rendered controls to:

1. Create an active synthetic customer.
2. Add its service location.
3. Record the customer-reported service request.
4. Create and activate `JOB-000002`.
5. Schedule `APT-000002`.
6. Open the daily Service Board.
7. Select the eligible synthetic technician.
8. Confirm the governed dispatch assignment.

A separate authenticated technician browser session then verified the same customer, appointment, and job in My Day. Independent CSR and technician browser contexts verified the records again after backend and frontend restart.

The existing rendered navigation gates also passed eight CSR workspaces and the technician My Day gate after restart.

## Defect corrected

Compact CSR intake created a new customer as `prospect`, but authoritative service-request admission requires an `active` customer. The resulting browser workflow created the customer/location and then failed booking as “not found.” The intake now creates the explicitly confirmed customer as `active`; the focused regression test asserts this lifecycle contract.

The Service Board browser expectation was also aligned with the current consolidated workspace contract (`Service Board`, `Schedule`, and `Dispatch`).

## Qualification results

```text
PASS authenticated HTTP workflow, reschedule, dispatch board, and My Day
PASS rendered CSR mutation workflow (APT-000002 / JOB-000002)
PASS fresh CSR browser readback
PASS fresh technician browser My Day readback
PASS post-restart CSR and technician browser persistence readback
PASS existing CSR rendered navigation gate (8 checks)
PASS existing technician rendered My Day gate
PASS BookCustomerWorkPanel focused frontend tests (7 passed)
PASS authenticated CSR/dispatch backend integration test (1 passed)
PASS operations service backend tests (6 passed)
PASS production frontend build and health check
PASS Python syntax, Ruff, Node syntax, and git diff checks
```

The backend tests ran in a disposable container derived from the already-qualified backend image. Test-only `pytest` packages were installed inside that ephemeral container; no shared Python environment or application dependency pin was changed.

## Evidence digests

```text
a7d005ad5e74d8a40c943f7a2eefa43464a7ad3fa8e8e45ede98e70a7834a4fd  browser-mutation-state.json
1dfebbd33ff4ccb0438b1c6c9e7e04003ae5b94c99fe7b1431d11889eaef28e8  csr-rendered-final.json
fcbd84f7c7cc1aed808d13ad6d77f796946d919ee4df9357c11afa57a200d064  technician-rendered-final.json
```

Credentials and browser artifacts remain mode-restricted in temporary isolated custody and are not committed.

## Safety

No hosted All County company, historical HCP record, QuickBooks record, real customer notification, deployment, or protected database was accessed or modified. This handoff authorizes integration review only; it does not authorize deployment.
