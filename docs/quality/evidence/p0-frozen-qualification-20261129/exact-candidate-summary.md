# Frozen candidate qualification summary

Date: 2026-11-29

## Immutable identities

- Application candidate: `add2f4d66b10c8741a39d88b15635ed1f009594c`
- Application handoff: `handoff/p0-allcounty-operational-integration-20261129`
- Verified remote handoff SHA: `add2f4d66b10c8741a39d88b15635ed1f009594c`
- Migration head: `d9f5h7j1l3n5`
- Migration lineage digest: `cdc322074ef3e296858186d3aa2ebfbea11db4c4d239e8ea37a23401f564eb54`
- Machine-generated release packet digest: `41b156e69a624b53cebef86ab81dfe2bf1e6a72d5b057ecab288e6d9616e29dc`
- Machine-generated evidence-seal digest: `e41d8e6415e4154b23deef2dc5033a35f9b3d7d309558d99b875a777f294da33`

## Exact-candidate results

- Backend: `4145 passed, 19 skipped, 56 warnings`.
- Frontend: `176` test files passed; `821` tests passed; lint, typecheck and production build passed.
- Mobile: `20` suites passed; `163` tests passed; lint and typecheck passed.
- Ruff: `backend/.venv/bin/ruff check backend scripts` passed; `ruff format --check backend scripts` reported `1715 files already formatted`.
- MyPy: no issues in `1025` source files.
- Git diff check: passed.
- Migration lineage: `225` revisions, one head, no schema drift reported.

The backend skips are protected HCP/QBO custody tests whose sealed packages are not mounted in this local qualification environment. They are disclosed in the sealed packet and are not treated as passes.

## Protected and hosted gates

The exact candidate was not deployed or mutated into the hosted runtime during this qualification. Candidate-bound protected backup, restore, rollback, post-deployment authenticated browser acceptance, tenant-isolation smoke, and independent review remain `NOT YET EXECUTED` in the sealed packet. The release decision is therefore not authorization for deployment.

The currently observed hosted runtime remains separately preserved and is not attested here as the exact candidate. Its observed image identities were:

- Frontend: `sha256:03ecfc1f1b7b85f8437106b2ff11657ea87fe161794df4ebe41848ef2c4f5da9`
- Backend: `sha256:861e254bd07df10b4d9227d09a0466425d5ac4a850b2fccb001f423d21358e1a`
- PostgreSQL: `sha256:cf78e76683b9ca8c5733cbbdce6c9262b45b6767934dd0a95e671f9a0fc20685`
- Redis: `sha256:ff02b58f971e7d7d156a1267e283fcbbeee91773b6aa36c49dac28ecfe28eadf`

The hosted database was observed as `acp_allcounty_working`, role `acp_app`, migration head `x3y5z7a9c1e4`; the role was not superuser or `BYPASSRLS`, and forced-RLS evidence was observed. These observations do not substitute for exact-candidate protected qualification.

## Reproduction

From the frozen application checkout:

```sh
backend/.venv/bin/ruff check backend scripts
backend/.venv/bin/ruff format --check backend scripts
backend/.venv/bin/mypy backend/app backend/scripts
scripts/qualify-backend-tests --python backend/.venv/bin/python -ra backend/tests
(cd frontend && npm run lint && npm run build && npm run test:run)
(cd mobile && npm run lint && npm run typecheck && npm run test -- --runInBand)
```

The sealed `qualification-packet.json` and `evidence-seal.json` in this directory are the machine-generated qualification record. The evidence branch contains no application implementation changes.
