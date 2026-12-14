"""2026 jurisdiction rules used by the native payroll calculation engine.

The provider requires an employer-specific Florida rate as an approved input;
it never assumes that a company is a new employer.  Florida individual and
local wage withholding are represented as explicit non-applicability for a
Florida-to-Florida employee, while Florida reemployment tax remains an
employer contribution.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .tax_calculation import (
    ProviderEnvironment,
    TaxDeductionCalculationError,
    TaxResponsibility,
    TaxRuleOutput,
    TaxRuleRequest,
)

FLORIDA_REEMPLOYMENT_SOURCE = (
    "https://floridarevenue.com/taxes/taxesfees/Pages/reemployment.aspx"
)
FLORIDA_PERSONAL_INCOME_SOURCE = (
    "https://floridarevenue.com/faq/Pages/FAQDetails.aspx?FAQID=1466"
)
FLORIDA_REEMPLOYMENT_PROVIDER_VERSION = "florida-reemployment-tax.2026.v1"
FLORIDA_REEMPLOYMENT_WAGE_BASE = Decimal("7000.00")


@dataclass(frozen=True, slots=True)
class FloridaWithholdingApplicability:
    state_income_withholding: bool
    local_income_withholding: bool
    source_reference: str


def florida_2026_withholding_applicability(
    *,
    work_jurisdiction: str,
    residence_jurisdiction: str,
    local_jurisdiction: str | None = None,
) -> FloridaWithholdingApplicability:
    """Return explicit Florida state/local wage-withholding applicability.

    A non-Florida or unrecognized local jurisdiction is rejected rather than
    silently treated as zero.  Florida-to-Florida has no individual income-tax
    withholding and no local income-tax withholding in this contract.
    """
    if work_jurisdiction != "US-FL" or residence_jurisdiction != "US-FL":
        raise TaxDeductionCalculationError(
            "Florida withholding applicability requires explicit US-FL work and residence evidence"
        )
    if local_jurisdiction not in {None, "US-FL"}:
        raise TaxDeductionCalculationError(
            "local withholding jurisdiction requires a qualified jurisdiction provider"
        )
    return FloridaWithholdingApplicability(
        state_income_withholding=False,
        local_income_withholding=False,
        source_reference=FLORIDA_PERSONAL_INCOME_SOURCE,
    )


@dataclass(frozen=True, slots=True)
class FloridaReemploymentTaxContext:
    effective_on: date
    employer_rate: Decimal
    taxable_wages_ytd: Decimal
    rate_source_reference: str = FLORIDA_REEMPLOYMENT_SOURCE

    def validate(self) -> None:
        if not date(2026, 1, 1) <= self.effective_on <= date(2026, 12, 31):
            raise TaxDeductionCalculationError(
                "2026 Florida reemployment rules are not effective for calculation date"
            )
        if not 0 <= self.employer_rate <= 1:
            raise TaxDeductionCalculationError("Florida employer rate is invalid")
        if self.taxable_wages_ytd < 0:
            raise TaxDeductionCalculationError(
                "Florida taxable wages YTD cannot be negative"
            )
        if not self.rate_source_reference.strip():
            raise TaxDeductionCalculationError(
                "Florida employer rate source is required"
            )


@dataclass(frozen=True, slots=True)
class Florida2026ReemploymentTaxProvider:
    context: FloridaReemploymentTaxContext
    provider_id: str = "florida.dor.reemployment-tax-provider"
    provider_version: str = FLORIDA_REEMPLOYMENT_PROVIDER_VERSION
    environment: ProviderEnvironment = ProviderEnvironment.PRODUCTION

    def calculate(self, request: TaxRuleRequest) -> TaxRuleOutput:
        self.context.validate()
        if (
            request.component_key != "florida_reemployment_tax"
            or request.currency != "USD"
            or request.responsibility is not TaxResponsibility.EMPLOYER_PAYROLL_TAX
            or request.jurisdiction_reference != "US-FL"
        ):
            raise TaxDeductionCalculationError(
                "Florida reemployment tax request contract mismatch"
            )
        if request.taxable_basis < 0:
            raise TaxDeductionCalculationError(
                "Florida reemployment tax basis cannot be negative"
            )
        taxable_basis = min(
            request.taxable_basis,
            max(
                Decimal(0),
                FLORIDA_REEMPLOYMENT_WAGE_BASE - self.context.taxable_wages_ytd,
            ),
        )
        amount = taxable_basis * self.context.employer_rate
        amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return TaxRuleOutput(
            amount=amount,
            provider_version=self.provider_version,
            rounding_rule="currency_minor_unit_half_up",
            taxable_basis=taxable_basis,
            evidence_digest=_evidence_digest(
                self,
                request=request,
                amount=amount,
                taxable_basis=taxable_basis,
            ),
        )


def _evidence_digest(
    provider: Florida2026ReemploymentTaxProvider,
    *,
    request: TaxRuleRequest,
    amount: Decimal,
    taxable_basis: Decimal,
) -> str:
    from .contracts import canonical_digest

    return canonical_digest(
        {
            "provider_id": provider.provider_id,
            "provider_version": provider.provider_version,
            "source_reference": provider.context.rate_source_reference,
            "effective_on": provider.context.effective_on.isoformat(),
            "employer_rate": str(provider.context.employer_rate),
            "taxable_wages_ytd": str(provider.context.taxable_wages_ytd),
            "request_authority_digest": request.authority.authority_digest,
            "taxable_basis": str(taxable_basis),
            "amount": str(amount),
        }
    )
