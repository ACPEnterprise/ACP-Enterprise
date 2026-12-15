# MOAB Enterprise Capability Register — 2026-12-14

This register is bound to the current integration checkpoint and is updated only
from reproducible evidence. “Operational acceptance” means an authenticated
workflow was completed through the rendered application; unit tests, API health,
archives, and source inspection do not satisfy that field.

Current checkpoint: `989e89d08046083067fc345862a124b8ba5557bb`

Qualified disposable migration head: `h9j1l3n5p7r9`

Current branch: `integration/p0-final-correction-recovery-20261127`

Deployment state: **not deployed by this workstream**. The protected Beta and
existing local environments remain unchanged.

## Exact-checkpoint evidence

The following evidence was executed against `989e89d08046083067fc345862a124b8ba5557bb`.
It is the current basis for this register; earlier receipts are not silently
reused as exact-candidate release evidence.

| Evidence | Result | Receipt / identity |
| --- | --- | --- |
| Supported disposable PostgreSQL/Redis integration harness | PASS | Project `acp_application_acceptance_17297`; loopback PostgreSQL `15434`, frontend `18182`; cleanup verified |
| Authenticated payroll browser workflow | PASS | Rendered browser acceptance in the disposable runtime |
| Authenticated revenue-cycle browser workflow | PASS | Rendered Price Book → estimate → invoice/payment acceptance in the disposable runtime |
| Protected authentication, authorization and tenant isolation | PASS | Exact-harness protected-principal and cross-tenant checks |
| Fresh-session readback and principal lifecycle | PASS | Exact-harness fresh-session/revocation checks |
| Backup and isolated restore | PASS | Exact-harness restore of 442 public tables |
| Enterprise operating-day scenarios | PASS | 199 scenario tests through the supported disposable backend harness |
| Phase-1 integrated business simulation | PASS | 16 assertions, zero unexplained variance, unauthorized actions rejected; receipt `8e0381bcf768e267901af7e790bd23128e0280ad5661e83c82ecd2ef3e0ac636` |
| Backend qualification | PASS | `4178 passed, 19 skipped`; skips are custody-dependent HCP/QBO gates |
| Frontend qualification | PASS | 177 files / 825 tests and production build |
| Migration graph | PASS | Single head `h9j1l3n5p7r9`; lineage digest `8c33fb10753ecbd5c755069bf8be25154dc86e9227989b7a8989ac1ed0001aa7` |
| Local enterprise release qualifier | NOT RELEASED | 26 PASS, 0 FAIL, 0 BLOCKED, 19 NOT YET EXECUTED; packet digest `ea26b3f5d4682ec3b9af8868282780239441153e27bd2101e694be967295997b` and seal `e89947aab29251e2d5806048afddffcc24b7314151bb74c6a8a528d22b4fed19` |

The remaining release gates are explicit: independent Laptop Reviewer
qualification, hosted/preview and post-deployment checks, custody-dependent
HCP/QBO evidence, full enterprise authenticated browser coverage beyond the
two exact-harness browser workflows, and owner visual acceptance. No hosted
deployment or external-provider operation was performed by this workstream.

