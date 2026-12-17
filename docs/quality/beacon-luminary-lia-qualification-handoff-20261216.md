# Beacon / Luminary / LIA Qualification Handoff

Status: `SUPERSEDED_BY_CURRENT_QBO_INTELLIGENCE_SUCCESSOR`

This packet is documentation-only and is based on the preserved published
implementation line. It does not deploy, start a qualification campaign, stop
containers, mutate data, or claim owner acceptance.

The canonical current handoff is
`docs/quality/intelligence-successor-laptop-master-20261216.md` at the current
QBO Intelligence successor branch tip. This older packet remains preserved for
historical qualification context; its candidate SHA, runtime instructions,
and pending claims must not be treated as current admission evidence.

## Exact candidate and authority

| Item | Exact value |
|---|---|
| Published predecessor preserved | `a5c944fba4031fe0d8cdfe3edbf8a4eb36e577fa` |
| Current implementation/handoff base | `ed570af7de78c693b35d02fc67cdd209b162ed59` |
| Candidate branch | `work/beacon-luminary-lia-qualification-handoff-20261216` |
| Protected authority | `48f3911f20f8945f0fc183844363999e6d6c9d00` |
| Protected merge-base | `48f3911f20f8945f0fc183844363999e6d6c9d00` |
| Protected relationship | `0 behind / 760 ahead` |
| Laptop Master | `3d415c07f4438bbb0cdd93bbf7c6a78f3798457c` |
| Laptop Reviewer frozen ref | `28a1abe7c5b715812d19d71538155fe6e7d237bf` |
| Latest MOAB browser coordination ref | `45ea8d39100919e0631fe76c2623356de86a1e3c` |

The original published successor remains immutable. This handoff is a new
documentation successor; Laptop Master must review and choose whether to
consume it. No merge into Laptop Master was performed.

Exact verification from a clean checkout:

```sh
git fetch origin --prune
EXPECTED=ed570af7de78c693b35d02fc67cdd209b162ed59
PROTECTED=48f3911f20f8945f0fc183844363999e6d6c9d00
test "$(git rev-parse HEAD)" = "$EXPECTED"
test "$(git merge-base HEAD "$PROTECTED")" = "$PROTECTED"
test "$(git rev-list --left-right --count "$PROTECTED"...HEAD)" = "0 760"
git diff --check "$PROTECTED" "$EXPECTED"
git show --no-ext-diff --stat --oneline "$EXPECTED"
```

## Qualification prerequisites

Reviewer admission is required before the following runtime work. The
qualification environment must provide:

1. A disposable PostgreSQL service reachable as `postgres`, with the current
   candidate migrations applied and a single current Alembic head.
2. Disposable Redis reachable as `redis`.
3. The sanctioned application acceptance compose environment from the current
   protected-compatible checkout, with synthetic-only data and no All County
   data.
4. An authenticated synthetic owner credential file outside the repository,
   mode `0600`, plus demo and foreign Company IDs. Credentials must not be
   committed or printed.
5. A runtime serving exactly `ed570af7de78c693b35d02fc67cdd209b162ed59`.
6. Reviewer confirmation that the browser campaign is allowed and that its
   receipt/artifacts may be retained in the approved evidence location.

The pinned backend environment is only partially available locally. A
read-only inspection of both existing synthetic backend images verified the
exact runtime pins `fastapi==0.141.1` and `python-multipart==0.0.31` in each
image. Neither image contains the development qualification tools `mypy`,
`pytest`, or `ruff`. The configured package index exposes lower versions for
the missing pins (`mypy==1.19.1` at most in this environment), and the local
pip cache contains no wheels. No version was substituted and no qualification
claim was weakened. Reviewer/CI must provide the approved exact-pin artifact
source or cache for the development gate before backend pytest can be credited.

When admitted, install only the repository pins:

```sh
python -m pip install --require-hashes -r backend/requirements-dev.txt  # if the approved lock/hash source supplies hashes
# Otherwise use the approved exact-pin artifact mirror/cache specified by Reviewer.
python -m pytest -q backend/tests/beacon backend/tests/luminary backend/tests/lia
```

The PostgreSQL-dependent groups that must not be silently omitted are:

```text
backend/tests/beacon/test_evaluation_history.py
backend/tests/lia/test_contextual_intelligence_program_2.py
backend/tests/lia/test_customer_context_composition.py
backend/tests/lia/test_customer_context_qualification.py
backend/tests/lia/test_customer_job_realworld_retrieval.py
backend/tests/lia/test_operational_intelligence_program_3.py
```

The final list should be resolved by the admitted test collection; the files
above are the known database-dependent intelligence groups from the prior
qualification record.

Verified runtime image evidence (read-only, no service was started):

```text
twelvehats-synthetic-intelligence-84548-backend:
  fastapi 0.141.1; python-multipart 0.0.31; mypy/pytest/ruff not installed
twelvehats-synthetic-intelligence-71283-backend:
  fastapi 0.141.1; python-multipart 0.0.31; mypy/pytest/ruff not installed
```

## Authenticated browser qualification

