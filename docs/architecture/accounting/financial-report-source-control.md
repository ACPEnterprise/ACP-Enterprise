# Financial report source controls

A financial report can prove its ledger movements against a reviewed source export. The trust decision is the independent approval of a specific mapping and manifest digest. Software verifies the bytes and the complete line match. It cannot establish that a reviewer mapped the original export correctly. Intelligence investigates discrepancies. A matched report alone grants no migration, payment, posting or close authority.

## Evidence preparation

Use a read-only source export and an independently reviewed crosswalk. Never generate the expected movements from the native report under test. Include every posted movement through the company-local end of the selected day, including opening entries and reversals. For a branch, include only its lines. Company coverage includes unassigned lines.

Under the absolute QBO_PRODUCTION_EVIDENCE_ROOT, store the original nonempty export in `ledger-controls-v1/<raw_sha256>.raw` and the canonical mapping in `ledger-controls-v1/<manifest_sha256>.json`. The reader needs no provider connection. Both digests are lowercase SHA-256 over exact file bytes.

The canonical mapping has these fields.

| Field | Value |
| --- | --- |
| contract | accounting-ledger-control/v1 |
| version | Positive integer, increasing within the population key |
| raw_sha256 | Digest of the original export |
| company_id, chart_version_id | Canonical UUID strings |
| branch_id | Canonical UUID string or null for the entire company |
| currency, basis, timezone | Exact functional currency, accounting basis and IANA company timezone |
| through | ISO calendar date |
| movements | Nonempty array of mapped source legs |

Each movement includes source_system, source_type, source_identity, source_digest, posting_rule_version, ordinal, branch_id, effective_date, account_id, code, classification, normal_balance, debit and credit. Ordinal is the integer journal line position. Dates use YYYY-MM-DD. Monetary values use decimal strings with exactly four fractional digits. Sort by source_system, source_type, source_identity and numeric ordinal in that order. Encode with Python `json.dumps(document, sort_keys=True, separators=(",", ":")).encode()` without a trailing newline. The independent fixture in `backend/tests/accounting/test_financial_source_control.py` shows the exact shape.

## Registration and verification

The population key is `<company UUID>/<branch UUID or all>/<YYYY-MM-DD>`. The authorized reconciliation workflow uses the existing POST /api/v1/accounting/source-populations endpoint with source_system equal to the contract, the population key and version, as_of at 23:59:59.999999 company local time including its offset, record_count equal to the number of movements, manifest_digest equal to the canonical mapping digest and evidence_digest equal to the raw export digest.

ACCOUNTING_LEDGER_CONTROL_PINS is the separately controlled JSON dictionary of population keys to approved manifest digests. Registration cannot change a pin. Pin updates require the normal configuration release process. After a correction, a stale pin cannot select an older population. Each movement change requires new reviewed evidence before the new balances can be called reconciled.

The service checks the full scoped history before date-range or account filtering. Only an exact match can report zero variance. Trial balance and balance sheet report reconciliation. Income statement and general ledger show the same verified input coverage with reconciliation marked not_applicable. A match needs no further automated report review. Independent migration review and period-close controls remain separate. Unrelated company exceptions are disclosed separately. A control-specific exception or applicable family or identity hold suppresses matching. Failed verification retains the native numbers with an unknown variance and requires review. A failed company-level control also withholds that evidence from period close. Without a configured pin the preexisting quality rules apply.
