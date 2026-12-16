"""Operator read/command projections over canonical Banking authority."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.bank_statement_import import (
    legacy_statement_source_digest,
    statement_kind,
    statement_related_identity,
    statement_source_digest,
    statement_v2_identity,
)
from app.accounting.banking import (
    NormalizedBankEvidence,
    bank_authority_service,
    governed_statement_transactions,
    malformed_statement_transactions,
    normalize_evidence,
    statement_binding_key,
    statement_binding_prefix,
    statement_evidence_binding,
)
from app.accounting.banking_schemas import (
    BankAccountResponse,
    BankAccountSummary,
    BankDrilldownResponse,
    BankImportConfirmRequest,
    BankImportConfirmResponse,
    BankImportDisposition,
    BankImportPreviewRequest,
    BankImportPreviewResponse,
    BankMatchReviewItem,
    BankReconciliationPreviewRequest,
    BankReconciliationPreviewResponse,
    BankReconciliationResponse,
    BankTransactionIngest,
    BankTransactionResponse,
    CashFlowResponse,
    CashFlowSection,
)
from app.accounting.errors import (
    AccountingConflict,
    AccountingNotFound,
    AccountingValidation,
)
from app.accounting.models import (
    BankAccount,
    BankReconciliation,
    BankTransaction,
    BankTransactionMatch,
    Journal,
    JournalLine,
)
from app.core.config import settings
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.users.models import User


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _signed(direction: str, amount: Decimal) -> Decimal:
    return amount if direction == "inflow" else -amount


def _validate_statement_provenance(
    request: BankImportPreviewRequest, *, account: BankAccount
) -> None:
    evidence = request.source_evidence
    has_ofx_rows = any(
        row.source_version == "chase.statement.v3" for row in request.transactions
    )
    if not evidence:
        if has_ofx_rows:
            raise AccountingValidation("statement_provenance_missing")
        return
    if evidence.get("contract") != "chase.statement.provenance.v1":
        raise AccountingValidation("statement_provenance_contract_invalid")
    statement_format = evidence.get("format")
    if statement_format not in {"csv", "ofx", "qfx"}:
        raise AccountingValidation("statement_provenance_format_invalid")
    raw_digest = evidence.get("raw_content_sha256")
    if not isinstance(raw_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", raw_digest):
        raise AccountingValidation("statement_provenance_digest_invalid")
    if not has_ofx_rows:
        if statement_format != "csv":
            raise AccountingValidation("statement_provenance_format_invalid")
        return
    if statement_format not in {"ofx", "qfx"}:
        raise AccountingValidation("statement_provenance_format_invalid")
    if evidence.get("account_identity") != account.source_account_id:
        raise AccountingValidation("statement_provenance_account_mismatch")
    if evidence.get("currency") != account.currency:
        raise AccountingValidation("statement_provenance_currency_mismatch")
    for key, expected in (
        ("declared_period_start", request.period_start),
        ("declared_period_end", request.period_end),
    ):
        value = evidence.get(key)
        if value is not None and value != expected.isoformat():
            raise AccountingValidation("statement_provenance_period_mismatch")
    if any(
        row.posted_date < request.period_start or row.posted_date > request.period_end
        for row in request.transactions
    ):
        raise AccountingValidation("statement_provenance_period_mismatch")
    ledger_balance = evidence.get("ledger_balance")
    if ledger_balance is not None:
        try:
            parsed_ledger_balance = Decimal(str(ledger_balance))
        except (InvalidOperation, ValueError) as error:
            raise AccountingValidation(
                "statement_provenance_balance_mismatch"
            ) from error
        if (
            not parsed_ledger_balance.is_finite()
            or request.ending_balance is None
            or parsed_ledger_balance != request.ending_balance
        ):
            raise AccountingValidation("statement_provenance_balance_mismatch")
    ledger_date = evidence.get("ledger_balance_as_of")
    if ledger_date is not None:
        try:
            date.fromisoformat(str(ledger_date))
        except ValueError as error:
            raise AccountingValidation(
                "statement_provenance_balance_date_invalid"
            ) from error
    bank_identity = evidence.get("bank_identity")
    if bank_identity is not None and (
        not isinstance(bank_identity, str) or not bank_identity.strip()
    ):
        raise AccountingValidation("statement_provenance_bank_invalid")


def _statement_binding_for_request(
    request: BankImportPreviewRequest,
) -> str:
    # Acquisition timestamps prove custody timing but are not statement
    # semantics. Exact re-acquisition of the same provider evidence must retain
    # the same persisted binding, while any provenance or row digest change
    # produces a distinct binding.
    evidence_digest = _digest(
        {
            "statement_identity": request.statement_identity,
            "period_start": request.period_start.isoformat(),
            "period_end": request.period_end.isoformat(),
            "opening_balance": request.opening_balance,
            "ending_balance": request.ending_balance,
            "source_evidence": request.source_evidence,
            "transactions": [
                {
                    "source_system": row.source_system,
                    "external_transaction_id": row.external_transaction_id,
                    "related_identity": row.related_identity,
                    "source_version": row.source_version,
                    "source_digest": row.source_digest,
                }
                for row in request.transactions
            ],
        }
    )
    ledger_date_raw = request.source_evidence.get("ledger_balance_as_of")
    ledger_date = (
        date.fromisoformat(str(ledger_date_raw))
        if ledger_date_raw is not None
        else None
    )
    return statement_binding_key(
        statement_identity=request.statement_identity,
        preview_digest=evidence_digest,
        period_start=request.period_start,
        period_end=request.period_end,
        opening_balance=request.opening_balance,
        ending_balance=request.ending_balance,
        ledger_balance_as_of=ledger_date,
    )


def _statement_semantics_match(
    prior: BankTransaction, row: BankTransactionIngest
) -> bool:
    fields = (
        "source_system",
        "external_transaction_id",
        "related_identity",
        "source_version",
        "posted_date",
        "effective_date",
        "amount",
        "currency",
        "direction",
        "kind",
        "description",
        "memo",
        "state",
    )
    return all(hasattr(prior, field) for field in fields) and all(
        getattr(prior, field) == getattr(row, field) for field in fields
    )


def _legacy_statement_semantics_match(
    prior: BankTransaction, row: BankTransactionIngest
) -> bool:
    fields = (
        "posted_date",
        "amount",
        "currency",
        "direction",
        "description",
        "memo",
    )
    return all(hasattr(prior, field) for field in fields) and all(
        getattr(prior, field) == getattr(row, field) for field in fields
    )


def _statement_row_digest_matches(
    row: BankTransactionIngest, *, account_identity: str | None
) -> bool:
    is_chase_version = row.source_version.startswith("chase.statement.")
    if row.source_system != "chase_statement" and not is_chase_version:
        return True
    if row.source_system != "chase_statement" or not is_chase_version:
        return False
    if (
        row.effective_date is not None
        or row.acquired_at != row.source_as_of
        or row.kind != statement_kind(row.description)
        or row.state != "posted"
        or len(row.description) > 500
        or (row.memo is not None and len(row.memo) > 2000)
    ):
        return False
    if row.source_version == "chase.statement.v2":
        generated_identity = statement_v2_identity(row)
        if row.group_key is not None or (
            row.related_identity
            != (
                statement_related_identity(row)
                if row.external_transaction_id == generated_identity
                else None
            )
        ):
            return False
    elif (
        row.source_version == "chase.statement.v3" and row.related_identity is not None
    ):
        return False
    try:
        expected = statement_source_digest(
            row,
            account_identity=(
                account_identity if row.source_version == "chase.statement.v3" else None
            ),
        )
    except AccountingValidation:
        return False
    return row.source_digest == expected


def _statement_binding_matches(
    prior: BankTransaction,
    row: BankTransactionIngest,
    statement_identity: str,
    expected_binding: str,
) -> bool:
    if (
        row.source_system != "chase_statement"
        or getattr(prior, "source_version", None) == "chase.statement.v1"
    ):
        return True
    binding = getattr(prior, "group_key", None)
    persisted = statement_evidence_binding(binding, statement_identity)
    if persisted is None:
        return False
    # Legacy exact replays remain idempotent, but reconciliation separately
    # rejects them until original statement scope is re-admitted.
    return binding == expected_binding if persisted.has_original_scope else True


def _reconciliation_scope_blockers(
    selected: tuple[BankTransaction, ...],
    requested_ids: tuple[UUID, ...],
    *,
    account_currency: str,
    statement_identity: str,
    period_start: date,
    period_end: date,
    beginning_balance: Decimal,
    ending_balance: Decimal,
    outstanding_total: Decimal,
) -> list[str]:
    blockers: list[str] = []
    if not selected:
        blockers.append("PERSISTED_STATEMENT_EVIDENCE_REQUIRED")
    if len(requested_ids) != len(set(requested_ids)):
        blockers.append("DUPLICATE_CLEARED_TRANSACTION")
    if len(selected) != len(set(requested_ids)):
        blockers.append("CLEARED_TRANSACTION_SCOPE_MISMATCH")
    if any(row.currency != account_currency for row in selected):
        blockers.append("CLEARED_TRANSACTION_CURRENCY_MISMATCH")
    if any(
        not isinstance(getattr(row, "source_digest", None), str)
        or len(row.source_digest) != 64
        or any(character not in "0123456789abcdef" for character in row.source_digest)
        for row in selected
    ):
        blockers.append("PERSISTED_TRANSACTION_EVIDENCE_INVALID")
    prefix = statement_binding_prefix(statement_identity)
    bindings = {getattr(row, "group_key", None) for row in selected}
    binding = next(iter(bindings), None)
    statement_evidence = statement_evidence_binding(binding, statement_identity)
    if selected and (
        len(bindings) != 1
        or not isinstance(binding, str)
        or not binding.startswith(prefix)
        or statement_evidence is None
    ):
        blockers.append("STATEMENT_EVIDENCE_UNBOUND")
    elif selected and statement_evidence is not None:
        if not statement_evidence.has_original_scope:
            blockers.append("STATEMENT_PROVENANCE_REQUIRED")
        elif (
            statement_evidence.period_start != period_start
            or statement_evidence.period_end != period_end
        ):
            blockers.append("STATEMENT_PERIOD_MISMATCH")
        if statement_evidence.ending_balance != ending_balance:
            blockers.append("STATEMENT_ENDING_BALANCE_MISMATCH")
        if (
            statement_evidence.opening_balance is not None
            and statement_evidence.opening_balance != beginning_balance
        ):
            blockers.append("STATEMENT_OPENING_BALANCE_MISMATCH")
    if outstanding_total != 0:
        blockers.append("OUTSTANDING_EVIDENCE_UNAVAILABLE")
    return blockers


@dataclass(frozen=True)
class _BankFeedHealth:
    state: Literal["CURRENT", "STALE", "NO_EVIDENCE"]
    latest_source_as_of: datetime | None
    stale_since: datetime | None
    source_age_hours: int | None
    stale_after_hours: int


class BankingOperatorService:
    def __init__(
        self,
        *,
        stale_after_hours: int | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._stale_after_hours = (
            settings.bank_feed_stale_after_hours
            if stale_after_hours is None
            else stale_after_hours
        )
        if self._stale_after_hours < 1:
            raise ValueError("Bank feed stale cadence must be at least one hour")
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def _utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def _feed_health(
        self, transactions: tuple[BankTransaction, ...], *, observed_at: datetime
    ) -> _BankFeedHealth:
        source_times = tuple(
            self._utc(row.source_as_of)
            for row in transactions
            if row.source_as_of is not None
        )
        if not source_times:
            return _BankFeedHealth(
                state="NO_EVIDENCE",
                latest_source_as_of=None,
                stale_since=None,
                source_age_hours=None,
                stale_after_hours=self._stale_after_hours,
            )
        latest = max(source_times)
        observed = self._utc(observed_at)
        stale_at = latest + timedelta(hours=self._stale_after_hours)
        is_stale = observed >= stale_at
        age = max(0, int((observed - latest).total_seconds() // 3600))
        return _BankFeedHealth(
            state="STALE" if is_stale else "CURRENT",
            latest_source_as_of=latest,
            stale_since=stale_at if is_stale else None,
            source_age_hours=age,
            stale_after_hours=self._stale_after_hours,
        )

    async def reconciliation_response(
        self, session: AsyncSession, row: BankReconciliation
    ) -> BankReconciliationResponse:
        preparer = await session.get(User, row.preparer_user_id)
        reviewer = (
            await session.get(User, row.reviewer_user_id)
            if row.reviewer_user_id is not None
            else None
        )
        values = {
            column.name: getattr(row, column.name)
            for column in BankReconciliation.__table__.columns
        }
        values["prepared_by"] = {
            "display_name": preparer.display_name if preparer else "Unavailable user",
            "occurred_at": row.submitted_at or row.prepared_at,
        }
        values["reviewed_by"] = (
            {
                "display_name": reviewer.display_name,
                "occurred_at": row.closed_at,
            }
            if reviewer is not None and row.closed_at is not None
            else None
        )
        return BankReconciliationResponse.model_validate(values)

    async def _account(
        self, session: AsyncSession, company_id: UUID, account_id: UUID
    ) -> BankAccount:
        account = await session.scalar(
            select(BankAccount).where(
                BankAccount.company_id == company_id,
                BankAccount.id == account_id,
            )
        )
        if account is None:
            raise AccountingNotFound("Bank account was not found")
        return account

    async def summaries(
        self, session: AsyncSession, *, company_id: UUID
    ) -> tuple[BankAccountSummary, ...]:
        observed_at = self._clock()
        accounts = tuple(
            (
                await session.scalars(
                    select(BankAccount)
                    .where(BankAccount.company_id == company_id)
                    .order_by(BankAccount.account_name)
                )
            ).all()
        )
        result: list[BankAccountSummary] = []
        for account in accounts:
            transactions = tuple(
                (
                    await session.scalars(
                        select(BankTransaction).where(
                            BankTransaction.company_id == company_id,
                            BankTransaction.bank_account_id == account.id,
                        )
                    )
                ).all()
            )
            matches = tuple(
                (
                    await session.scalars(
                        select(BankTransactionMatch)
                        .join(
                            BankTransaction,
                            BankTransaction.id
                            == BankTransactionMatch.bank_transaction_id,
                        )
                        .where(
                            BankTransactionMatch.company_id == company_id,
                            BankTransaction.bank_account_id == account.id,
                        )
                    )
                ).all()
            )
            counts = Counter(row.state for row in matches)
            matched_ids = {row.bank_transaction_id for row in matches}
            latest = await session.scalar(
                select(BankReconciliation)
                .where(
                    BankReconciliation.company_id == company_id,
                    BankReconciliation.bank_account_id == account.id,
                    BankReconciliation.status == "closed",
                )
                .order_by(BankReconciliation.period_end.desc())
                .limit(1)
            )
            active = await session.scalar(
                select(BankReconciliation)
                .where(
                    BankReconciliation.company_id == company_id,
                    BankReconciliation.bank_account_id == account.id,
                    BankReconciliation.status != "closed",
                )
                .order_by(BankReconciliation.prepared_at.desc())
                .limit(1)
            )
            feed_health = self._feed_health(transactions, observed_at=observed_at)
            result.append(
                BankAccountSummary(
                    account=BankAccountResponse.model_validate(account),
                    feed_health=feed_health.state,
                    latest_source_as_of=feed_health.latest_source_as_of,
                    stale_since=feed_health.stale_since,
                    source_age_hours=feed_health.source_age_hours,
                    stale_after_hours=feed_health.stale_after_hours,
                    imported_count=len(transactions),
                    matched_count=counts["matched"],
                    unmatched_count=sum(
                        1 for row in transactions if row.id not in matched_ids
                    )
                    + counts["unmatched"],
                    review_required_count=counts["review_required"]
                    + counts["ambiguous"],
                    transfer_candidate_count=counts["transfer_candidate"],
                    active_reconciliation_state=active.status if active else "none",
                    current_difference=active.difference if active else None,
                    last_reconciled_through=latest.period_end if latest else None,
                    latest_closed_reconciliation=(
                        await self.reconciliation_response(session, latest)
                        if latest
                        else None
                    ),
                )
            )
        return tuple(result)

    async def preview_import(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        account_id: UUID,
        request: BankImportPreviewRequest,
    ) -> BankImportPreviewResponse:
        account = await self._account(session, company_id, account_id)
        _validate_statement_provenance(request, account=account)
        payload = request.model_dump(mode="json") | {
            "bank_account_id": str(account_id),
            "company_id": str(company_id),
        }
        preview_digest = _digest(payload)
        expected_statement_binding = _statement_binding_for_request(request)
        query_identities = {
            identity
            for row in request.transactions
            for identity in (row.external_transaction_id, row.related_identity)
            if identity is not None
        }
        alias_counts = Counter(
            (row.source_system, alias)
            for row in request.transactions
            for alias in {row.external_transaction_id, row.related_identity}
            if alias is not None
        )
        existing = {
            (row.source_system, row.external_transaction_id): row
            for row in (
                await session.scalars(
                    select(BankTransaction).where(
                        BankTransaction.company_id == company_id,
                        BankTransaction.bank_account_id == account_id,
                        BankTransaction.external_transaction_id.in_(
                            tuple(query_identities)
                        ),
                    )
                )
            ).all()
        }
        dispositions: list[BankImportDisposition] = []
        for row in request.transactions:
            disposition, reason = "new", "New source identity."
            account_binding = (
                f"statement-account:"
                f"{hashlib.sha256(account.source_account_id.encode()).hexdigest()}"
                if getattr(account, "source_account_id", None)
                else None
            )
            if (
                row.source_version == "chase.statement.v3"
                and (account_binding is None or row.group_key != account_binding)
            ) or (
                row.group_key
                and row.group_key.startswith("statement-account:")
                and (account_binding is None or row.group_key != account_binding)
            ):
                disposition, reason = (
                    "invalid",
                    "Statement account differs from selected bank account.",
                )
            elif row.currency != account.currency:
                disposition, reason = (
                    "invalid",
                    "Transaction currency differs from bank account.",
                )
            elif not _statement_row_digest_matches(
                row, account_identity=getattr(account, "source_account_id", None)
            ):
                disposition, reason = (
                    "invalid",
                    "Statement row digest does not match transaction semantics.",
                )
            else:
                try:
                    normalize_evidence(
                        NormalizedBankEvidence(
                            **row.model_dump(exclude={"source_system"})
                        )
                    )
                except AccountingValidation as error:
                    disposition, reason = "invalid", str(error)
            if disposition != "invalid":
                identity = (row.source_system, row.external_transaction_id)
                prior = existing.get(identity) or (
                    existing.get((row.source_system, row.related_identity))
                    if row.related_identity
                    else None
                )
                if any(
                    alias_counts[(row.source_system, alias)] > 1
                    for alias in {row.external_transaction_id, row.related_identity}
                    if alias is not None
                ):
                    disposition, reason = "duplicate", "Repeated in this batch."
                elif prior and (
                    (
                        prior.source_digest == row.source_digest
                        and _statement_semantics_match(prior, row)
                        and _statement_binding_matches(
                            prior,
                            row,
                            request.statement_identity,
                            expected_statement_binding,
                        )
                    )
                    or (
                        getattr(prior, "source_version", None) == "chase.statement.v1"
                        and prior.source_digest == legacy_statement_source_digest(row)
                        and _legacy_statement_semantics_match(prior, row)
                    )
                ):
                    disposition, reason = (
                        "replay",
                        "Identical evidence is already stored.",
                    )
                elif prior:
                    disposition, reason = "conflict", "Source identity digest changed."
            dispositions.append(
                BankImportDisposition(
                    source_system=row.source_system,
                    source_identity=row.external_transaction_id,
                    disposition=disposition,
                    reason=reason,
                )
            )
        counts = Counter(row.disposition for row in dispositions)
        return BankImportPreviewResponse(
            bank_account_id=account_id,
            **request.model_dump(exclude={"transactions"}),
            transaction_count=len(request.transactions),
            new_count=counts["new"],
            replay_count=counts["replay"],
            duplicate_count=counts["duplicate"],
            conflict_count=counts["conflict"],
            invalid_count=counts["invalid"],
            preview_digest=preview_digest,
            dispositions=tuple(dispositions),
        )

    async def confirm_import(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        account_id: UUID,
        request: BankImportConfirmRequest,
    ) -> BankImportConfirmResponse:
        preview_request = BankImportPreviewRequest.model_validate(
            request.model_dump(exclude={"preview_digest"})
        )
        preview = await self.preview_import(
            session,
            company_id=context.company.id,
            account_id=account_id,
            request=preview_request,
        )
        if preview.preview_digest != request.preview_digest:
            raise AccountingConflict("Import preview evidence changed before confirm")
        dispositions: list[BankImportDisposition] = []
        persisted = replayed = quarantined = 0
        by_identity = {
            (row.source_system, row.source_identity): row
            for row in preview.dispositions
        }
        statement_binding = _statement_binding_for_request(preview_request)
        for row in request.transactions:
            disposition = by_identity[(row.source_system, row.external_transaction_id)]
            if disposition.disposition in {"conflict", "duplicate", "invalid"}:
                quarantined += 1
                dispositions.append(disposition)
                continue
            if disposition.disposition == "replay":
                replayed += 1
                dispositions.append(disposition)
                continue
            await bank_authority_service.ingest(
                session,
                context=context,
                bank_account_id=account_id,
                source_system=row.source_system,
                evidence=NormalizedBankEvidence(
                    **(
                        row.model_dump(exclude={"source_system", "group_key"})
                        | {"group_key": statement_binding}
                    )
                ),
            )
            persisted += 1
            dispositions.append(disposition)
        return BankImportConfirmResponse(
            preview_digest=preview.preview_digest,
            persisted_count=persisted,
            replay_count=replayed,
            quarantined_count=quarantined,
            dispositions=tuple(dispositions),
        )

    async def review_queue(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        account_id: UUID | None = None,
    ) -> tuple[BankMatchReviewItem, ...]:
        statement = (
            select(BankTransaction, BankTransactionMatch)
            .outerjoin(
                BankTransactionMatch,
                (BankTransactionMatch.company_id == BankTransaction.company_id)
                & (BankTransactionMatch.bank_transaction_id == BankTransaction.id),
            )
            .where(BankTransaction.company_id == company_id)
        )
        if account_id is not None:
            statement = statement.where(BankTransaction.bank_account_id == account_id)
        rows = tuple((await session.execute(statement)).all())
        return tuple(
            BankMatchReviewItem(
                transaction=BankTransactionResponse.model_validate(transaction),
                match_id=match.id if match else None,
                match_state=(
                    match.state
                    if match
                    else (
                        "review_required"
                        if transaction.state == "pending"
                        else "unmatched"
                    )
                ),
                target_type=match.target_type if match else None,
                target_identity=match.target_identity if match else None,
                reason_code=(
                    match.reason_code
                    if match
                    else (
                        "PENDING_SOURCE"
                        if transaction.state == "pending"
                        else "NO_DECISION"
                    )
                ),
                deterministic=match.deterministic if match else False,
            )
            for transaction, match in rows
        )

    async def reconciliation_preview(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        account_id: UUID,
        request: BankReconciliationPreviewRequest,
    ) -> BankReconciliationPreviewResponse:
        account = await self._account(session, company_id, account_id)
        prior = await session.scalar(
            select(BankReconciliation)
            .where(
                BankReconciliation.company_id == company_id,
                BankReconciliation.bank_account_id == account_id,
                BankReconciliation.status == "closed",
                BankReconciliation.period_end < request.period_start,
            )
            .order_by(BankReconciliation.period_end.desc())
            .limit(1)
        )
        beginning = (
            prior.ending_balance if prior else (account.opening_balance or Decimal(0))
        )
        if (
            prior is None
            and account.opening_balance is not None
            and account.opening_balance_provenance.get("currency") != account.currency
        ):
            raise AccountingValidation(
                "Opening balance currency must match the bank account currency"
            )
        scoped_transactions = tuple(
            (
                await session.scalars(
                    select(BankTransaction).where(
                        BankTransaction.company_id == company_id,
                        BankTransaction.bank_account_id == account_id,
                        BankTransaction.state == "posted",
                    )
                )
            ).all()
        )
        selected_ids = set(request.cleared_transaction_ids)
        selected = tuple(row for row in scoped_transactions if row.id in selected_ids)
        governed = governed_statement_transactions(
            scoped_transactions, request.statement_identity
        )
        malformed = malformed_statement_transactions(
            scoped_transactions, request.statement_identity
        )
        cleared = sum(
            (_signed(row.direction, row.amount) for row in selected), Decimal(0)
        )
        if any(row.currency != account.currency for row in selected):
            raise AccountingConflict(
                "Reconciliation transaction currency does not match bank account"
            )
        book = await self._book_cash_balance(
            session,
            company_id,
            account.ledger_account_id,
            request.period_end,
            account.currency,
        )
        outstanding = book - beginning - cleared
        difference = request.ending_balance - book
        blockers = _reconciliation_scope_blockers(
            selected,
            request.cleared_transaction_ids,
            account_currency=account.currency,
            statement_identity=request.statement_identity,
            period_start=request.period_start,
            period_end=request.period_end,
            beginning_balance=beginning,
            ending_balance=request.ending_balance,
            outstanding_total=outstanding,
        )
        if {row.id for row in selected} != {row.id for row in governed}:
            blockers.append("STATEMENT_MEMBERSHIP_INCOMPLETE")
        if malformed:
            blockers.append("STATEMENT_BINDING_INVALID")
        unresolved = sum(
            1
            for row in await self.review_queue(
                session, company_id=company_id, account_id=account_id
            )
            if row.match_state in {"ambiguous", "review_required"}
        )
        if unresolved:
            blockers.append("UNRESOLVED_MATCH_REVIEW")
        if difference != 0:
            blockers.append("NON_ZERO_DIFFERENCE")
        return BankReconciliationPreviewResponse(
            bank_account_id=account_id,
            statement_identity=request.statement_identity,
            period_start=request.period_start,
            period_end=request.period_end,
            beginning_balance=beginning,
            ending_balance=request.ending_balance,
            book_balance=book,
            cleared_total=cleared,
            outstanding_total=outstanding,
            difference=difference,
            unresolved_exceptions=unresolved,
            can_close=not blockers,
            blocker_reasons=tuple(blockers),
        )

    async def _book_cash_balance(
        self,
        session: AsyncSession,
        company_id: UUID,
        ledger_account_id: UUID,
        cutoff: date,
        currency: str,
    ) -> Decimal:
        rows = tuple(
            (
                await session.execute(
                    select(Journal, JournalLine)
                    .join(Journal, Journal.id == JournalLine.journal_id)
                    .where(
                        Journal.company_id == company_id,
                        Journal.status == "posted",
                        Journal.effective_date <= cutoff,
                        JournalLine.company_id == company_id,
                        JournalLine.account_id == ledger_account_id,
                    )
                )
            ).all()
        )
        _require_cash_journal_currency(rows, currency)
        return sum((line.debit - line.credit for _, line in rows), Decimal(0))

    async def history(
        self, session: AsyncSession, *, company_id: UUID, account_id: UUID
    ) -> tuple[BankReconciliationResponse, ...]:
        await self._account(session, company_id, account_id)
        rows = await session.scalars(
            select(BankReconciliation)
            .where(
                BankReconciliation.company_id == company_id,
                BankReconciliation.bank_account_id == account_id,
                BankReconciliation.status == "closed",
            )
            .order_by(BankReconciliation.period_end.desc())
        )
        return tuple(
            [await self.reconciliation_response(session, row) for row in rows.all()]
        )

    async def reconciliations(
        self, session: AsyncSession, *, company_id: UUID, account_id: UUID
    ) -> tuple[BankReconciliationResponse, ...]:
        await self._account(session, company_id, account_id)
        rows = await session.scalars(
            select(BankReconciliation)
            .where(
                BankReconciliation.company_id == company_id,
                BankReconciliation.bank_account_id == account_id,
            )
            .order_by(BankReconciliation.prepared_at.desc())
        )
        return tuple(
            [await self.reconciliation_response(session, row) for row in rows.all()]
        )

    async def drilldown(
        self, session: AsyncSession, *, company_id: UUID, transaction_id: UUID
    ) -> BankDrilldownResponse:
        row = (
            await session.execute(
                select(BankTransaction, BankTransactionMatch, BankAccount)
                .join(BankAccount, BankAccount.id == BankTransaction.bank_account_id)
                .outerjoin(
                    BankTransactionMatch,
                    BankTransactionMatch.bank_transaction_id == BankTransaction.id,
                )
                .where(
                    BankTransaction.company_id == company_id,
                    BankAccount.company_id == company_id,
                    BankTransaction.id == transaction_id,
                )
            )
        ).one_or_none()
        if row is None:
            raise AccountingNotFound("Bank transaction was not found")
        transaction, match, account = row
        review = await self.review_queue(
            session, company_id=company_id, account_id=account.id
        )
        item = next(value for value in review if value.transaction.id == transaction.id)
        return BankDrilldownResponse(
            transaction=BankTransactionResponse.model_validate(transaction),
            match=item,
            bank_account_id=account.id,
            ledger_account_id=account.ledger_account_id,
            target_reference=match.target_identity if match else None,
            source_system=transaction.source_system,
            source_digest=transaction.source_digest,
        )

    async def cash_flow(
        self,
        session: AsyncSession,
        *,
        company_id: UUID,
        period_start: date,
        period_end: date,
        basis: str,
    ) -> CashFlowResponse:
        if period_start > period_end:
            raise AccountingValidation("Cash Flow period is reversed")
        if basis != "posted_cash_movement":
            raise AccountingConflict(
                "Cash Flow supports only canonical posted cash-movement evidence"
            )
        accounts = tuple(
            (
                await session.scalars(
                    select(BankAccount).where(
                        BankAccount.company_id == company_id,
                        BankAccount.status == "active",
                    )
                )
            ).all()
        )
        currency = _cash_currency(accounts)
        ledger_ids = tuple(row.ledger_account_id for row in accounts)
        rows = (
            tuple(
                (
                    await session.execute(
                        select(Journal, JournalLine)
                        .join(JournalLine, JournalLine.journal_id == Journal.id)
                        .where(
                            Journal.company_id == company_id,
                            Journal.status == "posted",
                            Journal.effective_date.between(period_start, period_end),
                            JournalLine.company_id == company_id,
                            JournalLine.account_id.in_(ledger_ids),
                        )
                    )
                ).all()
            )
            if ledger_ids
            else ()
        )
        _require_cash_journal_currency(rows, currency)
        sections: dict[str, list[tuple[UUID, Decimal]]] = {
            "operating": [],
            "investing": [],
            "financing": [],
            "unclassified": [],
        }
        operating = {
            "customer_payment",
            "payment_deposit",
            "merchant_settlement",
            "merchant_fee",
            "vendor_payment",
            "payroll_payment",
            "payroll_liability_payment",
            "payroll_tax_payment",
        }
        investing = {"asset_purchase", "capital_expenditure", "asset_sale"}
        financing = {
            "owner_contribution",
            "owner_distribution",
            "loan_proceeds",
            "loan_payment",
        }
        controlled_transfers = _controlled_cash_transfer_journals(rows, set(ledger_ids))
        for journal, line in rows:
            amount = line.debit - line.credit
            if journal.id in controlled_transfers:
                continue
            section_name = (
                "operating"
                if journal.source_type in operating
                else "investing"
                if journal.source_type in investing
                else "financing"
                if journal.source_type in financing
                else "unclassified"
            )
            sections[section_name].append((journal.id, amount))
        beginning = Decimal(0)
        ending_by_account: dict[UUID, Decimal] = {}
        for account in accounts:
            beginning += await self._book_cash_balance(
                session,
                company_id,
                account.ledger_account_id,
                date.fromordinal(period_start.toordinal() - 1),
                account.currency,
            )
            ending_by_account[account.id] = await self._book_cash_balance(
                session,
                company_id,
                account.ledger_account_id,
                period_end,
                account.currency,
            )

        def build_section(name: str) -> CashFlowSection:
            return CashFlowSection(
                amount=sum((value for _, value in sections[name]), Decimal(0)),
                journal_ids=tuple(identity for identity, _ in sections[name]),
            )

        op = build_section("operating")
        inv = build_section("investing")
        fin = build_section("financing")
        unclassified = sum((value for _, value in sections["unclassified"]), Decimal(0))
        net = op.amount + inv.amount + fin.amount + unclassified
        ending = beginning + net
        reconciliations = (
            tuple(
                (
                    await session.scalars(
                        select(BankReconciliation).where(
                            BankReconciliation.company_id == company_id,
                            BankReconciliation.bank_account_id.in_(
                                tuple(a.id for a in accounts)
                            ),
                            BankReconciliation.period_end == period_end,
                            BankReconciliation.period_start == period_start,
                            BankReconciliation.status == "closed",
                        )
                    )
                ).all()
            )
            if accounts
            else ()
        )
        canonical = _covered_reconciled_cash(
            accounts,
            reconciliations,
            period_start=period_start,
            period_end=period_end,
            book_cash_by_account=ending_by_account,
        )
        difference = ending - canonical if canonical is not None else None
        completeness = (
            "UNAVAILABLE"
            if not accounts
            else "COMPLETE"
            if (
                not sections["unclassified"]
                and canonical is not None
                and difference == 0
            )
            else "PARTIAL"
        )
        return CashFlowResponse(
            period_start=period_start,
            period_end=period_end,
            basis=basis,
            cutoff=period_end,
            completeness=completeness,
            currency=currency,
            beginning_cash=beginning,
            operating_activities=op,
            investing_activities=inv,
            financing_activities=fin,
            unclassified_amount=unclassified,
            unclassified_journal_ids=tuple(i for i, _ in sections["unclassified"]),
            net_change=net,
            ending_cash=ending,
            canonical_bank_cash=canonical,
            difference=difference,
            tie_status=(
                "TIED"
                if difference == 0
                else "REVIEW_REQUIRED"
                if difference is not None
                else "UNAVAILABLE"
            ),
        )


def _covered_reconciled_cash(
    accounts: tuple[BankAccount, ...],
    reconciliations: tuple[BankReconciliation, ...],
    *,
    period_start: date,
    period_end: date,
    book_cash_by_account: dict[UUID, Decimal],
) -> Decimal | None:
    """Return cash only for exact one-to-one account and statement-period coverage."""

    if not accounts:
        return None
    account_ids = Counter(account.id for account in accounts)
    reconciliation_ids = Counter(row.bank_account_id for row in reconciliations)
    if account_ids != reconciliation_ids or any(
        count != 1 for count in account_ids.values()
    ):
        return None
    if any(
        row.period_start != period_start or row.period_end != period_end
        for row in reconciliations
    ):
        return None
    if any(
        book_cash_by_account.get(row.bank_account_id) != row.ending_balance
        for row in reconciliations
    ):
        return None
    return sum((row.ending_balance for row in reconciliations), Decimal(0))


def _controlled_cash_transfer_journals(
    rows: tuple[tuple[Journal, JournalLine], ...], ledger_ids: set[UUID]
) -> set[UUID]:
    grouped: dict[UUID, list[JournalLine]] = {}
    for journal, line in rows:
        if journal.source_type == "bank_transfer":
            grouped.setdefault(journal.id, []).append(line)
    controlled: set[UUID] = set()
    for journal_id, lines in grouped.items():
        amounts = [line.debit - line.credit for line in lines]
        if (
            len(lines) == 2
            and len({line.account_id for line in lines}) == 2
            and all(line.account_id in ledger_ids for line in lines)
            and amounts[0] == -amounts[1]
            and amounts[0] != 0
        ):
            controlled.add(journal_id)
    return controlled


def _cash_currency(accounts: tuple[BankAccount, ...]) -> str | None:
    currencies = {account.currency for account in accounts}
    if len(currencies) > 1:
        raise AccountingConflict(
            "Cash Flow cannot aggregate currencies without governed FX evidence"
        )
    return next(iter(currencies), None)


def _require_cash_journal_currency(
    rows: tuple[tuple[Journal, JournalLine], ...], currency: str | None
) -> None:
    if any(journal.currency != currency for journal, _ in rows):
        raise AccountingConflict(
            "Cash Flow cannot aggregate journal currency without governed FX evidence"
        )


banking_operator_service = BankingOperatorService()
