# QBO Evidence → Beacon / Luminary / LIA Intelligence Handoff

Status: `INTELLIGENCE_OPERATIONAL_GOVERNED_EXCEPTIONS_ACCOUNTING_ADMISSION_PENDING`

Scope: read-only Intelligence interpretation of protected QBO evidence. No
acquisition, provider write, accounting post, payment, banking activation,
native financial mutation, deployment, or OM2B assignment was performed.

Beacon, Luminary, and LIA are not blocked by pending accountant decisions.
They operate on the measured source exception with governed limitations. The
separate Accounting admission lane remains pending because the fresh
population is not yet reconciled to the historical contract and the 77
payments remain unresolved.

## Custody and source identity

| Evidence | Value |
|---|---|
| Company | All County Plumbing and Leak |
| Realm | `9130357972400696` |
| Cutoff | November 19, 2026 |
| Run | `qbo-production-allcounty-20261216T200709Z` |
| Fresh manifest SHA-256 | `0f3c62dab4c70e0439ac263aab66000e4b6ceb1781c32cb98cc2707ab10ae18c` |
| Bounded manifest SHA-256 | `739b33d14795f0097cc88d4f5a510b37bdc8b36138a4ce936bf8fb38869d4d2b` |
| State manifest SHA-256 | `0d8cae4e87d64d1397cf73b1aad9906e8f65262010caae4eba602c378ce4b888` |
| Relationship count | `5,338` |
| Relationship digest | `ba535af59fd99cb235c608084783f6723e4e5d8ec773772018b46f731ec6a343` |
| Record reconciliation artifact SHA-256 | `5b16285bab221077ce35b904c368da35f91516a200e889cffb321565cbd2894c` |
| Accountant exception register SHA-256 | `be0c87eee33a9aa0f23263bce7704391c0bf04317034b58e62a4f374f6a3f5d7` |
| Fresh manifest volume | `acp-beta-qbo-production-evidence-fresh-20261216` |

## Reconciliation findings

The prior 20,702-record archive and 20,748-record bounded evidence differ by
46 records:

| Record family | Difference |
|---|---:|
| Customers | +5 |
| Deposits | +14 |
| Invoices | +15 |
| Items | +4 |
| Payments | +8 |

The fresh November 19 bounded acquisition contains **20,864 records**. It must
not be forced into the historical 20,748-record contract.

Fresh control discrepancy:

- Unlinked payments: `77`
- Unlinked payment total: `$108,114.91`
- Historical control: `73` payments totaling `$85,414.91`

The admission packager correctly failed closed because its legacy contract
requires 20,748 records and the historical A/R controls. No replacement
admission package was fabricated. This fail-closed Accounting result does not
disable read-only Intelligence detection, analysis, or assistance.

## Intelligence disposition

Beacon should expose this as a source/reconciliation exception, not as a
financial conclusion. The finding should identify the changed population,
unlinked-payment count/value, source cutoff, custody digests, and accountant
review action. It must not infer recovered revenue, loss, or cash impact from
the discrepancy.

Luminary may explain that authoritative QBO reconciliation and A/R control
comparison are incomplete. It must preserve the distinction between measured
unlinked-payment evidence and any unproven economic cause. Economic and cash
health conclusions that depend on the unresolved population remain partial or
unavailable.

LIA may compose the Beacon/Luminary explanation and direct the authorized user
to the normal accountant review/reconciliation workflow. It must preserve the
cutoff, evidence digests, uncertainty, and blocked admission state. It must not
claim that QBO is reconciled or that the 77 payments are errors until provider
IDs and accountant disposition establish that fact.

## Accounting-lane decisions still required

1. Accountant reconciles the 46-record historical difference using provider IDs
   and custody records.
2. Michael/Lianne/accountant decide whether the fresh 20,864-record snapshot
   supersedes the 20,748-record admission contract.
3. Accountant reviews and dispositions the 77 unlinked payments and updated
   A/R bridge.
4. Authorized release/Operations owner approves updating the admission
   contract and regenerating a candidate-bound admission package.

These decisions govern Accounting admission and economic completeness only;
they are not prerequisites for Beacon detection, Luminary limitation-aware
analysis, or LIA evidence-preserving composition.

## Isolated diagnostic note

The delegated investigation reports an isolated diagnostic-only branch:

- Branch: `work/qbo-diagnostic-environment-label-20261216`
- Commit: `4fc9d767acb16eac221532cacf79d136a35b9c1e`
- Focused tests: `52 passed`

It changes production OAuth diagnostics to record `environment: "production"`
while retaining the compatibility schema label. It was not merged, deployed,
restarted, or applied to Beta, and is outside this Intelligence evidence-only
handoff.

## Receipt status

```text
QBO_EVIDENCE_CUSTODY_VERIFIED = YES (delegated protected custody)
FRESH_POPULATION_RECONCILED = NO
ACCOUNTANT_EXCEPTION_REVIEW_COMPLETE = NO
QBO_ADMISSION_PACKAGE_READY = NO
INTELLIGENCE_OPERATIONAL = YES (Beacon + Luminary + LIA)
BEACON_INTERPRETATION_SAFE = YES (measured exception only)
LUMINARY_INTERPRETATION_SAFE = YES (partial/unavailable where dependent)
LIA_COMPOSITION_SAFE = YES (evidence and limitation preserving)
ACCOUNTING_MUTATION_OCCURRED = NO
QBO_WRITE_OCCURRED = NO
MONEY_MOVEMENT_OCCURRED = NO
```
