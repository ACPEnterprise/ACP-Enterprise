# All County workbook formula recovery 1

Status: source bytes verified read-only on OM1; deterministic parity implemented; no price activated

## Custody and identity

The sources were inspected in place under the owner's Desktop custody folder.
They were not copied into the repository and the audit did not modify their
bytes or metadata.

| Source | Bytes | Modified (America/New_York) | SHA-256 | Disposition |
|---|---:|---|---|---|
| `All_County_Break_Even_Calculator.xlsx` | 25,930 | 2026-05-02 15:52:39 -0400 | `1ea3d5dcb27ca6d6347d1d9db9246309b917ed7d66af0ddcdeaed6e9dfdca090` | Exact owner-supplied identity. This is newly registered source evidence in this repository. |
| `All_County_Flat_Rate_Price_Book.xlsx` | 71,150 | 2026-05-02 16:43:22 -0400 | `8dd5afbfba930cc88d32cc6ff7fd3e25525215593b2003c1471f8e6e0759cb45` | Exact match to the previously registered Build 1 source hash and size. |

The break-even workbook actually contains six worksheets: `README`,
`Calculator`, `Scenarios`, `Sensitivity`, `Benchmarks`, and
`Selling Rate Calc`. The five-sheet owner identification omitted `Selling Rate
Calc`; the bytes and digest nevertheless match the supplied identity.

The repeatable, standard-library-only audit command is:

```sh
python3 scripts/audit_pricing_workbooks.py \
  "$HOME/Desktop/ACPL docs/All_County_Break_Even_Calculator.xlsx" \
  "$HOME/Desktop/ACPL docs/All_County_Flat_Rate_Price_Book.xlsx"
```

It emits every formula coordinate, exact formula text, cached value, dependency
reference, named range, byte size, modification time, and SHA-256 to stdout. It
writes nothing. The proprietary output is evidence to retain outside Git.

## Complete formula inventory

The break-even workbook contains 95 formulas. Its three defined names are
`BillableHrs=Calculator!$D$59`, `BreakEvenRate=Calculator!$D$66`, and
`TotalCost=Calculator!$D$64`.

The dependency chain is:

```text
annual wage = hourly wage * paid hours
burden lines = annual wage * applicable rate
direct labor = sum(wage and burden lines)
truck cost = sum(annualized truck lines)
shared overhead per truck = sum(shared expense / truck count)
billable hours = work hours - PTO - holidays - training - drive - callbacks - idle
annual cost per truck = direct labor + truck cost + allocated overhead
break-even labor rate = annual cost per truck / billable hours
selling labor rate at a selected gross margin = break-even rate / (1 - margin)
```

`Scenarios` applies fixed ±15% changes to total cost and billable hours, then
divides by 70%, 75%, or 80% complements. `Selling Rate Calc` repeats the
break-even division for margins from 10% through 50%. `Sensitivity` is a static
value grid rather than formulas. `Benchmarks` contains static, uncited planning
assumptions; none is admitted as a verified industry norm.

The flat-rate workbook contains 2,478 formulas across 22 worksheets and 25
defined-name entries: eight business names and 17 sheet-local print-title
entries. The governing business names are:

```text
SellingRate = Settings!$B$7
MinJob = Settings!$B$8
DiscPlus = Settings!$B$12
DiscPremier = Settings!$B$13
AfterMult = Settings!$B$14
MarkupTable = Markup!$A$5:$B$16
ItemsTable = 'All Items'!$A$3:$F$220
CodeList = 'All Items'!$A$3:$A$220
```

The 218 service rows use four normalized formulas, accounting for 872 formula
cells:

```text
standard = IF(
  ISNUMBER(explicit_override),
  explicit_override,
  MAX(
    MROUND(
      labor_hours * SellingRate
      + IF(material_cost > 0,
           material_cost * VLOOKUP(material_cost, MarkupTable, 2, TRUE()),
           0),
      5),
    MinJob))
plus = MROUND(standard * (1 - DiscPlus), 5)
premier = MROUND(standard * (1 - DiscPremier), 5)
after_hours = MROUND(standard * AfterMult, 5)
```

