"""Read-only bank connectivity and financial-intelligence contracts.

Provider credentials and access tokens are represented only by opaque secret
references.  This module has no money-movement, payment, or journal-posting API.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from itertools import pairwise
from typing import Protocol
from uuid import UUID

from app.accounting.banking import NormalizedBankEvidence


class BankingIntegrityError(ValueError):
    """Provider evidence cannot safely enter the read-only banking boundary."""


class AccountKind(StrEnum):
    CHECKING = "checking"
    SAVINGS = "savings"
    CREDIT_CARD = "credit_card"


@dataclass(frozen=True, slots=True)
class SecretReference:
    provider: str
    reference: str

    def validate(self) -> None:
        if self.provider not in {"aws_secrets_manager", "gcp_secret_manager", "vault"}:
            raise BankingIntegrityError(
                "An approved protected secret provider is required"
            )
        if not self.reference.strip() or any(
            token in self.reference.lower()
            for token in ("password=", "secret=", "access_token=")
        ):
            raise BankingIntegrityError("Only an opaque secret reference is permitted")


@dataclass(frozen=True, slots=True)
class ReadOnlyConnection:
    company_id: UUID
    provider: str
    institution_id: str
    institution_name: str
    item_id: str
    token_reference: SecretReference
    consent_expires_at: datetime | None
    products: tuple[str, ...]

    def validate(self) -> None:
        self.token_reference.validate()
        if self.provider != "plaid":
            raise BankingIntegrityError("The provider adapter is not qualified")
        if self.institution_name.casefold() != "chase":
            raise BankingIntegrityError("This qualification is restricted to Chase")
        allowed = {"transactions", "balance", "recurring_transactions"}
        if not self.products or not set(self.products) <= allowed:
            raise BankingIntegrityError(
                "Only approved read-only products are permitted"
            )


@dataclass(frozen=True, slots=True)
class ProviderAccount:
    provider_account_id: str
    name: str
    mask: str
    kind: AccountKind
    currency: str
    current_balance: Decimal
    available_balance: Decimal | None
    balance_as_of: datetime


@dataclass(frozen=True, slots=True)
class ProviderTransaction:
    transaction_id: str
    account_id: str
    amount: Decimal
    currency: str
    posted_date: date
    authorized_date: date | None
    name: str
    pending: bool
    pending_transaction_id: str | None = None
    category: str | None = None
    merchant_name: str | None = None


@dataclass(frozen=True, slots=True)
class SyncPage:
    added: tuple[ProviderTransaction, ...]
    modified: tuple[ProviderTransaction, ...]
    removed_ids: tuple[str, ...]
    next_cursor: str
    has_more: bool
    request_id: str
    as_of: datetime


class ReadOnlyBankProvider(Protocol):
    def accounts(
        self, connection: ReadOnlyConnection
    ) -> tuple[ProviderAccount, ...]: ...
    def sync(self, connection: ReadOnlyConnection, cursor: str | None) -> SyncPage: ...


@dataclass(frozen=True, slots=True)
class SyncBatch:
    starting_cursor: str | None
    next_cursor: str
    accounts: tuple[ProviderAccount, ...]
    evidence: tuple[NormalizedBankEvidence, ...]
    removed_ids: tuple[str, ...]
    provider_request_ids: tuple[str, ...]
    acquired_at: datetime
    digest: str


def acquire_read_only_batch(
    provider: ReadOnlyBankProvider,
    connection: ReadOnlyConnection,
    *,
    cursor: str | None,
    max_pages: int = 100,
) -> SyncBatch:
    """Acquire a complete provider partition; callers persist the cursor atomically."""
    connection.validate()
    accounts = provider.accounts(connection)
    if not accounts or len({item.provider_account_id for item in accounts}) != len(
        accounts
    ):
        raise BankingIntegrityError("Provider accounts must be present and unique")
    current_cursor = cursor
    evidence: list[NormalizedBankEvidence] = []
    removed: list[str] = []
    request_ids: list[str] = []
    acquired_at: datetime | None = None
    for _ in range(max_pages):
        page = provider.sync(connection, current_cursor)
        if not page.next_cursor or page.next_cursor == current_cursor:
            raise BankingIntegrityError("Provider sync cursor did not advance")
        acquired_at = page.as_of
        request_ids.append(page.request_id)
        removed.extend(page.removed_ids)
        evidence.extend(
            _normalize(item, page.as_of) for item in page.added + page.modified
        )
        current_cursor = page.next_cursor
        if not page.has_more:
            break
    else:
        raise BankingIntegrityError("Provider sync exceeded the bounded page limit")
    if acquired_at is None or current_cursor is None:
        raise BankingIntegrityError("Provider returned no sync evidence")
    canonical = {
        "company_id": str(connection.company_id),
        "item_id": connection.item_id,
        "starting_cursor": cursor,
        "next_cursor": current_cursor,
        "accounts": [item.provider_account_id for item in accounts],
        "transactions": [item.source_digest for item in evidence],
        "removed": sorted(set(removed)),
        "requests": request_ids,
    }
    digest = hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()
    return SyncBatch(
        cursor,
        current_cursor,
        accounts,
        tuple(evidence),
        tuple(sorted(set(removed))),
        tuple(request_ids),
        acquired_at,
        digest,
    )


def _normalize(item: ProviderTransaction, as_of: datetime) -> NormalizedBankEvidence:
    if item.amount == 0:
        raise BankingIntegrityError("Zero-value provider transactions are not admitted")
    direction = "outflow" if item.amount > 0 else "inflow"
    amount = abs(item.amount)
    payload = {
        "transaction_id": item.transaction_id,
        "account_id": item.account_id,
        "amount": str(item.amount),
        "currency": item.currency,
        "posted_date": item.posted_date.isoformat(),
        "authorized_date": item.authorized_date.isoformat()
        if item.authorized_date
        else None,
        "pending": item.pending,
        "pending_transaction_id": item.pending_transaction_id,
        "category": item.category,
        "name": item.name,
    }
    kind = _kind(item)
    return NormalizedBankEvidence(
        external_transaction_id=item.transaction_id,
        source_version="plaid.transactions-sync.v1",
        source_digest=hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()
        ).hexdigest(),
        acquired_at=as_of,
        source_as_of=as_of,
        posted_date=item.posted_date,
        effective_date=item.authorized_date,
        amount=amount,
        currency=item.currency,
        direction=direction,
        kind=kind,
        description=item.name,
        memo=item.merchant_name,
        state="pending" if item.pending else "posted",
        related_identity=item.pending_transaction_id,
        group_key=item.account_id,
    )


def _kind(item: ProviderTransaction) -> str:
    value = (item.category or "").casefold()
    name = item.name.casefold()
    if "transfer" in value or "transfer" in name:
        return "transfer"
    if "payroll" in value or "payroll" in name:
        return "payroll"
    if item.amount < 0:
        return "deposit"
    if "fee" in value:
        return "fee"
    return "withdrawal"


@dataclass(frozen=True, slots=True)
class CashPosition:
    currency: str
    current: Decimal
    available: Decimal | None
    as_of: datetime
    account_count: int


def consolidate_cash(accounts: tuple[ProviderAccount, ...]) -> CashPosition:
    cash = tuple(
        item
        for item in accounts
        if item.kind in {AccountKind.CHECKING, AccountKind.SAVINGS}
    )
    if not cash or len({item.currency for item in cash}) != 1:
        raise BankingIntegrityError(
            "A single-currency cash account population is required"
        )
    available_balances = [item.available_balance for item in cash]
    available = (
        None
        if any(value is None for value in available_balances)
        else sum(
            (value for value in available_balances if value is not None), Decimal(0)
        )
    )
    return CashPosition(
        cash[0].currency,
        sum((item.current_balance for item in cash), Decimal(0)),
        available,
        min(item.balance_as_of for item in cash),
        len(cash),
    )


@dataclass(frozen=True, slots=True)
class TransferPair:
    outflow_id: str
    inflow_id: str
    amount: Decimal
    confidence: str
    income_expense_effect: Decimal = Decimal(0)


def identify_internal_transfers(
    evidence: tuple[NormalizedBankEvidence, ...], *, date_tolerance_days: int = 2
) -> tuple[TransferPair, ...]:
    result: list[TransferPair] = []
    used: set[str] = set()
    for outflow in evidence:
        if outflow.direction != "outflow" or outflow.external_transaction_id in used:
            continue
        candidates = [
            inflow
            for inflow in evidence
            if inflow.direction == "inflow"
            and inflow.external_transaction_id not in used
            and inflow.group_key != outflow.group_key
            and inflow.amount == outflow.amount
            and inflow.currency == outflow.currency
            and abs((inflow.posted_date - outflow.posted_date).days)
            <= date_tolerance_days
            and (inflow.kind == "transfer" or outflow.kind == "transfer")
        ]
        if len(candidates) == 1:
            inflow = candidates[0]
            result.append(
                TransferPair(
                    outflow.external_transaction_id,
                    inflow.external_transaction_id,
                    outflow.amount,
                    "exact_amount_date_distinct_accounts",
                )
            )
            used.update(
                (outflow.external_transaction_id, inflow.external_transaction_id)
            )
    return tuple(result)


@dataclass(frozen=True, slots=True)
class FinancialIntelligenceInput:
    company_id: UUID
    currency: str
    actual_cash: Decimal
    available_cash: Decimal | None
    balance_as_of: datetime
    upcoming_obligations: Decimal | None
    payroll_requirement: Decimal | None
    debt_service_requirement: Decimal | None
    operating_break_even_revenue: Decimal | None
    projected_collections: Decimal | None
    projection_end: date
    evidence_digest: str

    @property
    def projected_cash(self) -> Decimal | None:
        values = (
            self.available_cash,
            self.upcoming_obligations,
            self.payroll_requirement,
            self.debt_service_requirement,
            self.projected_collections,
        )
        if any(value is None for value in values):
            return None
        available_cash = self.available_cash
        projected_collections = self.projected_collections
        upcoming_obligations = self.upcoming_obligations
        payroll_requirement = self.payroll_requirement
        debt_service_requirement = self.debt_service_requirement
        assert (
            available_cash is not None
            and projected_collections is not None
            and upcoming_obligations is not None
            and payroll_requirement is not None
            and debt_service_requirement is not None
        )
        return (
            available_cash
            + projected_collections
            - upcoming_obligations
            - payroll_requirement
            - debt_service_requirement
        )

    @property
    def projected_shortfall(self) -> Decimal | None:
        projected = self.projected_cash
        return None if projected is None else max(Decimal(0), -projected)

    @property
    def required_collection_target(self) -> Decimal | None:
        values = (
            self.available_cash,
            self.upcoming_obligations,
            self.payroll_requirement,
            self.debt_service_requirement,
        )
        if any(value is None for value in values):
            return None
        available_cash = self.available_cash
        upcoming_obligations = self.upcoming_obligations
        payroll_requirement = self.payroll_requirement
        debt_service_requirement = self.debt_service_requirement
        assert (
            available_cash is not None
            and upcoming_obligations is not None
            and payroll_requirement is not None
            and debt_service_requirement is not None
        )
        return max(
            Decimal(0),
            upcoming_obligations
            + payroll_requirement
            + debt_service_requirement
            - available_cash,
        )


def financial_intelligence_input(
    *,
    company_id: UUID,
    cash: CashPosition,
    projection_end: date,
    upcoming_obligations: Decimal | None,
    payroll_requirement: Decimal | None,
    debt_service_requirement: Decimal | None,
    operating_break_even_revenue: Decimal | None,
    projected_collections: Decimal | None,
    evidence_digests: tuple[str, ...],
) -> FinancialIntelligenceInput:
    if not evidence_digests or any(len(item) != 64 for item in evidence_digests):
        raise BankingIntegrityError("Explicit source evidence is required")
    digest = hashlib.sha256(
        json.dumps(
            {
                "company_id": str(company_id),
                "cash": str(cash.current),
                "as_of": cash.as_of.isoformat(),
                "projection_end": projection_end.isoformat(),
                "evidence": sorted(evidence_digests),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return FinancialIntelligenceInput(
        company_id,
        cash.currency,
        cash.current,
        cash.available,
        cash.as_of,
        upcoming_obligations,
        payroll_requirement,
        debt_service_requirement,
        operating_break_even_revenue,
        projected_collections,
        projection_end,
        digest,
    )


def recurring_debt_candidates(
    evidence: tuple[NormalizedBankEvidence, ...], *, minimum_occurrences: int = 3
) -> tuple[tuple[str, Decimal, tuple[str, ...]], ...]:
    groups: dict[tuple[str, Decimal], list[NormalizedBankEvidence]] = {}
    for item in evidence:
        if item.direction == "outflow" and any(
            token in item.description.casefold()
            for token in ("loan", "capital", "finance")
        ):
            groups.setdefault((item.description.casefold(), item.amount), []).append(
                item
            )
    result = []
    for (description, amount), rows in groups.items():
        ordered = sorted(rows, key=lambda item: item.posted_date)
        if len(ordered) < minimum_occurrences:
            continue
        intervals = [
            (right.posted_date - left.posted_date).days
            for left, right in pairwise(ordered)
        ]
        if intervals and all(25 <= interval <= 35 for interval in intervals):
            result.append(
                (
                    description,
                    amount,
                    tuple(item.external_transaction_id for item in ordered),
                )
            )
    return tuple(result)


@dataclass(frozen=True, slots=True)
class HistoricalCoverage:
    requested_start: date
    provider_start: date | None
    provider_end: date | None
    complete_through: date | None
    gap_start: date | None
    gap_end: date | None
    supplemental_formats: tuple[str, ...]
    state: str


def assess_historical_coverage(
    *, requested_start: date, evidence: tuple[NormalizedBankEvidence, ...], today: date
) -> HistoricalCoverage:
    """Describe provider coverage without treating a first row as proof of completeness."""
    posted = tuple(item for item in evidence if item.state == "posted")
    if not posted:
        return HistoricalCoverage(
            requested_start,
            None,
            None,
            None,
            requested_start,
            today,
            ("CSV", "OFX", "QFX", "PDF_STATEMENT"),
            "NO_PROVIDER_EVIDENCE",
        )

    provider_start = min(item.posted_date for item in posted)
    provider_end = max(item.posted_date for item in posted)
    if provider_start > requested_start:
        return HistoricalCoverage(
            requested_start,
            provider_start,
            provider_end,
            provider_end,
            requested_start,
            provider_start - timedelta(days=1),
            ("CSV", "OFX", "QFX", "PDF_STATEMENT"),
            "SUPPLEMENT_REQUIRED",
        )
    return HistoricalCoverage(
        requested_start,
        provider_start,
        provider_end,
        provider_end,
        None,
        None,
        (),
        "PROVIDER_RANGE_PRESENT_UNVERIFIED",
    )


@dataclass(frozen=True, slots=True)
class RollingCashForecast:
    horizon_days: int
    actual_cash: Decimal
    available_cash: Decimal | None
    projected_cash: Decimal | None
    projected_shortfall: Decimal | None
    projection_end: date
    completeness: str
    evidence_digest: str


def rolling_cash_forecasts(
    inputs: tuple[FinancialIntelligenceInput, ...],
) -> tuple[RollingCashForecast, ...]:
    """Expose only the governed 7/14/30/60/90-day forecast horizons."""
    required = (7, 14, 30, 60, 90)
    if len(inputs) != len(required):
        raise BankingIntegrityError("All five governed forecast horizons are required")
    ordered = tuple(sorted(inputs, key=lambda item: item.projection_end))
    anchor = ordered[0].balance_as_of.date()
    horizons = tuple((item.projection_end - anchor).days for item in ordered)
    if horizons != required:
        raise BankingIntegrityError(
            "Forecast periods must be 7, 14, 30, 60, and 90 days"
        )
    if len({item.company_id for item in ordered}) != 1:
        raise BankingIntegrityError("Cross-Company forecast composition is prohibited")
    return tuple(
        RollingCashForecast(
            horizon,
            item.actual_cash,
            item.available_cash,
            item.projected_cash,
            item.projected_shortfall,
            item.projection_end,
            "COMPLETE" if item.projected_cash is not None else "MISSING_INPUTS",
            item.evidence_digest,
        )
        for horizon, item in zip(required, ordered, strict=True)
    )


@dataclass(frozen=True, slots=True)
class ExternalAccountingEvidence:
    source_system: str
    source_identity: str
    bank_account_identity: str
    transaction_date: date
    amount: Decimal
    direction: str
    currency: str
    source_digest: str
    explicit_bank_transaction_id: str | None = None
    target_type: str | None = None
    target_identity: str | None = None


@dataclass(frozen=True, slots=True)
class CrossSourceDisposition:
    bank_transaction_id: str
    accounting_identity: str | None
    state: str
    reason: str
    revenue_expense_effect: Decimal | None


def reconcile_accounting_evidence(
    bank: tuple[NormalizedBankEvidence, ...],
    accounting: tuple[ExternalAccountingEvidence, ...],
    transfers: tuple[TransferPair, ...] = (),
) -> tuple[CrossSourceDisposition, ...]:
    """Reconcile QBO/native evidence without creating Accounting or revenue truth."""
    transfer_ids = {
        value for pair in transfers for value in (pair.outflow_id, pair.inflow_id)
    }
    result: list[CrossSourceDisposition] = []
    for row in bank:
        if row.external_transaction_id in transfer_ids:
            result.append(
                CrossSourceDisposition(
                    row.external_transaction_id,
                    None,
                    "INTERNAL_TRANSFER",
                    "Paired distinct-account legs are company-cash neutral.",
                    Decimal(0),
                )
            )
            continue
        explicit = tuple(
            item
            for item in accounting
            if item.explicit_bank_transaction_id == row.external_transaction_id
        )
        if len(explicit) == 1:
            item = explicit[0]
            result.append(
                CrossSourceDisposition(
                    row.external_transaction_id,
                    f"{item.source_system}:{item.source_identity}",
                    "EXACT",
                    "Explicit bank transaction lineage.",
                    Decimal(0),
                )
            )
            continue
        if len(explicit) > 1:
            result.append(
                CrossSourceDisposition(
                    row.external_transaction_id,
                    None,
                    "CONFLICT",
                    "Multiple accounting records claim the same explicit bank lineage.",
                    None,
                )
            )
            continue
        possible = tuple(
            item
            for item in accounting
            if item.amount == row.amount
            and item.direction == row.direction
            and item.currency == row.currency
            and item.transaction_date == (row.effective_date or row.posted_date)
            and item.bank_account_identity == row.group_key
        )
        if len(possible) == 1:
            item = possible[0]
            result.append(
                CrossSourceDisposition(
                    row.external_transaction_id,
                    f"{item.source_system}:{item.source_identity}",
                    "REVIEW_REQUIRED",
                    "Value/date/account agree but explicit provider lineage is absent.",
                    None,
                )
            )
        elif len(possible) > 1:
            result.append(
                CrossSourceDisposition(
                    row.external_transaction_id,
                    None,
                    "AMBIGUOUS",
                    "Multiple value/date/account candidates require review.",
                    None,
                )
            )
        else:
            result.append(
                CrossSourceDisposition(
                    row.external_transaction_id,
                    None,
                    "UNMATCHED",
                    "No authoritative accounting candidate.",
                    None,
                )
            )
    return tuple(result)
