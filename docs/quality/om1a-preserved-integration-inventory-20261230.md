# OM1-A Preserved Integration Inventory — 2026-12-30

Laptop Master (`01a28145-03a2-7b03-bcc9-0a8f767f5f50`) is the sole integration and deployment authority. The following non-protected candidates are preserved for explicit candidate comparison; none should be assumed deployed without ancestry and runtime verification.

| Domain | Candidate | Handoff ref | Qualification / dependency |
| --- | --- | --- | --- |
| LIA / Luminary / Beacon | `c0d8d114c4262940892bbddb2a45d002cc80ab0b` | `origin/release/intelligence-beta-consolidated-2` | Backend/frontend/static/Alembic gates passed; owner-authenticated acceptance remains required. |
| Luminary module | `03d5efa57f0bac5b79d3963b7b74076be438095c` | `origin/work/luminary-module-completion-1-authority` | Read-only economics; source evidence and owner policy remain partial. |
| Beacon operations | `e3c00ab0d2a847cc3af3243386af4fcc64d30a30` | `origin/work/beacon-beta-operational-acceptance-5` | Owner-operability workflow documented; real authenticated owner acceptance pending. |
| Revenue / Estimates / Price Book | `85ee928827f814f860f94b487194ba0910daf23d` | `origin/handoff/om1a-revenue-pricebook-composition-85ee9288` | Hosted qualification passed; active catalog and direct-invoice policy gates remain. |
| Native pricing engine | `be11198f67c6106be0b131f42779c87b137c098e` | `origin/work/om1b-native-pricing-engine-final-qualification-20261129` | Static/isolated qualification passed; browser/Linux acceptance and current-baseline composition pending. |
| Auth/security | `9be2eef645cdce172c360969a2c55afb7e8dca78` | `origin/work/om1a-auth-security-baseline-qualification` | Auth/security qualification passed; current Laptop Master ancestry must be verified. |
| Infrastructure parity | `d8e4dde87b7cf68115a5da1623c47d25c071cbb1` | `origin/work/om1c-qualification-infrastructure-parity` | PostgreSQL, Redis, network and backup/restore evidence passed; current integration unverified. |
| Release tooling | `3cd1371804bf5f9e0a4d81cb9ccfb2a2767c1416` | `origin/work/om1d-release-qualification-tooling` | Hardened release runner and pristine DB qualification passed. |
| Static gates | `5ead760c6195d97a1b9fb41c36cef13e411d785c` | `origin/work/om1e-repository-release-gate-cleanup` | Ruff/MyPy/format gates passed; current composition unverified. |
| Customer desktop UI | `c2066c6452d11470a3853e3fe5d8639d46fe56c0` | `origin/handoff/product-customer-operational-ui-c2066c64` | Qualified customer UI candidate; current Beta ancestry unverified. |
| Mobile navigation | `b9f25e26a5d905db0789d2cb42fb2fe9106e5e7f` | `origin/work/om1b-mobile-navigation-regression-recovery` | Focused/full frontend tests passed; browser sandbox and stale hosted artifact blocked acceptance. |

All refs are private GitHub handoffs in `https://github.com/ACPEnterprise/ACP-Enterprise`. Laptop Master must independently fetch, compare ancestry, resolve migrations, and qualify against its current integrated baseline before admission.
