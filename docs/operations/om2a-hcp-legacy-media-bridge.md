# Offline HCP legacy media bridge

This bridge is for Laptop Master execution inside approved protected custody. It
does not call HCP or any other provider. It never copies signed URLs into the
staging output and it cannot mutate the legacy custody packet or original
bodies.

Create a mode-`0600` authority file outside Git:

```json
{
  "contract": "hcp-legacy-media-bridge-authority/v1",
  "mode": "PROTECTED_ADMISSION",
  "application_sha": "<40 lowercase hex>",
  "company_id": "<ACP company UUID>",
  "branch_id": "<ACP branch UUID>",
  "provider_company_id": "<HCP provider company ID>",
  "legacy_custody_manifest_sha256": "<64 lowercase hex>",
  "artifact_addendum_manifest_sha256": "<64 lowercase hex>",
  "expected_reference_count": 621,
  "expected_declared_bytes": 3088372246
}
```

Run against a new, nonexistent staging path:

```bash
PYTHONPATH=backend python scripts/hcp_legacy_media_bridge.py \
  --authority /protected/hcp/media-bridge-authority.json \
  --legacy-custody /protected/hcp/open-work-attachment-custody \
  --artifact-addendum /protected/hcp/open-work-artifact-addendum \
  --output /protected/hcp/media-bridge-staging
```

Then perform the current offline reconciliation. Do not use `--recover`; the
bridge stages already-custodied original bodies and no provider request is
needed:

```bash
PYTHONPATH=backend python scripts/hcp_media_recovery.py \
  --references /protected/hcp/media-bridge-staging/approved-media-get-references.json \
  --checkpoint /protected/hcp/media-bridge-staging/media-recovery-checkpoint.json \
  --output /protected/hcp/media-bridge-staging/media
```

Admission remains held unless the recovery receipt reports all 621 references,
exactly 3,088,372,246 recovered bytes, zero unavailable or orphaned entries,
and `custody_complete: true`. The bridge and recovery receipts must be hashed
and independently reproduced against the exact application SHA. Synthetic
qualification uses `SYNTHETIC_QUALIFICATION` with internally consistent small
controls and is never evidence of All County protected acceptance.
