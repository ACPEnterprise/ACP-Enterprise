"""Authoritative native-Accounting evidence for Payroll six-cycle qualification."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.models import (
    AccountingPeriod,
    Journal,
    JournalApproval,
    JournalLine,
)
from app.platform.audit.models import AuditRecord

from .accounting_posting import ADAPTER_VERSION
from .contracts import PayrollConflictError
from .models import (
    PayrollAccountingConsumptionRecord,
    PayrollAccountingMappingVersion,
    PayrollAccountingPolicyVersion,
    PayrollRunRecord,
)

SCHEMA: Final = "twelvehats.payroll-accounting-cycle-evidence/v1"
SHA_RE: Final = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE: Final = re.compile(r"^[0-9a-f]{64}$")


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _money(value: Decimal) -> str:
    return format(Decimal(value), "f")


def _timestamp(value: datetime | None) -> str:
    if value is None or value.tzinfo is None:
        raise PayrollConflictError("Accounting evidence timestamp is incomplete")
    return value.isoformat()


def build_accounting_cycle_receipt(
    *,
    candidate_sha: str,
    cycle_sequence: int,
    accounting_close_stage_evidence_digest: str,
    run: PayrollRunRecord,
    consumption: PayrollAccountingConsumptionRecord,
    journal: Journal,
    approval: JournalApproval,
    period: AccountingPeriod,
    lines: tuple[JournalLine, ...],
    policy: PayrollAccountingPolicyVersion,
    mappings: tuple[PayrollAccountingMappingVersion, ...],
    poster_audit: AuditRecord,
    has_posted_reversal: bool,
) -> dict[str, Any]:
    """Build one canonical receipt solely from authoritative native records."""
    if not SHA_RE.fullmatch(candidate_sha) or not 1 <= cycle_sequence <= 6:
        raise PayrollConflictError("Accounting cycle candidate identity is invalid")
    if not DIGEST_RE.fullmatch(accounting_close_stage_evidence_digest):
        raise PayrollConflictError("Accounting close stage digest is invalid")
    if (
        run.lifecycle != "approved"
        or consumption.recognition_event != "payroll_accrual"
        or consumption.lifecycle != "posted"
        or journal.status != "posted"
        or journal.posted_at is None
        or has_posted_reversal
        or not lines
    ):
        raise PayrollConflictError("Current posted Payroll accrual is unavailable")
    company_ids = {
        run.company_id,
        consumption.company_id,
        journal.company_id,
        approval.company_id,
        period.company_id,
        policy.company_id,
        *(item.company_id for item in mappings),
        *(item.company_id for item in lines),
    }
    if len(company_ids) != 1:
        raise PayrollConflictError("Accounting cycle evidence crosses Companies")
    if consumption.source_id != run.id:
        raise PayrollConflictError("Accounting consumption is not bound to the Payroll run")
    if (
        consumption.journal_id != journal.id
        or consumption.journal_version != journal.version
        or consumption.posted_at != journal.posted_at
    ):
        raise PayrollConflictError("Accounting consumption journal evidence conflicts")
    if journal.period_id != period.id or not (
        period.start_date <= journal.effective_date <= period.end_date
    ):
        raise PayrollConflictError("Payroll accrual is outside its Accounting period")
    if len({journal.currency, consumption.currency, run.currency}) != 1:
        raise PayrollConflictError("Payroll Accounting currency conflicts")
    expected_identity = (
        f"{consumption.source_type}:{consumption.source_id}:"
        f"{consumption.source_event_id}"
    )
    if (
        journal.source_system != "acp_enterprise"
        or journal.source_type != consumption.source_type
        or journal.source_identity != expected_identity
        or journal.source_digest != consumption.fact_digest
    ):
        raise PayrollConflictError("Payroll Accounting source linkage conflicts")
    if (
        approval.journal_id != journal.id
        or approval.approval_type != "journal"
        or approval.approved_by_user_id != journal.approved_by_user_id
        or approval.evidence_digest != consumption.source_digest
        or journal.prepared_by_user_id != consumption.prepared_by_user_id
    ):
        raise PayrollConflictError("Payroll Accounting approval evidence conflicts")
    if (
        poster_audit.action != "accounting.journal.posted"
        or poster_audit.outcome != "success"
        or poster_audit.resource_type != "accounting_journal"
        or poster_audit.resource_id != journal.id
        or poster_audit.company_id != journal.company_id
        or poster_audit.actor_user_id is None
    ):
        raise PayrollConflictError("Payroll Accounting poster evidence conflicts")
    if len(
        {
            journal.prepared_by_user_id,
            approval.approved_by_user_id,
            poster_audit.actor_user_id,
        }
    ) != 3:
        raise PayrollConflictError("Payroll Accounting requires three distinct actors")
    if journal.total_debits != journal.total_credits or journal.total_debits <= 0:
        raise PayrollConflictError("Payroll accrual journal is not balanced")
    if (
        policy.recognition_event != "payroll_accrual"
        or policy.lifecycle != "approved"
        or policy.currency != journal.currency
        or not policy.effective_start <= journal.effective_date
        or policy.effective_end is not None
        and journal.effective_date >= policy.effective_end
    ):
        raise PayrollConflictError("Payroll Accounting policy is not effective")

    components = {line.description for line in lines}
    by_component = {mapping.component: mapping for mapping in mappings}
    if len(by_component) != len(mappings) or set(by_component) != components:
        raise PayrollConflictError("Payroll Accounting mapping coverage is incomplete")
    fact_components: dict[str, Decimal] = {}
    for line in lines:
        mapping = by_component[line.description]
        if (
            mapping.recognition_event != "payroll_accrual"
            or mapping.lifecycle != "approved"
            or mapping.currency != journal.currency
            or mapping.account_id != line.account_id
            or not mapping.effective_start <= journal.effective_date
            or mapping.effective_end is not None
            and journal.effective_date >= mapping.effective_end
        ):
            raise PayrollConflictError("Payroll Accounting mapping evidence conflicts")
        if mapping.posting_side == "debit" and line.debit > 0 and line.credit == 0:
            fact_components[line.description] = line.debit
        elif mapping.posting_side == "credit" and line.credit > 0 and line.debit == 0:
            fact_components[line.description] = line.credit
        else:
            raise PayrollConflictError("Payroll Accounting line side conflicts")
    ordered_mappings = tuple(by_component[key] for key in sorted(by_component))
    exact_source_digest = _digest(
        {
            "policy_id": str(policy.id),
            "policy_digest": policy.policy_digest,
            "mapping_ids": tuple(str(item.id) for item in ordered_mappings),
            "mapping_digests": tuple(item.mapping_digest for item in ordered_mappings),
            "fact_components": {
                key: _money(value) for key, value in sorted(fact_components.items())
            },
            "source_id": str(consumption.source_id),
            "source_event_id": str(consumption.source_event_id),
            "event_type": "payroll.payroll_accrual",
            "effective_date": journal.effective_date.isoformat(),
            "currency": journal.currency,
            "adapter_version": ADAPTER_VERSION,
        }
    )
    if consumption.source_digest != exact_source_digest:
        raise PayrollConflictError("Payroll Accounting source evidence digest conflicts")
    mapping_set_digest = _digest(tuple(item.mapping_digest for item in ordered_mappings))
    if journal.posting_rule_version != (
        f"payroll:{policy.policy_digest[:24]}:{mapping_set_digest[:24]}"
    ):
        raise PayrollConflictError("Payroll Accounting posting rule conflicts")

    branches = {line.branch_id for line in lines}
    if len(branches) != 1:
        raise PayrollConflictError("Payroll accrual journal crosses Branches")
    branch_id = next(iter(branches))
    line_evidence = [
        {
            "ordinal": line.ordinal,
            "account_id": str(line.account_id),
            "branch_id": str(line.branch_id) if line.branch_id else None,
            "debit": _money(line.debit),
            "credit": _money(line.credit),
            "component": line.description,
        }
        for line in sorted(lines, key=lambda item: item.ordinal)
    ]
    unsigned: dict[str, Any] = {
        "schema": SCHEMA,
        "source": "native_accounting_posted_evidence",
        "candidate_sha": candidate_sha,
        "cycle_sequence": cycle_sequence,
        "stage": "accounting_close",
        "accounting_close_stage_evidence_digest": accounting_close_stage_evidence_digest,
        "company_id": str(run.company_id),
        "branch_id": str(branch_id) if branch_id else None,
        "payroll_run_id": str(run.id),
        "payroll_run_digest": run.run_digest,
        "currency": run.currency,
        "payroll_gross": _money(run.aggregate_gross),
        "payroll_net": _money(run.aggregate_net_pay),
        "total_debits": _money(journal.total_debits),
        "total_credits": _money(journal.total_credits),
        "consumption": {
            "id": str(consumption.id),
            "source_event_id": str(consumption.source_event_id),
            "source_digest": consumption.source_digest,
            "fact_digest": consumption.fact_digest,
            "lifecycle": consumption.lifecycle,
            "journal_id": str(journal.id),
            "journal_version": journal.version,
            "posted_at": _timestamp(consumption.posted_at),
        },
        "journal": {
            "id": str(journal.id),
            "version": journal.version,
            "status": journal.status,
            "period_id": str(period.id),
            "period_version": period.version,
            "effective_date": journal.effective_date.isoformat(),
            "posted_at": _timestamp(journal.posted_at),
            "source_identity": journal.source_identity,
            "source_digest": journal.source_digest,
            "posting_rule_version": journal.posting_rule_version,
            "line_evidence_digest": _digest(line_evidence),
        },
        "policy": {
            "id": str(policy.id),
            "version": policy.policy_version,
            "digest": policy.policy_digest,
            "decision_evidence_digest": policy.decision_evidence_digest,
        },
        "mappings": [
            {
                "id": str(item.id),
                "version": item.mapping_version,
                "component": item.component,
                "side": item.posting_side,
                "account_id": str(item.account_id),
                "digest": item.mapping_digest,
                "approval_evidence_digest": item.approval_evidence_digest,
            }
            for item in ordered_mappings
        ],
        "approval": {
            "id": str(approval.id),
            "evidence_digest": approval.evidence_digest,
            "approved_at": _timestamp(approval.approved_at),
        },
        "actors": {
            "preparer": str(journal.prepared_by_user_id),
            "approver": str(approval.approved_by_user_id),
            "poster": str(poster_audit.actor_user_id),
        },
    }
    unsigned["evidence_digest"] = _digest(unsigned)
    return unsigned


async def load_accounting_cycle_receipt(
    session: AsyncSession,
    *,
    company_id: UUID,
    payroll_run_id: UUID,
    candidate_sha: str,
    cycle_sequence: int,
    accounting_close_stage_evidence_digest: str,
) -> dict[str, Any]:
    """Load exact current records and create one authoritative cycle receipt."""
    run = await session.scalar(
        select(PayrollRunRecord).where(
            PayrollRunRecord.company_id == company_id,
            PayrollRunRecord.id == payroll_run_id,
        )
    )
    consumptions = tuple(
        (
            await session.scalars(
                select(PayrollAccountingConsumptionRecord).where(
                    PayrollAccountingConsumptionRecord.company_id == company_id,
                    PayrollAccountingConsumptionRecord.source_id == payroll_run_id,
                    PayrollAccountingConsumptionRecord.recognition_event
                    == "payroll_accrual",
                    PayrollAccountingConsumptionRecord.lifecycle == "posted",
                )
            )
        ).all()
    )
    if run is None or len(consumptions) != 1 or consumptions[0].journal_id is None:
        raise PayrollConflictError("Exact posted Payroll accrual evidence is unavailable")
    consumption = consumptions[0]
    journal = await session.scalar(
        select(Journal).where(
            Journal.company_id == company_id,
            Journal.id == consumption.journal_id,
        )
    )
    if journal is None:
        raise PayrollConflictError("Payroll accrual journal is unavailable")
    approvals = tuple(
        (
            await session.scalars(
                select(JournalApproval).where(
                    JournalApproval.company_id == company_id,
                    JournalApproval.journal_id == journal.id,
                    JournalApproval.approval_type == "journal",
                )
            )
        ).all()
    )
    period = await session.scalar(
        select(AccountingPeriod).where(
            AccountingPeriod.company_id == company_id,
            AccountingPeriod.id == journal.period_id,
        )
    )
    lines = tuple(
        (
            await session.scalars(
                select(JournalLine).where(
                    JournalLine.company_id == company_id,
                    JournalLine.journal_id == journal.id,
                )
            )
        ).all()
    )
    policies = tuple(
        (
            await session.scalars(
                select(PayrollAccountingPolicyVersion).where(
                    PayrollAccountingPolicyVersion.company_id == company_id,
                    PayrollAccountingPolicyVersion.recognition_event
                    == "payroll_accrual",
                    PayrollAccountingPolicyVersion.lifecycle == "approved",
                    PayrollAccountingPolicyVersion.effective_start
                    <= journal.effective_date,
                    (
                        PayrollAccountingPolicyVersion.effective_end.is_(None)
                        | (
                            PayrollAccountingPolicyVersion.effective_end
                            > journal.effective_date
                        )
                    ),
                )
            )
        ).all()
    )
    components = tuple({line.description for line in lines})
    mappings = tuple(
        (
            await session.scalars(
                select(PayrollAccountingMappingVersion).where(
                    PayrollAccountingMappingVersion.company_id == company_id,
                    PayrollAccountingMappingVersion.recognition_event
                    == "payroll_accrual",
                    PayrollAccountingMappingVersion.lifecycle == "approved",
                    PayrollAccountingMappingVersion.component.in_(components),
                    PayrollAccountingMappingVersion.effective_start
                    <= journal.effective_date,
                    (
                        PayrollAccountingMappingVersion.effective_end.is_(None)
                        | (
                            PayrollAccountingMappingVersion.effective_end
                            > journal.effective_date
                        )
                    ),
                )
            )
        ).all()
    )
    audits = tuple(
        (
            await session.scalars(
                select(AuditRecord).where(
                    AuditRecord.company_id == company_id,
                    AuditRecord.resource_type == "accounting_journal",
                    AuditRecord.resource_id == journal.id,
                    AuditRecord.action == "accounting.journal.posted",
                    AuditRecord.outcome == "success",
                )
            )
        ).all()
    )
    reversal = await session.scalar(
        select(Journal.id).where(
            Journal.company_id == company_id,
            Journal.reversal_of_id == journal.id,
            Journal.status == "posted",
        )
    )
    if len(approvals) != 1 or period is None or len(policies) != 1 or len(audits) != 1:
        raise PayrollConflictError(
            "Unambiguous Payroll Accounting authority is unavailable"
        )
    return build_accounting_cycle_receipt(
        candidate_sha=candidate_sha,
        cycle_sequence=cycle_sequence,
        accounting_close_stage_evidence_digest=accounting_close_stage_evidence_digest,
        run=run,
        consumption=consumption,
        journal=journal,
        approval=approvals[0],
        period=period,
        lines=lines,
        policy=policies[0],
        mappings=mappings,
        poster_audit=audits[0],
        has_posted_reversal=reversal is not None,
    )
