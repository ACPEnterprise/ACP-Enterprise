"""Governed QBO chart admission with no balance, control, or posting authority."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Protocol
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.accounting.models import Account, AccountSourceIdentity, ChartVersion
from app.platform.audit.service import AuditEntry, AuditService
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AccountingPermission

from .admission_authority import QboAdmissionAuthority
from .contracts import QboSourceEnvelope


class QboChartAdmissionError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class QboAccountDraft:
    provider_id: str
    code: str
    name: str
    classification: str
    normal_balance: str
    status: str
    source_type: str
    source_subtype: str | None
    source_checksum: str
    effective_from: date


@dataclass(frozen=True, slots=True)
class QboChartAdmissionResult:
    authorized: bool
    processed: int
    created: int
    replayed: int
    held: int
    chart_id: UUID | None
    authority_digest: str | None


class ExistingAccount(Protocol):
    company_id: UUID
    chart_version_id: UUID
    code: str
    name: str
    classification: str
    normal_balance: str
    status: str


class ExistingAccountIdentity(Protocol):
    source_checksum: str


def existing_account_outcome(
    account: ExistingAccount | None,
    identity: ExistingAccountIdentity,
    *,
    draft: QboAccountDraft,
    company_id: UUID,
    chart_id: UUID,
) -> str:
    return (
        "replayed"
        if account is not None
        and account.company_id == company_id
        and account.chart_version_id == chart_id
        and identity.source_checksum == draft.source_checksum
        and account.code == draft.code
        and account.name == draft.name
        and account.classification == draft.classification
        and account.normal_balance == draft.normal_balance
        and account.status == draft.status
        else "held"
    )


_CLASSIFICATION = {
    "Bank": "asset",
    "Accounts Receivable": "asset",
    "Other Current Asset": "asset",
    "Fixed Asset": "asset",
    "Other Asset": "asset",
    "Credit Card": "liability",
    "Accounts Payable": "liability",
    "Other Current Liability": "liability",
    "Long Term Liability": "liability",
    "Equity": "equity",
    "Income": "revenue",
    "Other Income": "revenue",
    "Cost of Goods Sold": "expense",
    "Expense": "expense",
    "Other Expense": "expense",
}


def account_draft(
    envelope: QboSourceEnvelope, *, currency: str, cutoff: date
) -> QboAccountDraft:
    if envelope.native_entity_type != "account":
        raise QboChartAdmissionError("source_family_is_not_account")
    if envelope.snapshot.environment != "production":
        raise QboChartAdmissionError("source_environment_is_not_production")
    if envelope.snapshot.accounting_date_cutoff != cutoff:
        raise QboChartAdmissionError("account_cutoff_conflicts_with_authority")
    if envelope.currency is not None and envelope.currency != currency:
        raise QboChartAdmissionError("account_currency_conflicts_with_authority")
    payload = envelope.raw_payload
    code = _text(payload, "AcctNum")
    name = _text(payload, "Name")
    source_type = _text(payload, "AccountType")
    source_subtype = _optional_text(payload, "AccountSubType")
    if not code:
        raise QboChartAdmissionError("source_account_code_is_missing")
    if not name:
        raise QboChartAdmissionError("source_account_name_is_missing")
    classification = _CLASSIFICATION.get(source_type)
    if classification is None:
        raise QboChartAdmissionError("source_account_type_is_unsupported")
    active = payload.get("Active", True)
    if not isinstance(active, bool):
        raise QboChartAdmissionError("source_account_status_is_invalid")
    return QboAccountDraft(
        provider_id=envelope.native_id,
        code=code,
        name=name,
        classification=classification,
        normal_balance=(
            "debit" if classification in {"asset", "expense"} else "credit"
        ),
        status="active" if active else "archived",
        source_type=source_type,
        source_subtype=source_subtype,
        source_checksum=envelope.raw_sha256,
        effective_from=cutoff,
    )


def chart_authority_digest(
    *,
    authority: QboAdmissionAuthority,
    company_id: UUID,
    realm_id: str,
    cutoff: date,
    account_count: int,
) -> str:
    return hashlib.sha256(
        json.dumps(
            {
                "contract": "twelvehats.qbo-native-chart-admission.v1",
                "source_manifest_sha256": authority.source_manifest_sha256,
                "company_id": str(company_id),
                "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
                "family_plan_digest": authority.family_plan_digest,
                "realm_id": realm_id,
                "cutoff": cutoff.isoformat(),
                "currency": authority.chart_currency,
                "accounting_basis": authority.accounting_basis,
                "account_count": account_count,
                "posting_authority": "none",
                "control_assignment_authority": "none",
                "opening_balance_authority": "none",
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


class QboChartAdmissionService:
    async def admit(
        self,
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        envelopes: Sequence[tuple[str, QboSourceEnvelope]],
    ) -> QboChartAdmissionResult:
        family = next(
            (item for item in authority.family_authorities if item.family == "account"),
            None,
        )
        accounts = tuple(
            envelope
            for _, envelope in envelopes
            if envelope.native_entity_type == "account"
        )
        if (
            family is None
            or family.disposition != "ADMIT_SOURCE_BACKED_NATIVE_ACCOUNTS"
        ):
            return QboChartAdmissionResult(
                False, len(accounts), 0, 0, len(accounts), None, None
            )
        if not context.has_permission(
            AccountingPermission.RECONCILE
        ) or not context.has_permission(AccountingPermission.FINANCE_APPROVE):
            raise QboChartAdmissionError(
                "reconciliation and finance approval authority are required"
            )
        if family.source_count != len(accounts):
            raise QboChartAdmissionError(
                "account_population_conflicts_with_family_authority"
            )
        if authority.chart_currency is None:
            raise QboChartAdmissionError("chart_currency_authority_is_missing")
        if not accounts:
            raise QboChartAdmissionError("authorized_account_population_is_empty")
        realms = {item.snapshot.realm_id for item in accounts}
        cutoffs = {item.snapshot.accounting_date_cutoff for item in accounts}
        if len(realms) != 1 or len(cutoffs) != 1:
            raise QboChartAdmissionError("account_population_scope_is_mixed")
        realm_id, cutoff = next(iter(realms)), next(iter(cutoffs))
        if len({item.native_id for item in accounts}) != len(accounts):
            raise QboChartAdmissionError("account_provider_identity_is_duplicated")
        digest = chart_authority_digest(
            authority=authority,
            company_id=context.company.id,
            realm_id=realm_id,
            cutoff=cutoff,
            account_count=len(accounts),
        )
        chart = await self._chart(
            factory, context=context, authority=authority, cutoff=cutoff, digest=digest
        )
        drafts: list[tuple[QboSourceEnvelope, QboAccountDraft | None]] = []
        for envelope in accounts:
            try:
                draft = account_draft(
                    envelope, currency=authority.chart_currency, cutoff=cutoff
                )
            except QboChartAdmissionError:
                draft = None
            drafts.append((envelope, draft))
        duplicate_codes = {
            code
            for code, count in Counter(
                draft.code for _, draft in drafts if draft
            ).items()
            if count > 1
        }
        created = replayed = held = 0
        for envelope, draft in drafts:
            if draft is None or draft.code in duplicate_codes:
                held += 1
                continue
            outcome = await self._account(
                factory,
                context=context,
                chart=chart,
                realm_id=realm_id,
                draft=draft,
            )
            created += int(outcome == "created")
            replayed += int(outcome == "replayed")
            held += int(outcome == "held")
        return QboChartAdmissionResult(
            True, len(accounts), created, replayed, held, chart.id, digest
        )

    @staticmethod
    async def _chart(
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        authority: QboAdmissionAuthority,
        cutoff: date,
        digest: str,
    ) -> ChartVersion:
        async with factory() as session, session.begin():
            chart = await session.scalar(
                select(ChartVersion)
                .where(
                    ChartVersion.company_id == context.company.id,
                    ChartVersion.is_active.is_(True),
                )
                .with_for_update()
            )
            if chart is not None:
                if (
                    chart.source_checksum != digest
                    or chart.currency != authority.chart_currency
                    or chart.accounting_basis != authority.accounting_basis
                ):
                    raise QboChartAdmissionError(
                        "active_chart_conflicts_with_qbo_chart_authority"
                    )
                return chart
            prior_version = await session.scalar(
                select(func.max(ChartVersion.version)).where(
                    ChartVersion.company_id == context.company.id
                )
            )
            chart = ChartVersion(
                company_id=context.company.id,
                version=int(prior_version or 0) + 1,
                name=f"QuickBooks source chart through {cutoff.isoformat()}",
                currency=authority.chart_currency,
                accounting_basis=authority.accounting_basis,
                source_checksum=digest,
                effective_at=datetime.combine(cutoff, time.min, tzinfo=timezone.utc),
                is_active=True,
                approved_by_user_id=context.user.id,
            )
            session.add(chart)
            await session.flush()
            AuditService.stage(
                session,
                AuditEntry(
                    action="qbo.chart.admitted",
                    resource_type="accounting_chart",
                    resource_id=chart.id,
                    actor_user_id=context.user.id,
                    company_id=context.company.id,
                    details={
                        "authority_digest": digest,
                        "posting_authority": "none",
                        "control_assignment_authority": "none",
                    },
                ),
            )
            return chart

    @staticmethod
    async def _account(
        factory: async_sessionmaker[AsyncSession],
        *,
        context: AuthorizationContext,
        chart: ChartVersion,
        realm_id: str,
        draft: QboAccountDraft,
    ) -> str:
        async with factory() as session, session.begin():
            identity = await session.scalar(
                select(AccountSourceIdentity)
                .where(
                    AccountSourceIdentity.company_id == context.company.id,
                    AccountSourceIdentity.source_system == "quickbooks_online",
                    AccountSourceIdentity.source_company_id == realm_id,
                    AccountSourceIdentity.source_account_id == draft.provider_id,
                )
                .with_for_update()
            )
            if identity is not None:
                account = await session.get(Account, identity.account_id)
                return existing_account_outcome(
                    account,
                    identity,
                    draft=draft,
                    company_id=context.company.id,
                    chart_id=chart.id,
                )
            code_conflict = await session.scalar(
                select(Account.id).where(
                    Account.company_id == context.company.id, Account.code == draft.code
                )
            )
            if code_conflict is not None:
                return "held"
            account = Account(
                company_id=context.company.id,
                chart_version_id=chart.id,
                code=draft.code,
                name=draft.name,
                classification=draft.classification,
                normal_balance=draft.normal_balance,
                status=draft.status,
                effective_from=draft.effective_from,
            )
            session.add(account)
            await session.flush()
            session.add(
                AccountSourceIdentity(
                    company_id=context.company.id,
                    account_id=account.id,
                    source_system="quickbooks_online",
                    source_company_id=realm_id,
                    source_account_id=draft.provider_id,
                    source_code=draft.code,
                    source_type=draft.source_type,
                    source_subtype=draft.source_subtype,
                    source_checksum=draft.source_checksum,
                )
            )
            AuditService.stage(
                session,
                AuditEntry(
                    action="qbo.account.admitted",
                    resource_type="accounting_account",
                    resource_id=account.id,
                    actor_user_id=context.user.id,
                    company_id=context.company.id,
                    details={
                        "provider_record_id": draft.provider_id,
                        "source_checksum": draft.source_checksum,
                        "opening_balance_authority": "none",
                        "control_assignment_authority": "none",
                    },
                ),
            )
            return "created"


def _text(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return value.strip() if isinstance(value, str) else ""


def _optional_text(payload: Mapping[str, object], key: str) -> str | None:
    value = _text(payload, key)
    return value or None


qbo_chart_admission_service = QboChartAdmissionService()
