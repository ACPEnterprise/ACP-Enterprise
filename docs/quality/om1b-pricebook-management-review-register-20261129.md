# All County Price Book management review register

Date: 2026-11-29  
Execution identity: OM1-B  
Authority: owner-downloaded Housecall Pro exports  
Lifecycle: **draft only — no activation or deployment authorized**

## Preserved inventory

| Population | Count | Disposition |
|---|---:|---|
| Categories | 50 | Preserve; management may reorganize only through governed revision history. |
| Services | 317 | Preserve exact HCP selling prices and costs as drafts. |
| Materials | 476 | Preserve exact HCP selling prices and costs as drafts. |
| Total items | 793 | Preserve source UUID identity; no duplicate source UUIDs or normalized item codes. |
| Plumbing services | 282 | Pending normal commercial and tax review. |
| HVAC services | 35 | Preserve; pending explicit owner disposition. Do not exclude automatically. |
| Equipment | 0 | No equipment export was supplied; do not infer equipment records. |

Custody and financial totals remain sealed in
`om1b-authoritative-hcp-pricebook-reconciliation-20261128.json`. The normalized
draft digest is
`0f855c8b0bec0354d78904f958901eafd25864e3468ce6827ab8c6f88c217794`.

## Required management decisions

| Review area | Affected records | Required disposition |
|---|---:|---|
| Zero selling price | 39 services; 1 material | Supply an authorized price, explicitly approve zero, or hold inactive. |
| Zero cost | 49 services; 4 materials | Supply verified cost or accept the disclosed missing-cost limitation. Margin is unavailable until cost is verified. |
| Missing source description | 92 | Source name is retained as the draft description and remains flagged; approve or replace with verified language. |
| Missing unit of measure | 331 | Retained as `unspecified`; approve a unit before activation where operationally required. |
| Unrecognized unit | 1 | Original source value is preserved verbatim; normalize only after management review. |
| Missing task code | 80 services | Supply or explicitly accept absence. |
| Missing part number | 109 materials | Supply or explicitly accept absence. |
| Lifecycle state | All 793 | HCP export omitted active/inactive state. No record may be auto-activated. |
| Photographs | All 793 | No photographs were exported. Do not infer image associations. |
| Tax classification | All 793 | Source flags are preserved, but they are not approved TwelveHats tax policy. Accountant/management approval is required. |
| Effective date | All 793 | Approve before any governed price activation. |

Source tax observations are 317 service rows marked false, 379 material rows
marked true, and 97 material rows marked false. These values are evidence for
review only and do not authorize tax treatment.

## Operational controls

- The 793 recovered rows remain draft-only and cannot be selected in an
  Estimate until separately reviewed and activated by an authorized owner.
- Search, category navigation, item-type filtering, source price/cost display,
  and available-cost margin calculations are technically qualified.
- A custom-priced Price Book item may carry a job-specific selling price into an
  immutable Estimate snapshot only when the operator has Estimate-management
  authority and supplies a reason. The override does not alter the published
  Price Book revision.
- Flat-rate items reject custom price overrides.
- LIA remains advisory and cannot publish a price, approve a policy, activate an
  item, or replace missing financial evidence.

## Acceptance state

Automated technical qualification is complete. Protected All County acceptance,
authenticated browser acceptance, price activation, and hosted deployment have
not occurred. Management review remains open for every issue above.
