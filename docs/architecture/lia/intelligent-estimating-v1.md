# LIA intelligent estimating contract v1

This contract makes the permanent ownership boundary executable in
`app.lia.intelligent_estimating`:

- management owns pricing, compensation, contractual-language, approval, and
  sales policies;
- Luminary calculates operating and cash-flow break-even, financial minimums,
  management thresholds, recommended prices, and upper recommended prices;
- Beacon supplies measured sales pace, technician capacity, conversion, and
  collection evidence;
- LIA interprets complete, current evidence, asks for missing job facts,
  recommends approved options, and coaches without changing authority;
- the technician selects and executes within granted authority.

LIA has `mutation_authority = none`. A revenue shortfall is evidence, never a
reason to cross the Luminary financial minimum. Missing, stale, conflicting, or
unapproved inputs suppress the price envelope rather than producing a guess.
The illustrative $9,950 / $9,450 / $10,555 example is test data proving that an
input envelope is preserved; it is not a formula or product default.

## Required pricing evidence

The v1 gate requires operating break-even, cash-flow break-even, fixed expenses,
debt repayment, required revenue, current sales pace, labor, material,
commission and processing cost, technician capacity, historical Estimate
conversion, and cash-collection timing. Every fact carries source, observation,
state, and SHA-256 evidence identity. Luminary's management-approved policy and
calculation digests are mandatory.

The allowed order is:

`minimum financially acceptable <= management approval threshold <= recommended <= upper recommended`.

A proposed price below the financial minimum is rejected as financially
unacceptable. A proposed price outside the authorized negotiation band requires
management review. No code in this module publishes a price.

## Approved Estimate language

The clause contract supports scope, exclusions, warranties, payment terms,
concealed conditions, change orders, restoration, permitting, customer
responsibilities, and acceptance. Each clause is content-addressed, versioned,
and management-approved. Mandatory clauses are always included. Unanswered
job-specific applicability questions remain explicit. Once accepted, the
rendered clause snapshot is immutable even if the library later changes.

Persistence, management UI, and Estimate-rendering integration remain a future
authorized implementation. The v1 contract prevents those layers from adopting
mutable free text or silently replacing accepted language.

## Upsell, coaching, and learning

Complementary and Good/Better/Best associations must be management-approved,
condition-backed, nonduplicate, and meet the supplied incremental-profit floor
after labor, material, and commission cost. LIA does not invent a condition or
recommend an item already in the job.

Technician progress keeps booked, completed, and collected revenue separate.
Commission amounts keep projected, earned, approved, and payable states
separate, and financial detail is permission-scoped.

Learning observations retain recommendation, immutable Estimate, outcome,
actual cost, collection timing, and realized-profit evidence. Only verified,
complete outcomes are admissible. Admission never changes a policy or published
price automatically; management oversight remains required.

## Integration contract

- Luminary provides a signed/digested `LuminaryPricingEnvelope`; it remains the
  only calculation authority.
- Beacon evidence uses existing measured operational contracts; LIA does not
  query around tenant or role scope.
- Price Book provides the selected item/version and immutable commercial
  snapshot.
- Estimates persist the Price Book snapshot and the accepted language snapshot.
- Workforce supplies authorized technician identity and capacity.
- Payroll supplies only approved commission-policy evidence and state; LIA does
  not calculate payable payroll.

No real All County financial input has been added to this contract. Until those
inputs and policies are verified, LIA must report the missing gate and fall back
to an already approved Price Book price.
