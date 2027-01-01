"""Payroll-owned adapters for assembling protected calculation authorities.

The HTTP layer must not know how protected tax input keys are configured or how
provider-specific tax instructions are built.  This module keeps that boundary
server-side and deliberately fails closed when an authority is incomplete.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import cast
from uuid import UUID

from app.core.config import settings

from .calculation_adapter import deduction_instruction_from_authority
from .contracts import PayrollConflictError
from .federal_tax_rules_2026 import (
    Federal2026TaxRuleProvider,
    FederalComponent,
    FederalTaxContext,
    FilingStatus,
    PayFrequency,
    W4Election,
)
from .federal_tax_rules_2027 import (
    Federal2027TaxRuleProvider,
)
from .federal_tax_rules_2027 import (
    FederalTaxContext as FederalTaxContext2027,
)
from .models import PayrollInputAuthorityVersion, PayrollProtectedInputEnvelope
from .tax_authority import ProtectedPayrollInputCipher
from .tax_calculation import (
    DeductionBasis,
    DeductionInstruction,
    EmployerContributionInstruction,
    ProviderEnvironment,
    TaxComponentInstruction,
    TaxResponsibility,
    TaxRuleProvider,
)


def protected_payload(
    *,
    company_id: UUID,
    authority: PayrollInputAuthorityVersion,
    envelope: PayrollProtectedInputEnvelope | None,
    cipher: ProtectedPayrollInputCipher,
) -> dict[str, object]:
    """Decrypt one authority envelope at the service boundary."""
    if authority.company_id != company_id:
        raise PayrollConflictError("Payroll input authority Company scope mismatch")
    if authority.protected_envelope_id is None:
        return {}
    if envelope is None:
        raise PayrollConflictError("protected Payroll input envelope is missing")
    return cipher.decrypt(
        company_id=company_id,
        key_id=envelope.key_id,
        nonce=envelope.nonce,
        ciphertext=envelope.ciphertext,
        expected_digest=envelope.content_digest,
    )


def configured_input_cipher() -> ProtectedPayrollInputCipher:
    """Return the configured server-side keyring, never exposing plaintext."""
    if not settings.payroll_input_active_kid:
        raise PayrollConflictError(
            "protected Payroll input configuration is unavailable"
        )
    configured = settings.payroll_input_encryption_keys
    if settings.payroll_input_encryption_key_file:
        try:
            configured = json.loads(
                Path(settings.payroll_input_encryption_key_file).read_text(
                    encoding="utf-8"
                )
            )
        except (OSError, json.JSONDecodeError) as error:
            raise PayrollConflictError(
                "protected Payroll input configuration is unavailable"
            ) from error
    if not isinstance(configured, dict):
        raise PayrollConflictError("protected Payroll input keyring is invalid")
    try:
        keys = {
            str(key): base64.urlsafe_b64decode(str(value))
            for key, value in configured.items()
        }
        return ProtectedPayrollInputCipher(
            active_key_id=settings.payroll_input_active_kid, keys=keys
        )
    except Exception as error:  # pragma: no cover - defensive configuration boundary
        raise PayrollConflictError(
            "protected Payroll input keyring is unavailable"
        ) from error


@dataclass(frozen=True)
class FederalAuthorityInputs:
    context: FederalTaxContext
    tax_instructions: tuple[TaxComponentInstruction, ...]
    deduction_instructions: tuple[DeductionInstruction, ...]
    employer_contribution_instructions: tuple[EmployerContributionInstruction, ...]
    authority_ids: tuple[UUID, ...]


def _decimal(payload: Mapping[str, object], key: str) -> Decimal:
    value = payload.get(key)
    if value is None:
        raise PayrollConflictError(f"protected Payroll input is missing {key}")
    try:
        return Decimal(str(value))
    except Exception as error:
        raise PayrollConflictError(
            f"protected Payroll input {key} is invalid"
        ) from error


def _bool(payload: Mapping[str, object], key: str) -> bool:
    value = payload.get(key)
    if not isinstance(value, bool):
        raise PayrollConflictError(f"protected Payroll input is missing {key}")
    return value


def _filing_status(value: object) -> FilingStatus:
    try:
        return FilingStatus(str(value))
    except ValueError as error:
        raise PayrollConflictError(
            "protected Payroll filing status is invalid"
        ) from error


def build_federal_authority_inputs(
    *,
    company_id: UUID,
    employee_id: UUID,
    effective_on: date,
    pay_frequency: str,
    authorities: tuple[PayrollInputAuthorityVersion, ...],
    envelopes: Mapping[UUID, PayrollProtectedInputEnvelope],
    cipher: ProtectedPayrollInputCipher,
) -> FederalAuthorityInputs:
    """Build provider contracts exclusively from approved explicit authority."""
    if not authorities:
        raise PayrollConflictError("approved tax/deduction authority is missing")
    if effective_on.year == 2027:
        tax_rule_provider_cls = Federal2027TaxRuleProvider
        federal_context_cls = FederalTaxContext2027
    else:
        tax_rule_provider_cls = Federal2026TaxRuleProvider
        federal_context_cls = FederalTaxContext
    payload: dict[str, object] = {}
    ids: list[UUID] = []
    tax_instructions: list[TaxComponentInstruction] = []
    deductions: list[DeductionInstruction] = []
    employer_contributions: list[EmployerContributionInstruction] = []
    for authority in authorities:
        if authority.company_id != company_id or authority.employee_id != employee_id:
            raise PayrollConflictError("Payroll input authority scope mismatch")
        if authority.lifecycle not in {"approved", "superseded"}:
            raise PayrollConflictError("Payroll input authority is not approved")
        ids.append(authority.id)
        public = authority.public_parameters or {}
        envelope_id = authority.protected_envelope_id
        if envelope_id is not None:
            envelope = envelopes.get(envelope_id)
            if envelope is None:
                raise PayrollConflictError(
                    "protected Payroll input envelope is missing"
                )
            payload.update(
                cipher.decrypt(
                    company_id=company_id,
                    key_id=envelope.key_id,
                    nonce=envelope.nonce,
                    ciphertext=envelope.ciphertext,
                    expected_digest=envelope.content_digest,
                )
            )
        if authority.authority_domain == "deduction":
            deductions.append(
                deduction_instruction_from_authority(
                    authority_id=authority.id,
                    authority_digest=authority.authority_digest,
                    authority_key=authority.authority_key,
                    currency="USD",
                    public_parameters=public,
                    priority=authority.priority or 0,
                )
            )
            continue
        if authority.authority_domain == "employer_contribution":
            key = authority.authority_key
            component = {
                "social_security_employer": FederalComponent.SOCIAL_SECURITY_EMPLOYER,
                "medicare_employer": FederalComponent.MEDICARE_EMPLOYER,
            }.get(key)
            if component is not None:
                jurisdiction = authority.jurisdiction_reference
                if not jurisdiction:
                    raise PayrollConflictError(
                        f"Payroll tax jurisdiction is missing for {key}"
                    )
                federal_provider = tax_rule_provider_cls(
                    context=federal_context_cls(
                        effective_on=effective_on,
                        pay_frequency=PayFrequency(str(pay_frequency)),
                        w4=W4Election(
                            filing_status=_filing_status(payload.get("filing_status")),
                            step_2_checked=_bool(payload, "step_2_checked"),
                            step_3_credits=_decimal(payload, "step_3_credits"),
                            step_4a_other_income=_decimal(
                                payload, "step_4a_other_income"
                            ),
                            step_4b_deductions=_decimal(
                                payload, "step_4b_deductions"
                            ),
                            step_4c_extra_withholding=_decimal(
                                payload, "step_4c_extra_withholding"
                            ),
                        ),
                        social_security_wages_ytd=_decimal(
                            payload, "social_security_wages_ytd"
                        ),
                        medicare_wages_ytd=_decimal(payload, "medicare_wages_ytd"),
                    ),
                    component=component,
                    environment=ProviderEnvironment.PRODUCTION,
                )
                tax_instructions.append(
                    TaxComponentInstruction(
                        component_key=component.value,
                        responsibility=TaxResponsibility.EMPLOYER_PAYROLL_TAX,
                        authority_id=authority.id,
                        authority_digest=authority.authority_digest,
                        jurisdiction_reference=jurisdiction,
                        requires_protected_input=envelope_id is not None,
                        provider=cast(TaxRuleProvider, federal_provider),
                    )
                )
            else:
                basis = public.get("basis")
                if basis not in {item.value for item in DeductionBasis}:
                    raise PayrollConflictError(
                        f"unsupported employer contribution basis for {key}"
                    )
                employer_contributions.append(
                    EmployerContributionInstruction(
                        component_key=key,
                        authority_id=authority.id,
                        authority_digest=authority.authority_digest,
                        basis=DeductionBasis(str(basis)),
                        priority=authority.priority or 0,
                        currency="USD",
                        fixed_amount=(
                            Decimal(str(public["fixed_amount"]))
                            if public.get("fixed_amount") is not None
                            else None
                        ),
                        percentage=(
                            Decimal(str(public["percentage"]))
                            if public.get("percentage") is not None
                            else None
                        ),
                        cap_amount=(
                            Decimal(str(public["cap_amount"]))
                            if public.get("cap_amount") is not None
                            else None
                        ),
                    )
                )
            continue
        key = authority.authority_key
        component = {
            "federal_income_tax": FederalComponent.FEDERAL_INCOME_TAX,
            "social_security_employee": FederalComponent.SOCIAL_SECURITY_EMPLOYEE,
            "medicare_employee": FederalComponent.MEDICARE_EMPLOYEE,
        }.get(key)
        if component is None:
            continue
        jurisdiction = authority.jurisdiction_reference
        if not jurisdiction:
            raise PayrollConflictError(f"Payroll tax jurisdiction is missing for {key}")
        federal_provider = tax_rule_provider_cls(
            context=federal_context_cls(
                effective_on=effective_on,
                pay_frequency=PayFrequency(str(pay_frequency)),
                w4=W4Election(
                    filing_status=_filing_status(payload.get("filing_status")),
                    step_2_checked=_bool(payload, "step_2_checked"),
                    step_3_credits=_decimal(payload, "step_3_credits"),
                    step_4a_other_income=_decimal(payload, "step_4a_other_income"),
                    step_4b_deductions=_decimal(payload, "step_4b_deductions"),
                    step_4c_extra_withholding=_decimal(
                        payload, "step_4c_extra_withholding"
                    ),
                ),
                social_security_wages_ytd=_decimal(
                    payload, "social_security_wages_ytd"
                ),
                medicare_wages_ytd=_decimal(payload, "medicare_wages_ytd"),
            ),
            component=component,
            environment=ProviderEnvironment.PRODUCTION,
        )
        tax_instructions.append(
            TaxComponentInstruction(
                component_key=component.value,
                responsibility=TaxResponsibility.EMPLOYEE_WITHHOLDING
                if component is FederalComponent.FEDERAL_INCOME_TAX
                else TaxResponsibility.EMPLOYEE_PAYROLL_TAX,
                authority_id=authority.id,
                authority_digest=authority.authority_digest,
                jurisdiction_reference=jurisdiction,
                requires_protected_input=envelope_id is not None,
                provider=cast(TaxRuleProvider, federal_provider),
            )
        )
    provider = tax_instructions[0].provider if tax_instructions else None
    if provider is None:
        raise PayrollConflictError("federal tax authority is missing")
    concrete = cast(Federal2026TaxRuleProvider, provider)
    return FederalAuthorityInputs(
        context=concrete.context,
        tax_instructions=tuple(tax_instructions),
        deduction_instructions=tuple(deductions),
        employer_contribution_instructions=tuple(employer_contributions),
        authority_ids=tuple(ids),
    )
