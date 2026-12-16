"""Read-only Payroll-to-Accounting control and sealed opening evidence contracts."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.models import Journal, JournalLine
from app.platform.permissions.authorization import AuthorizationContext

from .accounting_posting import ADAPTER_VERSION
from .contracts import PayrollAuthorizationError, PayrollConflictError
from .models import (
    PayrollAccountingConsumptionRecord,
    PayrollAccountingMappingVersion,
    PayrollAccountingPolicyVersion,
    PayrollRunRecord,
)
from .permissions import PayrollPermission


class PayrollControlDisposition(StrEnum):
    MATCHED = "MATCHED"
    SOURCE_ONLY = "SOURCE_ONLY"
    ACP_ONLY = "ACP_ONLY"
    AMOUNT_DIFFERENCE = "AMOUNT_DIFFERENCE"
    DATE_CUTOFF_DIFFERENCE = "DATE_CUTOFF_DIFFERENCE"
    MISSING_LINK = "MISSING_LINK"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class PayrollControlSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PayrollControlAmount(PayrollControlSchema):
    category: str = Field(min_length=1, max_length=80)
    payroll_amount: Decimal | None
    general_ledger_amount: Decimal | None
    payroll_source_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    ledger_source_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    payroll_cutoff: datetime | None
    ledger_cutoff: datetime | None
    source_linked: bool = True


class PayrollAccountingControlRequest(PayrollControlSchema):
    cutoff_at: datetime
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    amounts: tuple[PayrollControlAmount, ...]

    @model_validator(mode="after")
    def validate_cutoff(self) -> PayrollAccountingControlRequest:
        if self.cutoff_at.tzinfo is None:
            raise ValueError("Payroll Accounting cutoff must be timezone-aware")
        if len({item.category for item in self.amounts}) != len(self.amounts):
            raise ValueError("Payroll Accounting categories must be unique")
        return self


class PayrollControlFinding(PayrollControlSchema):
    category: str
    disposition: PayrollControlDisposition
    payroll_amount: Decimal | None
    general_ledger_amount: Decimal | None
    difference: Decimal | None
    explanation: str


class PayrollAccountingControlProjection(PayrollControlSchema):
    cutoff_at: datetime
    currency: str
    status: str
    findings: tuple[PayrollControlFinding, ...]
    evidence_digest: str


class PayrollOpeningEmployeeEvidence(PayrollControlSchema):
    employee_id: str = Field(min_length=1, max_length=200)
    gross_ytd: Decimal
    tax_ytd: Decimal
    deductions_ytd: Decimal
    net_ytd: Decimal
    employer_liability_ytd: Decimal
    prior_settlement_total: Decimal
    source_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class PayrollOpeningEvidence(PayrollControlSchema):
    package_identity: str = Field(min_length=1, max_length=200)
    cutoff_at: datetime
    source: str = Field(min_length=1, max_length=120)
    accountant_certification_reference: str = Field(min_length=1, max_length=200)
    employees: tuple[PayrollOpeningEmployeeEvidence, ...]
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def verify(self) -> PayrollOpeningEvidence:
        if self.cutoff_at.tzinfo is None:
            raise ValueError("Payroll opening cutoff must be timezone-aware")
        if len({item.employee_id for item in self.employees}) != len(self.employees):
            raise ValueError("Payroll opening employee identities must be unique")
        payload = self.model_dump(mode="json", exclude={"evidence_digest"})
        digest = _digest(payload)
        if digest != self.evidence_digest:
            raise ValueError("Payroll opening evidence digest conflicts")
        return self


def reconcile_payroll_accounting(
    request: PayrollAccountingControlRequest,
) -> PayrollAccountingControlProjection:
    findings: list[PayrollControlFinding] = []
    for item in sorted(request.amounts, key=lambda value: value.category):
        if item.payroll_amount is None and item.general_ledger_amount is None:
            disposition = PayrollControlDisposition.REVIEW_REQUIRED
            explanation = "Neither Payroll nor Accounting has evidence at cutoff."
            difference = None
        elif item.payroll_amount is None:
            disposition = PayrollControlDisposition.ACP_ONLY
            explanation = "Accounting has a balance without linked Payroll evidence."
            difference = None
        elif item.general_ledger_amount is None:
            disposition = PayrollControlDisposition.SOURCE_ONLY
            explanation = "Payroll has evidence without a linked GL balance."
            difference = None
        elif (
            item.payroll_cutoff != request.cutoff_at
            or item.ledger_cutoff != request.cutoff_at
        ):
            disposition = PayrollControlDisposition.DATE_CUTOFF_DIFFERENCE
            explanation = (
                "Payroll and Accounting evidence are not at the identical cutoff."
            )
            difference = item.general_ledger_amount - item.payroll_amount
        elif not item.source_linked:
            disposition = PayrollControlDisposition.MISSING_LINK
            explanation = "The Payroll fact is not linked to the Accounting balance."
            difference = item.general_ledger_amount - item.payroll_amount
        elif item.payroll_amount != item.general_ledger_amount:
            disposition = PayrollControlDisposition.AMOUNT_DIFFERENCE
            explanation = "Payroll subledger and GL control balance differ."
            difference = item.general_ledger_amount - item.payroll_amount
        else:
            disposition = PayrollControlDisposition.MATCHED
            explanation = "Payroll subledger and GL control balance agree at cutoff."
            difference = Decimal(0)
        findings.append(
            PayrollControlFinding(
                category=item.category,
                disposition=disposition,
                payroll_amount=item.payroll_amount,
                general_ledger_amount=item.general_ledger_amount,
                difference=difference,
                explanation=explanation,
            )
        )
    status = (
        "MATCHED"
        if findings
        and all(
            item.disposition is PayrollControlDisposition.MATCHED for item in findings
        )
        else "REVIEW_REQUIRED"
    )
    canonical = request.model_dump(mode="json")
    return PayrollAccountingControlProjection(
        cutoff_at=request.cutoff_at,
        currency=request.currency,
        status=status,
        findings=tuple(findings),
        evidence_digest=_digest(canonical),
    )


async def project_payroll_run_accounting_control(
    session: AsyncSession,
    *,
    context: AuthorizationContext,
    payroll_run_id: UUID,
    cutoff_at: datetime,
) -> PayrollAccountingControlProjection:
    """Join an approved Payroll run to its posted, mapped GL evidence."""
    if not context.has_permission(PayrollPermission.ACCOUNTING_READ):
        raise PayrollAuthorizationError("Payroll Accounting permission denied")
    run = await session.scalar(
        select(PayrollRunRecord).where(
            PayrollRunRecord.company_id == context.company.id,
            PayrollRunRecord.id == payroll_run_id,
            PayrollRunRecord.lifecycle == "approved",
        )
    )
    if run is None:
        raise PayrollConflictError("Approved Payroll run was not found")
    consumptions = tuple(
        (
            await session.scalars(
                select(PayrollAccountingConsumptionRecord).where(
                    PayrollAccountingConsumptionRecord.company_id == context.company.id,
                    PayrollAccountingConsumptionRecord.source_id == run.id,
                    PayrollAccountingConsumptionRecord.recognition_event
                    == "payroll_accrual",
                    PayrollAccountingConsumptionRecord.lifecycle == "posted",
                )
            )
        ).all()
    )
    journal_ids = tuple(row.journal_id for row in consumptions if row.journal_id)
    journals = tuple(
        (
            await session.scalars(
                select(Journal).where(
                    Journal.company_id == context.company.id,
                    Journal.id.in_(journal_ids or (None,)),
                )
            )
        ).all()
    )
    mappings = tuple(
        (
            await session.scalars(
                select(PayrollAccountingMappingVersion).where(
                    PayrollAccountingMappingVersion.company_id == context.company.id,
                    PayrollAccountingMappingVersion.recognition_event
                    == "payroll_accrual",
                    PayrollAccountingMappingVersion.lifecycle == "approved",
                )
            )
        ).all()
    )
    policies = tuple(
        (
            await session.scalars(
                select(PayrollAccountingPolicyVersion).where(
                    PayrollAccountingPolicyVersion.company_id == context.company.id,
                    PayrollAccountingPolicyVersion.recognition_event
                    == "payroll_accrual",
                    PayrollAccountingPolicyVersion.lifecycle == "approved",
                )
            )
        ).all()
    )
    lines = tuple(
        (
            await session.scalars(
                select(JournalLine)
                .join(Journal, Journal.id == JournalLine.journal_id)
                .where(
                    JournalLine.company_id == context.company.id,
                    JournalLine.journal_id.in_(journal_ids or (None,)),
                    Journal.status == "posted",
                    Journal.effective_date <= cutoff_at.date(),
                )
            )
        ).all()
    )
    reversal_ids: set[UUID] = set()
    if journal_ids:
        reversal_ids = set(
            (
                await session.scalars(
                    select(Journal.reversal_of_id).where(
                        Journal.company_id == context.company.id,
                        Journal.reversal_of_id.in_(journal_ids),
                        Journal.status == "posted",
                    )
                )
            ).all()
        )
    return project_payroll_accrual_evidence(
        run=run,
        consumptions=consumptions,
        journals=journals,
        lines=lines,
        mappings=mappings,
        policies=policies,
        reversal_ids=reversal_ids,
        cutoff_at=cutoff_at,
    )


def project_payroll_accrual_evidence(
    *,
    run: PayrollRunRecord,
    consumptions: tuple[PayrollAccountingConsumptionRecord, ...],
    journals: tuple[Journal, ...],
    lines: tuple[JournalLine, ...],
    mappings: tuple[PayrollAccountingMappingVersion, ...],
    policies: tuple[PayrollAccountingPolicyVersion, ...],
    reversal_ids: set[UUID],
    cutoff_at: datetime,
) -> PayrollAccountingControlProjection:
    """Bind one accrual event to its exact effective mappings and signed lines.

    Settlement and remittance journals deliberately cannot contribute to this
    projection.  A control amount is available only when the current journal,
    policy, mapping set, line side and source evidence all bind exactly.
    """
    expected = {
        "gross_wages": ("gross_wages", run.aggregate_gross),
        "employee_tax_withholding": (
            "employee_tax_withholding",
            run.aggregate_employee_taxes,
        ),
        "employee_deduction_payable": (
            "employee_deduction_payable",
            run.aggregate_employee_deductions,
        ),
        "employer_payroll_tax_liability": (
            "employer_contribution_liability",
            run.aggregate_employer_contributions,
        ),
        "net_pay_payable": ("net_pay_payable", run.aggregate_net_pay),
    }
    journal = journals[0] if len(journals) == 1 else None
    consumption = consumptions[0] if len(consumptions) == 1 else None
    effective_mappings: dict[str, PayrollAccountingMappingVersion] = {}
    policy = None
    evidence_valid = consumption is not None and journal is not None
    if evidence_valid:
        assert consumption is not None and journal is not None
        expected_identity = (
            f"{consumption.source_type}:{consumption.source_id}:"
            f"{consumption.source_event_id}"
        )
        evidence_valid = all(
            (
                journal.id == consumption.journal_id,
                journal.company_id == run.company_id == consumption.company_id,
                journal.status == "posted",
                journal.posted_at is not None,
                journal.posted_at == consumption.posted_at,
                journal.posted_at <= cutoff_at,
                journal.effective_date <= cutoff_at.date(),
                journal.currency == run.currency == consumption.currency,
                journal.source_system == "acp_enterprise",
                journal.source_type == consumption.source_type,
                journal.source_identity == expected_identity,
                journal.source_digest == consumption.fact_digest,
                journal.version == consumption.journal_version,
                journal.id not in reversal_ids,
            )
        )
    if evidence_valid:
        assert journal is not None
        active_policies = tuple(
            item
            for item in policies
            if item.currency == run.currency
            and item.effective_start <= journal.effective_date
            and (
                item.effective_end is None
                or journal.effective_date < item.effective_end
            )
        )
        policy = active_policies[0] if len(active_policies) == 1 else None
        evidence_valid = policy is not None
    if evidence_valid:
        assert journal is not None and policy is not None
        components = {line.description for line in lines}
        for component in components:
            candidates = tuple(
                item
                for item in mappings
                if item.component == component
                and item.currency == run.currency
                and item.effective_start <= journal.effective_date
                and (
                    item.effective_end is None
                    or journal.effective_date < item.effective_end
                )
            )
            if len(candidates) != 1:
                evidence_valid = False
                break
            effective_mappings[component] = candidates[0]
        mapping_set_digest = _digest(
            tuple(
                effective_mappings[key].mapping_digest
                for key in sorted(effective_mappings)
            )
        )
        expected_rule = (
            f"payroll:{policy.policy_digest[:24]}:{mapping_set_digest[:24]}"
        )
        evidence_valid = evidence_valid and journal.posting_rule_version == expected_rule
        fact_components: dict[str, Decimal] = {}
        for component in sorted(components):
            mapping = effective_mappings.get(component)
            candidates = tuple(
                item
                for item in lines
                if mapping is not None
                and item.description == component
                and item.account_id == mapping.account_id
            )
            line = candidates[0] if len(candidates) == 1 else None
            if line is None or mapping is None:
                evidence_valid = False
                break
            if mapping.posting_side == "debit" and line.debit > 0 and line.credit == 0:
                fact_components[component] = line.debit
            elif (
                mapping.posting_side == "credit"
                and line.credit > 0
                and line.debit == 0
            ):
                fact_components[component] = line.credit
            else:
                evidence_valid = False
                break
        assert consumption is not None
        exact_source_digest = _digest(
            {
                "policy_id": str(policy.id),
                "policy_digest": policy.policy_digest,
                "mapping_ids": tuple(
                    str(effective_mappings[key].id)
                    for key in sorted(effective_mappings)
                ),
                "mapping_digests": tuple(
                    effective_mappings[key].mapping_digest
                    for key in sorted(effective_mappings)
                ),
                "fact_components": {
                    key: str(value) for key, value in sorted(fact_components.items())
                },
                "source_id": str(consumption.source_id),
                "source_event_id": str(consumption.source_event_id),
                "event_type": "payroll.payroll_accrual",
                "effective_date": journal.effective_date.isoformat(),
                "currency": journal.currency,
                "adapter_version": ADAPTER_VERSION,
            }
        )
        evidence_valid = evidence_valid and consumption.source_digest == exact_source_digest
    amounts: list[PayrollControlAmount] = []
    for category, (mapping_component, payroll_amount) in expected.items():
        ledger_amount = None
        ledger_digest = None
        mapping = effective_mappings.get(mapping_component)
        line = None
        if evidence_valid and mapping is not None:
            candidates = tuple(
                item
                for item in lines
                if item.description == mapping_component
                and item.account_id == mapping.account_id
            )
            line = candidates[0] if len(candidates) == 1 else None
        if line is not None and mapping is not None and journal is not None:
            if mapping.posting_side == "debit" and line.credit == 0:
                ledger_amount = line.debit
            elif mapping.posting_side == "credit" and line.debit == 0:
                ledger_amount = line.credit
            if ledger_amount is not None:
                ledger_digest = _digest(
                    {
                        "consumption": consumption.fact_digest if consumption else None,
                        "journal": str(journal.id),
                        "journal_version": journal.version,
                        "policy": policy.policy_digest if policy else None,
                        "mapping_id": str(mapping.id),
                        "mapping_digest": mapping.mapping_digest,
                        "side": mapping.posting_side,
                        "amount": str(ledger_amount),
                    }
                )
        elif evidence_valid and payroll_amount == 0 and mapping is None and journal:
            # The adapter intentionally omits zero-valued fact components.
            ledger_amount = Decimal(0)
            ledger_digest = _digest(
                {
                    "consumption": consumption.fact_digest if consumption else None,
                    "journal": str(journal.id),
                    "policy": policy.policy_digest if policy else None,
                    "component": mapping_component,
                    "amount": "0",
                    "omitted_zero_component": True,
                }
            )
        amounts.append(
            PayrollControlAmount(
                category=category,
                payroll_amount=payroll_amount,
                general_ledger_amount=ledger_amount,
                payroll_source_digest=run.run_digest,
                ledger_source_digest=ledger_digest,
                payroll_cutoff=cutoff_at,
                ledger_cutoff=cutoff_at if ledger_amount is not None else None,
                source_linked=ledger_amount is not None,
            )
        )
    return reconcile_payroll_accounting(
        PayrollAccountingControlRequest(
            cutoff_at=cutoff_at, currency=run.currency, amounts=tuple(amounts)
        )
    )


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
