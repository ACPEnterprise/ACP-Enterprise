# P0 All County operational baseline

Status: frozen for independent qualification

- Application/source candidate: `1681f5c88d01a8310d7cd1b2474efbb6f7857233`
- Handoff branch: `handoff/p0-final-correction-recovery-6783a78`
- Hosted URL: `https://beta.twelve-hats.com`
- Hosted frontend image: `sha256:03ecfc1f1b7b85f8437106b2ff11657ea87fe161794df4ebe41848ef2c4f5da9`
- Hosted backend image: `sha256:861e254bd07df10b4d9227d09a0466425d5ac4a850b2fccb001f423d21358e1a`
- Hosted schema: `x3y5z7a9c1e4`
- Database role: `acp_app`; forced row security: enabled
- Protected checkpoint: `checkpoints/operational-integration-20261129/checkpoint.json`
- Checkpoint SHA-256: `0efebf487ab57e1d7fb8d31fb3abb41494b9914ffd08dbaf8ec3a235624e951a`

The hosted runtime is unchanged at the database and backend layers. The
frontend artifact contains the qualified mobile navigation correction and CSR
dispatch correction. HCP and QuickBooks evidence, mounts, credentials,
permissions, backup, restore, and rollback remain preserved.

## Contribution disposition

- CSR/dispatch `e03b7d...`: integrated and frontend-qualified.
- Revenue/Swipe-Pay `ac8756b...`: handoff preserved; provider activation disabled.
- Price Book `84b34c...`: preserved as gated evidence; protected/browser acceptance remains open.
- Chase `0cb8235...`: not integrated; migration and protected provider gates remain open.
- Payroll `fb24a9...` / `6b3797...`: preserved as synthetic protected-acceptance preparation only.
- Keith `ca0b89...`: not integrated; exact parent lineage is incompatible with this baseline.

No external provider writes, payments, payroll execution, notifications, or
database migration were performed.