The category distribution is 10 Service Calls, 13 Drain Cabling, 11 Hydro-Jet
and Camera, 15 Sewer Repair, 16 Water Heater Install, 7 Tankless, 16 Water
Heater Repair, 20 Toilets, 27 Faucets and Showers, 11 Disposals, 18 Water
Service, 13 Leak Detection, 11 Outdoor and Backflow, 10 Sump and Ejector, 10
Repipe, and 10 Gas. `All Items` contains 1,308 direct reference formulas;
`Quick Reference` contains 192 direct references; `Quote Builder` contains 83
lookup, quantity, subtotal, and total formulas. `Settings` has 11 formulas and
`Markup` has 12 display formulas. Together these enumerate all 2,478 formulas.

The recovered twelve-tier material schedule starts at costs 0.01, 1.01, 3.01,
10.01, 25.01, 50.01, 100.01, 250.01, 500.01, 1,000.01, 2,500.01, and
5,000.01 with respective multipliers 10, 8, 6, 5, 4, 3.5, 3, 2.5, 2.2,
1.85, 1.65, and 1.5. This is verified historical owner methodology, not a
globally applicable default and not an activated tenant policy.

## Native parity and owner objectives

`app.pricing_intelligence.engine.workbook_break_even_rate` replays the verified
Calculator dependency chain. It keeps desired owner salary as the first primary
management objective and requires the separate overhead input to exclude owner
compensation. This corrects the workbook's easy double-counting failure mode.

`app.pricing_intelligence.engine.workbook_flat_rate_candidate` replays selling
labor rate, approximate tier lookup, material extension, nearest-five rounding,
minimum job, override, member discount, and after-hours ordering. It produces a
draft historical-method candidate only.

The historical `Target Gross Margin` input is deliberately separate from the
owner's desired company-wide net operating profit after salary. Luminary solves
the required company revenue and contribution from the owner salary and net
profit target. The historical pricing margin can remain a governed service
pricing policy, but it is never implicitly copied from the net-profit answer.
Beacon capacity and admitted historical conversion evidence constrain
commercial feasibility. LIA explains the deterministic results, risks, and
alternatives; it does not perform arithmetic or publish prices.

## Historical defects and limitations

The native implementation preserves formula equivalence where useful and
fails closed around these limitations:

- The flat-rate workbook's configured break-even labor rate is 233.12 while the
  recovered break-even workbook's cached result is 181.031294452347. The files
  are separate revisions or scenarios; the engine does not silently reconcile
  them.
- Truck payment and truck depreciation are described as alternatives, but the
  formula sums both when both are populated. Native input validation must make
  the basis explicit.
- Owner salary sits inside shared overhead in the workbook. Native calculations
  supply it from the primary owner objective and prohibit it in the remaining
  overhead pool.
- Marketing and bad debt are modeled as fixed annual overhead even though notes
  describe revenue-dependent percentages. Commissions and payment processing
  are absent. Native equations solve price-dependent costs in the denominator
  to avoid double counting.
- The historical 30% is a labor-price gross-margin scenario, not proof of a 30%
  job gross margin and not a company net operating profit target.
- One aggregate material cost selects one markup tier. Component-by-component
  markup, freight, waste, quantity breaks, supplier effective dates, tax, and
  equipment/subcontractor/permit/restoration costs are not modeled.
- Tier boundaries create discontinuities. A one-cent cost change can select a
  materially different multiplier.
- An explicit override bypasses both the calculated value and minimum-job
  floor. Native overrides therefore require separate management review.
- Discounts and after-hours amounts are rounded independently after the
  standard price. Stacked discounts and holiday pricing are not represented in
  the service-row formulas.
- Workbook benchmark and calibration text has no cited source, definition date,
  sample, or methodology. It remains an unverified planning assumption and is
  excluded from the governed benchmark table until independently sourced.
- The flat-rate workbook has no cached formula results. Parity is established
  from exact formula text, named ranges, deterministic Decimal tests, and the
  previously sealed Build 1 projection—not from trusting stale cached values.

No recovered formula authorizes price publication. Existing Price Book price
versions, Estimate snapshots, and Invoice history remain unchanged.
