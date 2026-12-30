# OM1-B real catalog pricing qualification — 2026-12-30

Candidate under test: `357779f491ed1ee46544d9747b85a8c8a11127a2`

## Isolated evidence

The qualification harness reads the two owner-supplied workbooks from local
custody without importing or activating records. It verifies 849 material
records, 812 priced standard-reference costs, 37 explicit unresolved costs, and
591 service records. Ten real service IDs were priced with actual catalog
identities: `SVC-247`, `SVC-098`, `SVC-130`, `SVC-315`, `SVC-041`, `SVC-089`,
`SVC-167`, `SVC-039`, `SVC-318`, and `SVC-249`.

Qualification result: **8 passed**. Coverage includes multiple labor classes,
single and crew labor hours, three markup boundaries, quantity extension,
material-specific fixed-price override, minimum service charge, deterministic
rounding, unresolved material failure, and rejection of a legacy HCP source.
The contract keeps standard reference cost separate from acquisition cost and
returns draft or incomplete output only.

## User interface

The owner pricing workspace now exposes an editable material-markup matrix in
advanced assumptions. Blank rows remain unknown. Submitted policies remain
versioned drafts until the existing approval gate is satisfied; no selling price
is activated.

## Remaining acceptance boundary

Frontend browser/unit execution is pending because this worktree has no
installed `vitest` executable. Laptop Reviewer or Laptop Master must run the
frontend suite in the supported environment and reconcile this candidate with
the authoritative integration baseline before any protected migration or Beta
operation.
