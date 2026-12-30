# OM1-B authoritative catalog recovery — 2026-12-30

Status: recovered locally; import and activation remain governed integration work.

## Active source contract

The exclusive active catalog sources are the owner-supplied `Plumbing Parts
Price List.xlsx` and `Plumbing Services List.xlsx`. They were found in
`/Users/michaelbfouse/Downloads/` (not on the Desktop path reported in the
directive). The original All County Break-Even and Flat-Rate workbooks remain
authoritative for calculation methodology only. HCP catalogs and selling prices
are historical evidence and are not fallback sources.

The read-only custody facts are:

| Source | SHA-256 | Bytes | Records | Unresolved |
| --- | --- | ---: | ---: | ---: |
| `Plumbing Parts Price List.xlsx` | `f3a24c1c3579b7f7ee562906a234daa5a31b17ce65ff24a5a95178103ec5c878` | 162,576 | 849 | 37 |
| `Plumbing Services List.xlsx` | `42ea3e7f91d1b8536f07e84d9509b36dfc3ebfc1b4eef1265a4b3c1363c872a4` | 58,688 | 591 | not applicable |

The 812 material rows with reference prices are owner-authorized standard
reference prices. The 37 unresolved material IDs are preserved individually by
the manifest validator and must remain unresolved; they must not be treated as
zero. Actual acquisition cost is a separate inventory/COGS input.

## Implementation boundary

`backend/scripts/inspect_authoritative_catalogs.py` provides a dependency-free,
read-only XLSX custody and count manifest. It does not import records, activate
prices, or commit workbook contents. The application must select catalog rows by
tenant and active-source manifest, and must reject HCP catalog rows as pricing
fallbacks. Services with no material assembly remain estimable only when LIA
collects the required materials and quantities in the estimating workflow.

## Integration handoff

Laptop Master must provide the authoritative baseline corresponding to reported
Beta `0bd1863b299c630cb167069c8c73d564589cbede` before a migration successor is
constructed. The preserved OM1-B pricing candidate is
`be11198f67c6106be0b131f42779c87b137c098e`. No migration was merged and no
price was activated in this recovery step. If network access remains unavailable,
this document and the validator are the local recovery package; the exact
remote publication step remains an owner-authorized action.
