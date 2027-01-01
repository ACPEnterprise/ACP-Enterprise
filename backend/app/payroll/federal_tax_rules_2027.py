"""Official 2027 US federal payroll tax rules.

This provider is calculation-only. It requires approved W-4 and YTD evidence,
does not infer elections, and never persists payroll results or moves money.
The percentage-method schedules are the 2027 automated schedules in IRS
Publication 15-T; FICA values are from IRS Publication 15 (Circular E).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from .contracts import canonical_digest
from .federal_tax_rules_2026 import (
    PERIODS,
    FederalComponent,
    FilingStatus,
    PayFrequency,
    W4Election,
)
from .tax_calculation import (
    ProviderEnvironment,
    TaxDeductionCalculationError,
    TaxResponsibility,
    TaxRuleOutput,
    TaxRuleRequest,
)

CALCULATION_METHOD_VERSION: Final = "irs-2027-percentage-method-automated.v1"
PROVIDER_VERSION: Final = "us-federal-payroll-tax-rules.2027.v1"
ROUNDING_RULE: Final = "currency_minor_unit_half_up"


@dataclass(frozen=True, slots=True)
class RuleSource:
    jurisdiction: str
    tax_type: str
    source_authority: str
    source_publication_version: str
    effective_from: date
    effective_to: date | None
    source_reference: str
    source_sha256: str
    calculation_method_version: str


IRS_15T_SOURCE: Final = RuleSource(
    jurisdiction="US-FEDERAL",
    tax_type="federal_income_tax_withholding",
    source_authority="United States Internal Revenue Service",
    source_publication_version="Publication 15-T (2027)",
    effective_from=date(2027, 1, 1),
    effective_to=date(2027, 12, 31),
    source_reference="https://www.irs.gov/pub/irs-pdf/p15t.pdf",
    source_sha256="5479773e0a48a8c68ccd435dd2bfb341bdbb94024fca07b3af07f273d22aed58",
    calculation_method_version=CALCULATION_METHOD_VERSION,
)
IRS_15_SOURCE: Final = RuleSource(
    jurisdiction="US-FEDERAL",
    tax_type="fica",
    source_authority="United States Internal Revenue Service",
    source_publication_version="Publication 15 (2027), Circular E",
    effective_from=date(2027, 1, 1),
    effective_to=date(2027, 12, 31),
    source_reference="https://www.irs.gov/pub/irs-pdf/p15.pdf",
    source_sha256="e7c28836faf33d732b88f5467ac689d9a3dbf0a14f75c7470c6d96902e7c6ff8",
    calculation_method_version=CALCULATION_METHOD_VERSION,
)


def resolve_federal_rule_source(effective_on: date) -> tuple[RuleSource, RuleSource]:
    sources = (IRS_15T_SOURCE, IRS_15_SOURCE)
    if all(
        source.effective_from <= effective_on
        and (source.effective_to is None or effective_on <= source.effective_to)
        for source in sources
    ):
        return sources
    raise TaxDeductionCalculationError(
        "no approved US federal payroll rules are effective for calculation date"
    )


@dataclass(frozen=True, slots=True)
class FederalTaxContext:
    effective_on: date
    pay_frequency: PayFrequency
    w4: W4Election
    social_security_wages_ytd: Decimal
    medicare_wages_ytd: Decimal
    pretax_federal_deductions: Decimal = Decimal(0)
    pretax_fica_deductions: Decimal = Decimal(0)

    def validate(self) -> None:
        if self.effective_on.year != 2027:
            raise TaxDeductionCalculationError(
                "2027 federal payroll rules require a 2027 effective payday"
            )
        self.w4.validate()
        resolve_federal_rule_source(self.effective_on)
        if any(
            value < 0
            for value in (
                self.social_security_wages_ytd,
                self.medicare_wages_ytd,
                self.pretax_federal_deductions,
                self.pretax_fica_deductions,
            )
        ):
            raise TaxDeductionCalculationError(
                "federal tax context amounts cannot be negative"
            )


@dataclass(frozen=True, slots=True)
class _Bracket:
    floor: Decimal
    ceiling: Decimal | None
    base_tax: Decimal
    rate: Decimal


def _brackets(*rows: tuple[str, str | None, str, str]) -> tuple[_Bracket, ...]:
    return tuple(
        _Bracket(
            Decimal(low), Decimal(high) if high else None, Decimal(base), Decimal(rate)
        )
        for low, high, base, rate in rows
    )


# IRS Publication 15-T (2027), Worksheet 1A automated percentage schedules.
_STANDARD: Final = {
    FilingStatus.MARRIED_FILING_JOINTLY: _brackets(
        ("0", "20300", "0", "0"),
        ("20300", "45900", "0", ".10"),
        ("45900", "124350", "2560", ".12"),
        ("124350", "238550", "11974", ".22"),
        ("238550", "436950", "37098", ".24"),
        ("436950", "549400", "84714", ".32"),
        ("549400", "813950", "120698", ".35"),
        ("813950", None, "213290.50", ".37"),
    ),
    FilingStatus.SINGLE_OR_MARRIED_FILING_SEPARATELY: _brackets(
        ("0", "8000", "0", "0"),
        ("8000", "20800", "0", ".10"),
        ("20800", "60025", "1280", ".12"),
        ("60025", "117125", "5987", ".22"),
        ("117125", "216325", "18549", ".24"),
        ("216325", "272550", "42357", ".32"),
        ("272550", "669375", "60349", ".35"),
        ("669375", None, "199237.75", ".37"),
    ),
    FilingStatus.HEAD_OF_HOUSEHOLD: _brackets(
        ("0", "16325", "0", "0"),
        ("16325", "34575", "0", ".10"),
        ("34575", "85975", "1825", ".12"),
        ("85975", "125425", "7993", ".22"),
        ("125425", "224625", "16672", ".24"),
        ("224625", "280875", "40480", ".32"),
        ("280875", "677675", "58480", ".35"),
        ("677675", None, "197360", ".37"),
    ),
}
_STEP2: Final = {
    FilingStatus.MARRIED_FILING_JOINTLY: _brackets(
        ("0", "16600", "0", "0"),
        ("16600", "29400", "0", ".10"),
        ("29400", "68625", "1280", ".12"),
        ("68625", "125725", "5987", ".22"),
        ("125725", "224925", "18549", ".24"),
        ("224925", "281150", "42357", ".32"),
        ("281150", "413425", "60349", ".35"),
        ("413425", None, "106645.25", ".37"),
    ),
    FilingStatus.SINGLE_OR_MARRIED_FILING_SEPARATELY: _brackets(
        ("0", "8300", "0", "0"),
        ("8300", "14700", "0", ".10"),
        ("14700", "34313", "640", ".12"),
        ("34313", "62863", "2993.50", ".22"),
        ("62863", "112463", "9274.50", ".24"),
        ("112463", "140575", "21178.50", ".32"),
        ("140575", "338988", "30174.50", ".35"),
        ("338988", None, "99618.88", ".37"),
    ),
    FilingStatus.HEAD_OF_HOUSEHOLD: _brackets(
        ("0", "12463", "0", "0"),
        ("12463", "21588", "0", ".10"),
        ("21588", "47288", "912.50", ".12"),
        ("47288", "67013", "3996.50", ".22"),
        ("67013", "116613", "8336", ".24"),
        ("116613", "144738", "20240", ".32"),
        ("144738", "343138", "29240", ".35"),
        ("343138", None, "98680", ".37"),
    ),
}

SOCIAL_SECURITY_RATE: Final = Decimal("0.062")
SOCIAL_SECURITY_WAGE_BASE: Final = Decimal(192300)
MEDICARE_RATE: Final = Decimal("0.0145")
ADDITIONAL_MEDICARE_RATE: Final = Decimal("0.009")
ADDITIONAL_MEDICARE_WITHHOLDING_THRESHOLD: Final = Decimal(200000)


@dataclass(frozen=True, slots=True)
class Federal2027TaxRuleProvider:
    context: FederalTaxContext
    component: FederalComponent
    provider_id: str = "acp.official-us-federal-tax-rule-provider"
    provider_version: str = PROVIDER_VERSION
    environment: ProviderEnvironment = ProviderEnvironment.PRODUCTION

    def calculate(self, request: TaxRuleRequest) -> TaxRuleOutput:
        self.context.validate()
        self._validate_request(request)
        gross = request.taxable_basis
        federal_wages = max(Decimal(0), gross - self.context.pretax_federal_deductions)
        fica_wages = max(Decimal(0), gross - self.context.pretax_fica_deductions)
        source = (
            IRS_15T_SOURCE
            if self.component is FederalComponent.FEDERAL_INCOME_TAX
            else IRS_15_SOURCE
        )
        if self.component is FederalComponent.FEDERAL_INCOME_TAX:
            amount = self._federal_withholding(federal_wages)
            basis = federal_wages
        elif self.component in {
            FederalComponent.SOCIAL_SECURITY_EMPLOYEE,
            FederalComponent.SOCIAL_SECURITY_EMPLOYER,
        }:
            basis = min(
                fica_wages,
                max(
                    Decimal(0),
                    SOCIAL_SECURITY_WAGE_BASE - self.context.social_security_wages_ytd,
                ),
            )
            amount = _money(basis * SOCIAL_SECURITY_RATE)
        elif self.component in {
            FederalComponent.MEDICARE_EMPLOYEE,
            FederalComponent.MEDICARE_EMPLOYER,
        }:
            basis = fica_wages
            amount = _money(basis * MEDICARE_RATE)
        else:
            before = max(
                Decimal(0),
                self.context.medicare_wages_ytd
                - ADDITIONAL_MEDICARE_WITHHOLDING_THRESHOLD,
            )
            after = max(
                Decimal(0),
                self.context.medicare_wages_ytd
                + fica_wages
                - ADDITIONAL_MEDICARE_WITHHOLDING_THRESHOLD,
            )
            basis = after - before
            amount = _money(basis * ADDITIONAL_MEDICARE_RATE)
        return TaxRuleOutput(
            amount=amount,
            provider_version=self.provider_version,
            rounding_rule=ROUNDING_RULE,
            taxable_basis=basis,
            evidence_digest=canonical_digest(
                {
                    "provider_id": self.provider_id,
                    "provider_version": self.provider_version,
                    "component": self.component.value,
                    "source": asdict(source),
                    "context": asdict(self.context),
                    "request_authority_digest": request.authority.authority_digest,
                    "protected_input_digest": request.authority.protected_input_digest,
                    "amount": str(amount),
                    "taxable_basis": str(basis),
                    "rounding_rule": ROUNDING_RULE,
                }
            ),
        )

    def _federal_withholding(self, taxable_wages: Decimal) -> Decimal:
        periods = PERIODS[self.context.pay_frequency]
        w4 = self.context.w4
        offset = (
            Decimal(0)
            if w4.step_2_checked
            else (
                Decimal(12900)
                if w4.filing_status is FilingStatus.MARRIED_FILING_JOINTLY
                else Decimal(8600)
            )
        )
        adjusted_annual = max(
            Decimal(0),
            taxable_wages * periods
            + w4.step_4a_other_income
            - w4.step_4b_deductions
            - offset,
        )
        table = (_STEP2 if w4.step_2_checked else _STANDARD)[w4.filing_status]
        bracket = next(
            row
            for row in table
            if adjusted_annual >= row.floor
            and (row.ceiling is None or adjusted_annual < row.ceiling)
        )
        annual_tax = bracket.base_tax + (adjusted_annual - bracket.floor) * bracket.rate
        per_period = max(Decimal(0), annual_tax / periods - w4.step_3_credits / periods)
        return _money(per_period + w4.step_4c_extra_withholding)

    def _validate_request(self, request: TaxRuleRequest) -> None:
        expected_responsibility = {
            FederalComponent.FEDERAL_INCOME_TAX: TaxResponsibility.EMPLOYEE_WITHHOLDING,
            FederalComponent.SOCIAL_SECURITY_EMPLOYEE: TaxResponsibility.EMPLOYEE_PAYROLL_TAX,
            FederalComponent.SOCIAL_SECURITY_EMPLOYER: TaxResponsibility.EMPLOYER_PAYROLL_TAX,
            FederalComponent.MEDICARE_EMPLOYEE: TaxResponsibility.EMPLOYEE_PAYROLL_TAX,
            FederalComponent.MEDICARE_EMPLOYER: TaxResponsibility.EMPLOYER_PAYROLL_TAX,
            FederalComponent.ADDITIONAL_MEDICARE_EMPLOYEE: TaxResponsibility.EMPLOYEE_PAYROLL_TAX,
        }[self.component]
        if (
            request.component_key != self.component.value
            or request.currency != "USD"
            or request.responsibility is not expected_responsibility
        ):
            raise TaxDeductionCalculationError("federal tax request contract mismatch")
        if not request.authority.protected_input_digest:
            raise TaxDeductionCalculationError("federal tax election evidence is missing")


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