| Department / capability | Actual capability at checkpoint | Verified deficiency or gate | Priority | Assigned owner | Implementation status | Browser qualification | Deployment | Remaining blocker |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Customer management and history | Customer search and history components exist; default roster ordering is now alphabetical | Full enterprise customer lifecycle still needs consolidated browser run | P0 | Laptop Master / James | Corrected | Partial; disposable API/readback PASS, rendered lifecycle pending | Not deployed | End-to-end UI create/edit/search/readback |
| CSR and call intake | CSR intake and customer/job orchestration are implemented | Consolidated authenticated mutation/readback is not yet bound to this SHA | P0 | James | Existing, under review | Pending exact-SHA run | Not deployed | Browser persistence evidence |
| Scheduling and dispatch | Scheduling, reschedule/cancel, assignment and dispatch routes exist | Full rendered 30-day boundary workflow remains open | P0 | James | Existing, under review | Disposable API/readback PASS; UI pending | Not deployed | Browser workflow packet |
| Technician mobile / My Day | Technician and My Day routes/tests exist | Physical-device/mobile acceptance remains distinct from desktop tests | P0 | James | Existing | Partial | Not deployed | Exact-SHA mobile browser/device evidence |
| Jobs and field completion | Job lifecycle and field evidence paths exist | Integrated customer-to-cash run remains pending | P0 | James | Existing | Partial | Not deployed | Integrated browser simulation |
| Price Book and estimates | Price Book and estimate components exist | Activation, estimate creation and revision readback need exact-SHA verification | P0 | James | Existing | Revenue-cycle browser PASS in disposable harness | Not deployed | Independent reviewer and UI packet |
| Invoicing and payment recording | Invoice/payment routes and operational AR contracts exist | Real-money/provider actions remain prohibited; synthetic browser evidence must be bound to final SHA | P0 | Wegener / James | Existing | Revenue-cycle browser PASS; provider actions gated | Not deployed | Independent reviewer and UI packet |
| Accounts receivable / payable | AR/AP modules and reconciliation contracts exist | Accounting exception decisions remain held for authorized review | P0 | Wegener | Existing | Partial | Not deployed | Exception register and browser reports |
| Banking and reconciliation | Banking workspace and historical reporting components exist | Live provider activation is disabled; disconnected and historical states need final browser proof | P0 | Wegener | Existing | Partial | Not deployed | Authenticated report/navigation run |
| Accounting / GL / statements | Historical accounting and reporting implementation exists | No financial posting; full report reconciliation and AP/AR evidence remain gates | P0 | Wegener | Existing | Partial | Not deployed | Source-bound report acceptance |
| Employee management / onboarding | Employee, membership, role and onboarding surfaces exist | Lianne and full roster need exact consolidated browser verification | P0 | Gauss | Existing | Partial | Not deployed | Authenticated roster and permission evidence |
| Payroll / commissions / timekeeping | Payroll checkpoint includes calculation, timekeeping handoff, historical reconciliation safeguards, and exception-blocked handoff | Native end-to-end payroll, 709-check reconciliation, checks/pay statements and accounting close remain incomplete | P0 | Laptop Master / payroll lane | In progress | Disposable payroll browser PASS; department release pending | Not deployed | Independent exact-SHA and real-input gates |
| Inventory and materials | Inventory/material and purchasing modules exist | Enterprise browser boundary run pending | P1 | Gauss | Existing, under review | Partial | Not deployed | Synthetic lifecycle evidence |
| Marketing / lead attribution | Marketing and pipeline routes exist | Full workflow qualification not yet bound to this SHA | P1 | Gauss | Existing, under review | Pending | Not deployed | Browser workflow evidence |
| Business reporting / dashboards | Mission Control, economics, Luminary and Beacon routes exist | Historical/native/source coverage must be distinguished; no unavailable-as-zero reporting | P0 | Gauss / Wegener | Existing, under review | Partial | Not deployed | Multi-period source-backed verification |
| Company administration | Company, branch, access and policy administration exist | Tenant and permission negative tests must be included in exact-SHA packet | P0 | Gauss | Existing | Partial | Not deployed | Authenticated negative testing |
| Permissions and security | Role, membership, RLS and fail-closed contracts exist | Reviewer qualification and hosted evidence remain external gates | P0 | Gauss / Laptop Reviewer | Existing | Partial | Not deployed | Independent security packet |
| Beacon / Luminary / LIA intelligence | Beacon and Luminary evidence paths exist; LIA answer feedback now uses the governed backend feedback contract without business-record mutation | No exact-SHA authenticated browser demonstration yet for condition detection → analysis → explanation/action assistance | P0 | Laptop Master / intelligence lane | LIA corrected; Beacon/Luminary under review | Route tests and backend evidence contracts pass; browser chain pending | Not deployed | Synthetic commercial scenario and owner visual acceptance |
| Historical migration / reconciliation | HCP, QBO and payroll source-backed paths exist | Source exceptions must remain quarantined and every family needs current application accessibility evidence | P0 | Laptop Master / all lanes | In progress | Partial | Not deployed | Record-level consolidated reconciliation |
| Platform reliability / integrations | Reliability, idempotency, provider-gate and recovery contracts exist | Healthy Redis, infrastructure restore and external provider gates remain separate | P0 | Laptop Master / Gauss | Existing | Disposable Redis, security, RLS and isolated restore PASS | Not deployed | Independent reviewer and infrastructure evidence |