The existing rendered-only harness performs no API setup and requires an
exact serving SHA. Reviewer should run it only against a disposable synthetic
runtime:

```sh
chmod 600 "$CREDENTIALS"
export OM2B_SERVING_SHA=ed570af7de78c693b35d02fc67cdd209b162ed59
export SYNTHETIC_LIA_QUESTION='Explain this Beacon finding using the current evidence and identify the safe next action.'
node frontend/tests/synthetic-intelligence-onboarding-browser.mjs \
  "$BASE_URL" "$CREDENTIALS" "$RECEIPT" \
  "$DEMO_COMPANY_ID" "$FOREIGN_COMPANY_ID" "$DEMO_COMPANY_NAME"
node frontend/tests/verify-synthetic-intelligence-receipt.mjs \
  "$RECEIPT" "$OM2B_SERVING_SHA"
```

The credential file is a private JSON file containing only the admitted
synthetic owner email/password. Do not put it under the repository. The receipt
must prove authentication, synthetic-only scope, demo tenant success, foreign
tenant denial, Beacon → Luminary → LIA evidence identity, Beacon evidence in
LIA composition, and permission-bearing or pathless denied navigation.

### Browser scenario set

Each scenario is independently accepted only when the rendered UI, network
observations, screenshot/artifact digest, and receipt identify the exact
serving SHA.

| ID | Scenario | Pass criteria |
|---|---|---|
| B-01 | Beacon operational exception | Owner sees an overdue Appointment, paused Job, or past-due Invoice finding with fact, interpretation, recommended action, evidence, provenance, limitations, priority, and drill-down. |
| B-02 | Beacon financial exception | A supported financial signal is shown with exact amount/sign/period/source. Missing evidence is `UNAVAILABLE`/`NOT EVALUATED`, never zero or invented impact. |
| B-03 | Beacon lifecycle | Review, acknowledge, snooze, ownership, history, expiry, and reappearance behavior follow the server lifecycle; no client-only priority or recommendation engine is used. |
| L-01 | Luminary business brief | Owner can inspect Revenue Production, Economic Contribution, Required Economic Burden, Economic Health, Cash Health separation, period/as-of, drivers, and evidence coverage. |
| L-02 | Luminary reconciliation discrepancy | A known synthetic discrepancy is labeled with the source pair, cutoff/period, evidence digest, affected decision, and normal remediation path. It is not converted into an unexplained dollar claim. |
| L-03 | Luminary incomplete evidence | Missing payroll, material, accounting, marketing, owner compensation, or fixed-burden evidence is explicit; no missing row becomes complete, zero, or an actionable fabricated amount. |
| A-01 | Owner LIA | Ask “What needs my attention?”, “How are we doing?”, “What do you know and what is missing?”, “Explain this Beacon finding”, and “Explain Luminary”. Answers retain evidence, as-of, limitations, and safe action metadata. |
| A-02 | Office workflow | Authorized office user can ask customer/job/appointment/employee-readiness questions and receives only permitted context plus normal UI destinations. |
| A-03 | Technician workflow | Assignment-scoped technician can ask about My Day, assigned Jobs, customer/job context, materials/history where authorized, and next clarification; no owner economics or unrelated customer data appears. |
| A-04 | Management workflow | Owner/manager can compare supported periods, inspect findings, open evidence, and receive recommendations without autonomous mutation or unsupported causality. |
| C-01 | Three-system chain | Beacon finding → accepted Luminary briefing/finding → LIA explanation. Receipt proves source identities, digests, as-of, limitations, and Beacon evidence count in LIA composition. |
| S-01 | Permission fail-closed | Denied owner/admin action has `available=false`, no usable path, required permission and reason; malformed client payload cannot create navigation. |
| S-02 | Employee isolation | Employee-safe route is default-deny, Company/Branch and assignment scoped, uses only allowlisted field destinations, and never falls back to owner LIA. |
| T-01 | Tenant isolation | Demo Company succeeds; foreign Company returns 401/403 and no foreign evidence, recommendation, Luminary result, or LIA context is rendered. |
| F-01 | Financial fidelity | Currency, sign, percentage, count, period, uncertainty, evidence authority, and unavailable states are exact. Counts never become dollars; cash/AR does not become economic health. |
| F-02 | No mutation | Browser run demonstrates read/explain/navigation assistance only. No appointment, job, customer, payment, pricing, accounting, or payroll mutation is executed. |

## Independent acceptance criteria

Laptop Reviewer independently verifies:

- candidate SHA, protected ancestry, clean diff, and no unapproved files;
- pinned dependency source/cache and complete backend test collection;
- database schema/migration state and database-dependent tests;
- exact serving SHA in the browser receipt and verifier output;
- tenant isolation, permission denial, evidence chain, and artifact custody;
- no deployment, production mutation, credentials, or All County acceptance claim.

Product A independently verifies:

- owner and office-manager task completion without engineering/SQL/terminal
  instructions;
- Beacon actionability and non-sensational priority;
- Luminary clarity, reconciliation explanation, and explicit uncertainty;
- LIA wording, navigation destinations, and role-appropriate workflows;
- the three-system handoff is understandable and does not duplicate authority.

