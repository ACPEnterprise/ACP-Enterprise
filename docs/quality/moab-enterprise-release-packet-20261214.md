# MOAB Enterprise Release Packet — 2026-12-14

## Frozen candidate

- Application / tooling SHA: `989e89d08046083067fc345862a124b8ba5557bb`
- Branch: `integration/p0-final-correction-recovery-20261127`
- Migration head: `h9j1l3n5p7r9`
- Migration lineage digest: `8c33fb10753ecbd5c755069bf8be25154dc86e9227989b7a8989ac1ed0001aa7`
- Protected baseline SHA: `4d39818b57856434fba5e2272302b4950e529bec`
- Contract: `enterprise-release-qualification/v3`
- Deployment: not authorized or performed by this workstream

## Executed evidence

All items below are non-production and candidate-bound.

- Supported disposable PostgreSQL 16 / Redis 7 ACL integration harness: PASS.
  Project `acp_application_acceptance_17297` used loopback PostgreSQL port
  `15434` and frontend port `18182`; owned resources were cleaned up.
- Authenticated rendered payroll workflow: PASS.
- Authenticated rendered revenue-cycle workflow: PASS.
- Protected authentication, authorization, tenant isolation and RLS: PASS.
- Fresh-session readback and acceptance-principal lifecycle: PASS.
- Backup and isolated restore: PASS, 442 public tables restored.
- Enterprise operating-day scenario set: 199/199 PASS through the supported
  disposable backend harness.
- Phase-1 business simulation: PASS, 16/16 assertions, zero unexplained
  variance, unauthorized actions rejected. Receipt digest:
  `8e0381bcf768e267901af7e790bd23128e0280ad5661e83c82ecd2ef3e0ac636`.
- Backend suite: `4178 passed, 19 skipped, 55 warnings`. The skips are
  custody-dependent HCP SOURCE.4 and QBO sealed-archive checks, not converted
  into passes.
- Frontend suite: 177 files / 825 tests PASS; production build PASS.
- Backend Ruff, format, MyPy, dependency pin, pip check and pip-audit gates:
  PASS.
- Mobile runtime dependency audit: PASS. Development-only mobile toolchain
  advisories remain outside the shipped-runtime audit and are not concealed.
- Local enterprise qualifier: 26 PASS, 0 FAIL, 0 BLOCKED, 19 NOT YET EXECUTED.
  Qualification packet digest:
  `ea26b3f5d4682ec3b9af8868282780239441153e27bd2101e694be967295997b`.
  Seal digest:
  `e89947aab29251e2d5806048afddffcc24b7314151bb74c6a8a528d22b4fed19`.

## Capability disposition

The application and backend contracts for customer management, CSR, scheduling,
dispatch, technician My Day, Price Book, estimates, invoicing, payments,
accounting, payroll, banking, Beacon, Luminary and LIA are present and covered
by the exact-candidate regression or operating-day evidence above. The exact
authenticated browser acceptance currently demonstrated is limited to the
payroll and revenue-cycle workflows in the disposable runtime. This packet
does not claim full enterprise browser acceptance for every department.

## Not yet qualified

1. Independent Laptop Reviewer qualification has not been executed in this
   session; no reviewer PASS is claimed.
2. Hosted/preview, post-deployment, commissioning and production-like checks
   remain unexecuted. No deployment or external-system mutation occurred.
3. Nineteen local release-profile checks remain `NOT YET EXECUTED`, including
   environment-specific database, presigning, preview/post-deployment and
   commissioning checks.
4. HCP SOURCE.4 and sealed QBO custody checks remain skipped because the
   protected source custody was not made available to this workspace.
5. Full authenticated browser coverage for customer lifecycle, dispatch/My
   Day, banking, accounting, payroll department completion, and the complete
   Beacon → Luminary → LIA commercial demonstration remains pending.
6. Physical mobile-device acceptance and owner visual acceptance remain
   pending.

## Safety decision

**Decision: FROZEN FOR INDEPENDENT REVIEW; NOT RELEASED.**

The packet is suitable for Laptop Reviewer to reproduce in the supported
disposable environment. It is not a deployment authorization, owner acceptance,
or claim of enterprise operational completion. Financial postings, payroll
execution, provider activation, communications and external mutations remain
disabled.
