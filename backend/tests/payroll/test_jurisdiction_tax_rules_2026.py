"""Independent fictional-company cases for 2026 jurisdiction calculations."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from app.payroll.contracts import canonical_digest
from app.payroll.jurisdiction_tax_rules_2026 import (
    FLORIDA_PERSONAL_INCOME_SOURCE,
    Florida2026ReemploymentTaxProvider,
    FloridaReemploymentTaxContext,
    florida_2026_withholding_applicability,
)
from app.payroll.permissions import PayrollPermission
from app.payroll.tax_authority import (
    AuthorityRequirement,
    AuthorityResolution,
    PayrollInputDomain,
    TaxDeductionAdmissionState,
)
from app.payroll.tax_calculation import (
    PayrollTaxDeductionCalculationEngine,
    ProviderEnvironment,
    TaxComponentInstruction,
    TaxDeductionCalculationError,
    TaxResponsibility,
    TaxRuleRequest,
)

from tests.payroll.test_tax_deduction_calculation import (
    admission,
    gross_evidence,
    resolution,
)


def request(*, basis: str, authority_digest: str) -> TaxRuleRequest:
    authority = AuthorityResolution(
        requirement=AuthorityRequirement(
            PayrollInputDomain.EMPLOYER_CONTRIBUTION,
            "florida_reemployment_tax",
            uuid4(),
        ),
        state=TaxDeductionAdmissionState.READY,
        authority_id=uuid4(),
        authority_digest=authority_digest,
        protected_input_digest=canonical_digest({"fictional": "employer-rate"}),
        limitations=(),
    )
    return TaxRuleRequest(
        component_key="florida_reemployment_tax",
        responsibility=TaxResponsibility.EMPLOYER_PAYROLL_TAX,
        authority=authority,
        jurisdiction_reference="US-FL",
        taxable_basis=Decimal(basis),
        currency="USD",
        requires_protected_input=True,
    )


def test_florida_reemployment_tax_uses_remaining_wage_base() -> None:
    # Florida DOR's published new-employer example: 2.7% on the first $7,000.
    provider = Florida2026ReemploymentTaxProvider(
        FloridaReemploymentTaxContext(
            effective_on=date(2026, 6, 30),
            employer_rate=Decimal("0.027"),
            taxable_wages_ytd=Decimal("6500.00"),
        )
    )
    result = provider.calculate(
        request(basis="1200.00", authority_digest="fictional-authority")
    )
    assert result.taxable_basis == Decimal("500.00")
    assert result.amount == Decimal("13.50")
    assert result.provider_version == "florida-reemployment-tax.2026.v1"


def test_florida_reemployment_tax_composes_through_production_tax_engine() -> None:
    gross = gross_evidence(minutes=40 * 60)
    authority = resolution(
        gross,
        PayrollInputDomain.EMPLOYER_CONTRIBUTION,
        "florida_reemployment_tax",
        protected=True,
    )
    assert authority.authority_id is not None
    assert authority.authority_digest is not None
    instruction = TaxComponentInstruction(
        component_key="florida_reemployment_tax",
        responsibility=TaxResponsibility.EMPLOYER_PAYROLL_TAX,
        authority_id=authority.authority_id,
        authority_digest=authority.authority_digest,
        jurisdiction_reference="US-FL",
        requires_protected_input=True,
        provider=Florida2026ReemploymentTaxProvider(
            FloridaReemploymentTaxContext(
                effective_on=date(2026, 6, 30),
                employer_rate=Decimal("0.027"),
                taxable_wages_ytd=Decimal("6000.00"),
            )
        ),
    )
    result = PayrollTaxDeductionCalculationEngine(
        runtime_environment=ProviderEnvironment.PRODUCTION
    ).calculate(
        actor_permissions=frozenset({PayrollPermission.TAX_CALCULATION_EXECUTE}),
        gross=gross,
        admission=admission(gross, (authority,)),
        tax_instructions=(instruction,),
        calculated_at=gross.candidate.calculated_at,
    )
    result.verify()
    assert result.total_employer_contributions == Decimal("27.00")


def test_florida_state_and_local_income_withholding_are_explicitly_not_applicable() -> (
    None
):
    result = florida_2026_withholding_applicability(
        work_jurisdiction="US-FL",
        residence_jurisdiction="US-FL",
    )
    assert result.state_income_withholding is False
    assert result.local_income_withholding is False
    assert result.source_reference == FLORIDA_PERSONAL_INCOME_SOURCE


def test_unqualified_local_jurisdiction_fails_closed() -> None:
    with pytest.raises(TaxDeductionCalculationError, match="local withholding"):
        florida_2026_withholding_applicability(
            work_jurisdiction="US-FL",
            residence_jurisdiction="US-FL",
            local_jurisdiction="US-XX-LOCAL",
        )


def test_reemployment_rate_and_effective_date_are_not_assumed() -> None:
    with pytest.raises(TaxDeductionCalculationError, match="rate is invalid"):
        Florida2026ReemploymentTaxProvider(
            FloridaReemploymentTaxContext(
                effective_on=date(2026, 6, 30),
                employer_rate=Decimal("-0.01"),
                taxable_wages_ytd=Decimal(0),
                rate_source_reference="",
            )
        ).calculate(request(basis="100.00", authority_digest="fictional"))
