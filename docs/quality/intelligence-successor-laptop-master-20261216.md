# Intelligence Successor — Laptop Master Admission

Status: `READY_FOR_MASTER_REVIEWER_ADMISSION`

This is the exact read-only successor handoff for Laptop Master. It completes
the Intelligence lane without waiting for historical accountant decisions and
without deploying, mutating QBO, posting Accounting, moving money, or
restarting Master's heavyweight runtime.

## Candidate identity

| Field | Value |
|---|---|
| Candidate worktree | `/private/tmp/intelligence-successor-yQNWzi` |
| Branch | `work/intelligence-successor-laptop-master-20261217` |
| Final successor branch tip | `b086c92f5c76213c938989e313cbfacdd8bed61b` (`Register access agreement models for Alembic`) |
| Laptop Master base | `f373eac212e18b8dc09495a7b7068b02c9479a6e` |
| Source implementation branch tip | `3f91695c0cfff2377921d14e8337d1acb9172fca` |
| Checkpoint recovered | `8352db84997f6d0ed732e8b32c0e5402259bd411` |
| Selected QBO/Intelligence implementation commits | `28` plus one admission handoff commit |
| Laptop Master working ref | `f373eac212e18b8dc09495a7b7068b02c9479a6e` |
| Laptop Master published origin ref | `3d415c07f4438bbb0cdd93bbf7c6a78f3798457c` |
| Laptop Master consolidated published ref | `14f7171da8d77f36255c0019c89bc1c65a5da5c0` |
| Protected customer-management ref | `48f3911f20f8945f0fc183844363999e6d6c9d00` |
| Reviewer ref | `28a1abe7c5b715812d19d71538155fe6e7d237bf` |
| Admission PR | `#578` ready for review — `https://github.com/ACPEnterprise/ACP-Enterprise/pull/578` |
| Superseded oversized PR | `#577` closed; no merge |

The working Master ref is three commits ahead of its published origin ref.
That divergence is disclosed so Master can choose the correct base without
silently losing or duplicating Master work. Master must verify the final
branch tip and its tree against this document before admission; no implicit
merge or deployment is authorized.

## Delivered implementation

- Beacon detects the latest digest-bound QBO population/payment exception and
  reports the measured 77 payments / `$108,114.91` against the historical
  73 / `$85,414.91` control without inferring loss, recovered revenue, or cash
  impact.
- Luminary preserves partial/unavailable economic conclusions where the
  unresolved A/R bridge or payment population is required, while continuing
  evidence-based analysis elsewhere. It now consumes the validated QBO register
  directly and emits a measured `SOURCE_READINESS` governed-exception finding.
- LIA composes Beacon/Luminary evidence, cutoff, custody digests, uncertainty,
  and the safe accountant review destination. Its Accounting retrieval now
  includes a permission-scoped QBO register pointer with explicit no-mutation
  limits; unavailable destinations expose no usable path and available
  destinations carry server permission metadata.
- The QBO workspace and HCP/QBO financial-reconciliation route remain
  read-only, provider-identity-bound, digest-bound, and exception-preserving.
- Historical population differences and unresolved accountant classifications
  remain governed exceptions. They do not classify the Intelligence
  department as blocked.

## Qualification evidence

- Clean successor backend QBO/HCP/Beacon focused run: `39 passed, 7 skipped`;
  skips are environment-gated cases and no assertion failed.
- QBO Intelligence adapter regression: `48 passed, 7 skipped`, including
  digest-bound Beacon reuse, Luminary governed-exception output, and LIA
  permission-scoped evidence retrieval.
- Final Alembic metadata correction: access-agreement models are registered in
  the migration environment; the targeted QBO/Beacon/Luminary/LIA suite is
  `14 passed` on the final successor tip.
- Direct Beacon/Luminary/LIA sweep: `442 passed`; seven database-backed setup
  cases remain host-environment errors because Docker service `postgres` is not
  resolvable from the host shell.
- Clean successor frontend suite: `169 files, 784 tests passed`.
- TypeScript/Vite production build, Python compilation, and `git diff --check`
  passed.
- The current Master-side synthetic browser receipt was independently verified
  with the successor's receipt verifier: status `PASS`, authenticated and
  synthetic-only, tenant isolation `PASS`, and Beacon → Luminary → LIA chain
  `PASS`. Receipt serving SHA is `7a4bba6aed635e68115fefbef80e04f5bf73f4e6`;
  this is synthetic evidence, not the successor SHA and not All County
  acceptance.
- The source implementation lineage also carries the previously recorded
  broader Intelligence qualification; the clean successor qualification above
  is the admission evidence for this narrow branch.
- Synthetic receipt contract: `3/3 passed` (exact SHA, navigation permission
  metadata, and fail-closed rejection cases).
- Disposable assembled application acceptance: `PASS` for authentication,
  tenant isolation, protected-principal lifecycle, least privilege, restore,
  and application integration.
- The live browser runner was corrected for an explicitly unrequired access
  agreement. Its current disposable rerun was not promoted because the
  disposable backend was OOM-killed during navigation; the exact disposable
  project, volumes, credentials, and artifacts were removed. No All County
  browser acceptance is claimed.

## Master admission procedure

1. Verify the branch tip, clean tree, checkpoint ancestry, and the exact
   implementation diff from the candidate baseline. Confirm no protected or
   Master container is owned by this worktree.
2. Run the repository-pinned Intelligence/frontend qualification in Master's
   approved disposable environment. Treat unavailable `postgres` host setup
   as an environment limitation; do not weaken tests or modify protected
   runtime resources to bypass it.
3. Admit the protected QBO handoff read-only, including fresh manifest
   `0f3c62dab4c70e0439ac263aab66000e4b6ceb1781c32cb98cc2707ab10ae18c`,
   bounded manifest
   `739b33d14795f0097cc88d4f5a510b37bdc8b36138a4ce936bf8fb38869d4d2b`,
   state manifest
   `0d8cae4e87d64d1397cf73b1aad9906e8f65262010caae4eba602c378ce4b888`,
   and the recorded reconciliation/exception-register digests.
4. Bind HCP provider company
   `f8b460b4-e08c-4437-abc0-f8fd17ad8966` explicitly; never substitute the
   ACP Company UUID. Verify the cross-source route returns disclosed
   exceptions and mutation authority `none`.
5. Reviewer records protected-runtime admission separately. Accountant
   decisions remain an Accounting admission gate only; they are not required
   to enable Beacon, Luminary, or LIA.

The executable protected-runtime gate is:

```sh
PYTHONPATH=.:backend python3 -m backend.scripts.qualify_protected_intelligence_admission \
  --evidence-root /run/qbo-custody \
  --expected-source-manifest-sha256 0f3c62dab4c70e0439ac263aab66000e4b6ceb1781c32cb98cc2707ab10ae18c \
  --expected-register-sha256 be0c87eee33a9aa0f23263bce7704391c0bf04317034b58e62a4f374f6a3f5d7
```

Admission is valid only for `PASS_PROTECTED_QBO_INTELLIGENCE_ADMISSION`.
The current preview mount was run through this gate and correctly returned
`BLOCKED_SOURCE_UNAVAILABLE`; it contains the older archive but no complete
bounded production packet. The qualifier never writes the evidence root or
performs financial work.

## Reviewer stop conditions

Reject admission if a manifest digest is changed, the evidence root is
mounted writable, a provider identity is inferred, a historical exception is
discarded, a destination lacks permission metadata, an unavailable
destination exposes a path, or any code path gains payment/A/R/Accounting/QBO
write authority. Do not promote the current synthetic evidence as All County
acceptance.
