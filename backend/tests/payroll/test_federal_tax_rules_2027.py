from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from app.payroll.federal_tax_rules_2026 import (
    FederalComponent,
    FilingStatus,
    PayFrequency,
    W4Election,
)
from app.payroll.federal_tax_rules_2026 import (
    resolve_federal_rule_source as resolve_2026,
)
from app.payroll.federal_tax_rules_2027 import (
    SOCIAL_SECURITY_WAGE_BASE,
    Federal2027TaxRuleProvider,
    FederalTaxContext,
)
from app.payroll.federal_tax_rules_2027 import (
    resolve_federal_rule_source as resolve_2027,
)
from app.payroll.tax_authority import (
    AuthorityRequirement,
    AuthorityResolution,
    PayrollInputDomain,
    TaxDeductionAdmissionState,
)
from app.payroll.tax_calculation import (
    TaxDeductionCalculationError,
    TaxResponsibility,
    TaxRuleRequest,
)


def _authority() -> AuthorityResolution:
    return AuthorityResolution(
        requirement=AuthorityRequirement(
            PayrollInputDomain.TAX, "federal", uuid4()
        ),
        state=TaxDeductionAdmissionState.READY,
        authority_id=uuid4(),
        authority_digest="authority-digest",
        protected_input_digest="protected-input-digest",
        limitations=(),
    )


def _context(*, effective_on: date, ss_ytd: str = "0", medicare_ytd: str = "0") -> FederalTaxContext:
    return FederalTaxContext(
        effective_on=effective_on,
        pay_frequency=PayFrequency.WEEKLY,
        w4=W4Election(
            filing_status=FilingStatus.SINGLE_OR_MARRIED_FILING_SEPARATELY,
            step_2_checked=False,
            step_3_credits=Decimal(0),
            step_4a_other_income=Decimal(0),
            step_4b_deductions=Decimal(0),
            step_4c_extra_withholding=Decimal(0),
        ),
        social_security_wages_ytd=Decimal(ss_ytd),
        medicare_wages_ytd=Decimal(medicare_ytd),
    )


def _calculate(
    component: FederalComponent,
    responsibility: TaxResponsibility,
    *,
    gross: str = "1000",
    context: FederalTaxContext | None = None,
) -> Decimal:
    provider = Federal2027TaxRuleProvider(
        context=context or _context(effective_on=date(2027, 1, 8)),
        component=component,
    )
    result = provider.calculate(
        TaxRuleRequest(
            component_key=component.value,
            responsibility=responsibility,
            authority=_authority(),
            jurisdiction_reference="US-FEDERAL",
            taxable_basis=Decimal(gross),
            currency="USD",
            requires_protected_input=True,
        )
    )
    return result.amount


def test_payday_rule_sources_are_year_scoped() -> None:
    assert [item.source_publication_version for item in resolve_2026(date(2026, 12, 31))] == [
        "Publication 15-T (2026)",
        "Publication 15 (2026), Circular E",
    ]
    assert [item.source_publication_version for item in resolve_2027(date(2027, 1, 1))] == [
        "Publication 15-T (2027)",
        "Publication 15 (2027), Circular E",
    ]


def test_2027_weekly_federal_and_fica_components() -> None:
    assert _calculate(
        FederalComponent.FEDERAL_INCOME_TAX,
        TaxResponsibility.EMPLOYEE_WITHHOLDING,
    ) == Decimal("76.77")
    assert _calculate(
        FederalComponent.SOCIAL_SECURITY_EMPLOYEE,
        TaxResponsibility.EMPLOYEE_PAYROLL_TAX,
    ) == Decimal("62.00")
    assert _calculate(
        FederalComponent.SOCIAL_SECURITY_EMPLOYER,
        TaxResponsibility.EMPLOYER_PAYROLL_TAX,
    ) == Decimal("62.00")
    assert _calculate(
        FederalComponent.MEDICARE_EMPLOYEE,
        TaxResponsibility.EMPLOYEE_PAYROLL_TAX,
    ) == Decimal("14.50")
    assert _calculate(
        FederalComponent.MEDICARE_EMPLOYER,
        TaxResponsibility.EMPLOYER_PAYROLL_TAX,
    ) == Decimal("14.50")


def test_2027_social_security_base_and_additional_medicare() -> None:
    assert SOCIAL_SECURITY_WAGE_BASE == Decimal(192300)
    assert _calculate(
        FederalComponent.SOCIAL_SECURITY_EMPLOYEE,
        TaxResponsibility.EMPLOYEE_PAYROLL_TAX,
        gross="1000",
        context=_context(effective_on=date(2027, 1, 8), ss_ytd="192000"),
    ) == Decimal("18.60")
    assert _calculate(
        FederalComponent.ADDITIONAL_MEDICARE_EMPLOYEE,
        TaxResponsibility.EMPLOYEE_PAYROLL_TAX,
        gross="1000",
        context=_context(effective_on=date(2027, 1, 8), medicare_ytd="199500"),
    ) == Decimal("4.50")


def test_2027_provider_rejects_non_2027_effective_date() -> None:
    with pytest.raises(TaxDeductionCalculationError, match="2027 effective payday"):
        _calculate(
            FederalComponent.MEDICARE_EMPLOYEE,
            TaxResponsibility.EMPLOYEE_PAYROLL_TAX,
            context=_context(effective_on=date(2026, 12, 25)),
        )
