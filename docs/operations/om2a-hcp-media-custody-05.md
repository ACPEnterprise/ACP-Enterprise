# OM2-A HCP media custody recovery tooling

This assignment adds deterministic attachment reconciliation and a resumable,
GET-only recovery command for Laptop Master to run inside approved protected
custody. It preserves attachment, Job, Customer, timestamp, filename, content
type, content digest, and artifact relationships. Missing bodies and orphaned
media remain explicit; neither is treated as confirmed source absence.

The command accepts a protected reference manifest and checkpoint, restricts
retrieval to the approved HTTPS attachment host and paths, writes artifacts and
atomic checkpoints with private modes, and emits a secret-free summary receipt.
It never invokes an HCP mutation method. Signed URLs remain only in protected
inputs and are represented by hashes in reconciliation evidence.

Checkpoint metadata is not accepted as body custody. Every claimed artifact is
reopened without following a final-path symlink and its byte count and SHA-256
are recomputed from the local body. The receipt separates downloaded bodies,
locally reverified bodies, and metadata-only entries whose bodies are absent or
do not match. A custody-complete result additionally requires manifest-bound
`expected_reference_count` and `expected_declared_bytes` controls to reconcile;
without both controls the result remains incomplete even if every checkpoint
entry has a locally matching body.

Example inside protected custody:

```bash
umask 077
PYTHONPATH=backend python scripts/hcp_media_recovery.py \
  --references /protected/hcp/attachment-references.json \
  --checkpoint /protected/hcp/media-recovery-checkpoint.json \
  --output /protected/hcp/media-recovery \
  --recover
```

Implementation qualification uses synthetic metadata only. No protected HCP
packet, signed URL, credential, or media body was available or recovered on
OM2-A, and this work is not actual All County source acceptance.

## December 16 exact-baseline qualification

This correction was composed in the isolated
`work/moab-om2-protected-history-20261216` worktree descended from exact
baseline `8b7791d9c5ff7237423b3c242d7982e25e2e3062`. It also incorporates the
reviewed fail-closed identity controls from `f57bc162`, without importing that
commit's accounting, banking, frontend, or payroll changes.

Synthetic qualification on Python 3.12 produced 57 passing HCP source-history,
identity-recovery, successor-reconciliation, population-reconciliation, and
quarantine tests. Focused Ruff check, Ruff format check, MyPy, and Git diff
checks passed. Negative controls prove that absent, same-size altered,
truncated, and symlinked bodies cannot inherit `RECOVERED` status from checkpoint
metadata; a downloaded body is reopened and reverified before it is classified
as downloaded custody.

One broader durable-application test was not qualified in this light lane
because its configured PostgreSQL host `postgres:5432` was unavailable outside
the reserved database campaign. That environment dependency does not alter the
57-test synthetic result and remains an explicit integration qualification
gate. Protected acceptance still requires the governed 621-reference,
3,088,372,246-declared-byte packet and actual authorized bodies or provider
absence evidence.
