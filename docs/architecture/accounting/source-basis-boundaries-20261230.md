# Accounting, Banking, and Luminary Source-Basis Boundaries

**Status:** repository-evidence control record  
**Recorded:** 2026-12-30  
**Branch:** `release/beta-operational-lineage-20261229`  
**HEAD:** `b61df923`  
**Custody:** repository evidence only  
**Mutation authority:** none

## Control objective

Keep Accounting, Banking, Luminary, and LIA financially useful without promoting incomplete or differently based evidence to authoritative fact. This record supplements the evidence-quality register at `docs/quality/accounting-luminary-evidence-quality-register-20261230.json`.

## Authority planes

| Plane | Permitted meaning | Current repository state |
|---|---|---|
| Native Accounting | Posted-ledger facts with an admitted accounting basis, period, scope, and integrity state | Not established by the sealed recovery archive |
| QBO/manual source archive | Source-backed preliminary evidence and reconciliation input | Sealed through 2026-11-19; explicitly `accepted_as_native_accounting: false` |
| Operational AR | Invoice open balances, payment identities, unapplied payments and credits | Available in separate populations; crosswalk remains unresolved |
| Banking/settlement | Bank-feed or settlement observations | Source/unposted evidence; not current cash or posted expense truth |
| Luminary | Deterministic planning and interpretation of admitted inputs | Useful for preliminary assessment; not certified accounting or reconciled cash |
| LIA | Authorized explanation and coordination of structured results | Must preserve the authority and limitation labels of each underlying result |

## Preserved QBO discrepancy

The sealed repository artifact records **73 unlinked payments totaling $85,414.91**. The latest protected acquisition reported by the owner records **77 unlinked payments totaling $108,114.91**. The latest acquisition is not present in this repository checkout, so the change is preserved as governed exception `FIN-REC-2026-12-30-001`.

The current branch must not:

- replace the sealed artifact with the reported figures;
- infer the four additional records or the `$22,700.00` difference;
- post, delete, relink, net, or otherwise mutate payments;
- represent the latest population as repository-verified.

Closure requires a protected acquisition manifest, custody digest, record-level identity/amount/date comparison, duplicate analysis, unapplied-status comparison, and explicit period/basis confirmation.

## Basis rules for current consumers

1. The Luminary source P&L is an accrual-basis projection for the sealed source period and may be annualized. It is not a current calendar-year actual unless the period and source completeness support that claim.
2. Luminary cash planning may use a collected-revenue proxy, but it must not be labeled a reconciled bank balance or authoritative cash-flow statement.
3. Invoice totals, collections, settlements, deposits, and native accounting recognition are distinct events. No layer substitutes for another.
4. The AR snapshot must be labeled with its source cutoff. Aging against today’s date does not make a historical snapshot current.
5. Bank-feed amounts marked unposted, pending, duplicated, or source-only cannot establish current cash, posted expenses, or reconciliation closure.
6. Account-list debt balances may support planning, but absent payment terms and principal/interest allocation must remain explicitly incomplete.
7. Owner-confirmed assumptions remain planning inputs and must not overwrite historical source records.

## Operating disposition

Accounting recovery, banking evidence, Luminary planning, and deterministic LIA explanation may continue in read-only mode. The 77-payment discrepancy, AR bridge, historical aging basis, and current cash authority remain open exceptions. No provider write, financial mutation, posting, payment, filing, remittance, or deployment is authorized by this record.