Laptop Master consumes only the reviewed successor after both reviews and the
normal release gate. This branch does not merge, deploy, or interrupt Master.

## Founder acceptance instructions

Use the admitted synthetic owner account only. Open Mission Control/Command
Center, Beacon, Luminary, and LIA in that order:

1. Open Beacon and inspect one operational and one financial exception. Confirm
   evidence, source, period, limitation, priority reason, and drill-down.
2. Open the linked Luminary explanation. Confirm measured facts are separated
   from interpretation and possible/unproven causes.
3. Ask LIA: “What needs my attention?”, “How are we doing?”, “What do you
   actually know?”, “What are you missing?”, and “What should I do next?”
4. Follow one available action and test one denied action. A denied action must
   explain why and expose no usable path.
5. Confirm amounts, signs, percentages, counts, dates, evidence status, and
   as-of values match the source surfaces.
6. Record PASS/FAIL with receipt path, screenshot name, and exact SHA. Do not
   use this synthetic run as All County acceptance.

## Office-manager acceptance instructions

Using the admitted office role, verify customer lookup, open Jobs, Appointment
context, employee readiness, and missing-information guidance. Ask LIA what is
blocking a workflow and where the normal UI supplies the missing evidence.
Confirm the user cannot open owner-only economics, Beacon administration, or
unrelated Company/Branch data. Record one positive workflow and one denied
workflow with the exact rendered route and receipt evidence.

## Docker environment custody and restart handoff

Read-only inspection found both synthetic environments. No checkpoint, stop,
pause, removal, or compose teardown was performed.

| Environment | Frontend | Backend | PostgreSQL | Redis | Custody |
|---|---|---|---|---|---|
| 84548 | running, healthy | exited `137` | running, healthy; volume `twelvehats-synthetic-intelligence-84548_acceptance-postgres` | running; volume ID `8d788923094685431d058cc854c394598f1701eed83178ea4fc00e8b7214fdc0` | Compose project `twelvehats-synthetic-intelligence-84548`; backend/frontend config points to the Master checkout; DB/Redis compose metadata points to a temporary sidecar directory. |
| 71283 | running, healthy | exited `137` | running, healthy; volume `twelvehats-synthetic-intelligence-71283_acceptance-postgres` | running; volume ID `8e01ac64771572fa5208d060e4808a83da37f4fb3a8f1cd32bcb632cbb2c3f96` | Compose project `twelvehats-synthetic-intelligence-71283`; backend/frontend config points to the Master checkout; DB/Redis compose metadata points to a temporary sidecar directory. |

The backend exit code `137` means the service is not currently a valid live
qualification runtime. The running database and Redis volumes are custody
artifacts, not proof that their associated backend state is restartable for the
current candidate. Reviewer must confirm ownership of both projects, the
temporary compose files, image digests, volumes, and synthetic credentials
before any lifecycle action.

### Reviewer ownership confirmation required

Reviewer should explicitly confirm, in the handoff record:

- owner/custodian for projects `84548` and `71283`;
- whether the Postgres volumes may be retained, checkpointed, or stopped;
- image/config digests and the exact candidate SHA represented by each;
- whether the data is synthetic-only and whether it may be restarted;
- approved evidence destination and retention period.

Until that confirmation exists, neither environment is classified as
authorized-to-stop. They are currently `RUNNING_PARTIAL / BACKEND_EXITED_137`.

### Restart instructions (Reviewer-authorized only)

Do not execute these instructions from this handoff. After ownership and
custody approval, use the recorded compose project/config and its private
environment file, verify the candidate SHA and image digests, then restart the
backend service through the approved compose project:

```sh
# Reviewer fills these from the custody record; do not guess paths or secrets.
cd <approved-compose-working-directory>
docker compose --project-name twelvehats-synthetic-intelligence-84548 \
  --env-file <approved-private-env-file> \
  -f <approved-compose-file> up -d backend

docker compose --project-name twelvehats-synthetic-intelligence-71283 \
  --env-file <approved-private-env-file> \
  -f <approved-compose-file> up -d backend
```

Before use, verify `docker inspect` shows the approved image digest, the
expected read-only/synthetic configuration, healthy Postgres and Redis, and a
backend health response serving the exact candidate SHA. If the reviewer
instead authorizes retirement, the reviewer owns the separate checkpoint/stop
procedure; this lane does not execute it.

## Current disposition

- Implementation: available on the preserved line.
- Lightweight frontend, static, receipt-contract, and prior affected backend
  evidence: recorded in the existing qualification ledger.
- Exact-pinned backend qualification: blocked by unavailable approved package
  artifacts; no substitutions made.
- Authenticated browser qualification: pending Reviewer runtime admission and a
  live backend; no new receipt is claimed.
- PostgreSQL/Redis qualification: pending admitted runtime; no heavyweight
  campaign launched.
- Commercial/All County acceptance: not claimed.

This packet is ready for Laptop Reviewer to admit the exact dependency source,
database runtime, browser campaign, and custody decision.