## 2026-12-15 current-branch reconciliation

The historical register above remains preserved as the `989e89d0` checkpoint
record. The active checkout has since advanced and is not a release candidate:

- Current branch: `work/payroll-commission-mixed-compensation-20261214`
- Current checkout: `1ef03f613611a5b660045e76d5e69436238ad19e`
- Deployment: **not deployed**; no production or protected Beta mutation was performed.
- Frozen review candidate: `989e89d08046083067fc345862a124b8ba5557bb` remains immutable.
- Previously recorded exact-SHA receipts for `a867a0a4` and earlier candidates remain
  historical evidence and are not silently promoted to the current SHA.

The browser-launch infrastructure is the last completed qualification layer in
the queue. Its receipts demonstrate isolated disposable-browser launch,
mock-keychain/basic-password-store handling, unique loopback ports, diagnostics,
and cleanup. The next incomplete acceptance matrix is **Golden Workflow #001 —
the full rendered customer-call-to-job-profitability path**.

The existing 100-scenario rendered receipts do not close that matrix for the
current branch: they are candidate-bound to earlier SHAs and/or use the prior
API-seeded customer/scheduling path. The composite harness is available, but no
100-scenario composite campaign receipt is bound to `1ef03f61`. Accordingly no
Golden #001 or #002 credit is claimed.

### Exact evidence required for the next matrix

For each of 100 materially distinct synthetic scenarios, the immutable packet
must contain:

1. A rendered authenticated customer call/intake, customer create or historical
   retrieval, service-location create/readback, booking, draft-job create,
   activation, dispatch assignment/readback, technician itinerary/job readback,
   clock-on, estimate/LIA context, material issue, completion, invoice/payment,
   and profitability readback.
2. Durable identifiers for every resulting customer, location, appointment, job,
   dispatch assignment, estimate, invoice, payment, material issue and job
   performance record, with fresh-session readback from the UI.
3. Scenario dimensions proving material diversity (service category, customer,
   technician, compensation, schedule, pricing, inventory, payment method and
   profitability outcome), plus tenant, role/session and exact serving SHA.
4. Redacted rendered artifacts/screenshots and a manifest with hashes; any
   API-only mutation, stale serving SHA, duplicate scenario, missing readback or
   missing artifact hash is a failed scenario, not a skipped pass.
5. The governing accounting contract for those same records: source-event
   identities, admitted job-profitability and commission evidence, source-posting
   receipts, balanced ledger readback and unexplained variance per scenario.

Only after all 100 composite rendered receipts and their accounting evidence are
complete can Golden #001 be credited and Golden #002 proceed. The next concrete
action is therefore to run the composite campaign against `1ef03f61` in the
supported disposable authenticated browser runtime, then reconcile each receipt
before advancing the queue.

## Release rule

No row is promoted based solely on implementation or automated tests. A
departmental scope becomes releasable only when its exact integrated SHA has
passing regression evidence, authenticated browser evidence, data/tenant
checks, and an explicit deployment decision. External provider operations,
financial posting, payroll execution, and production mutations remain disabled.

