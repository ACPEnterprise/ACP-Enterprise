"""Provider-neutral bank evidence, matching, and reconciliation authority.

The module never posts journals or moves money. It validates sanitized source
evidence and persists only immutable/replay-safe bank-control facts.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.errors import (
    AccountingConflict,
    AccountingNotFound,
    AccountingValidation,
)
from app.accounting.models import (
    Account,
    BankAccount,
    BankReconciliation,
    BankTransaction,
    BankTransactionMatch,
    ControlAccountAssignment,
    Journal,
    JournalLine,
)
from app.platform.audit.service import AuditEntry, AuditService
from app.platform.permissions.authorization import AuthorizationContext


class MatchState(StrEnum):
    MATCHED = "matched"
    UNMATCHED = "unmatched"
    AMBIGUOUS = "ambiguous"
    REVIEW_REQUIRED = "review_required"
    IGNORED = "ignored"
    TRANSFER_CANDIDATE = "transfer_candidate"
    RECONCILIATION_ONLY = "reconciliation_only"


@dataclass(frozen=True)
class NormalizedBankEvidence:
    external_transaction_id: str
    source_version: str
    source_digest: str
    acquired_at: datetime
    source_as_of: datetime
    posted_date: date
    effective_date: date | None
    amount: Decimal
    currency: str
    direction: str
    kind: str
    description: str
    memo: str | None = None
    state: str = "posted"
    related_identity: str | None = None
    group_key: str | None = None


@dataclass(frozen=True)
class CanonicalMatchCandidate:
    target_type: str
    target_identity: str
    amount: Decimal
    currency: str
    effective_date: date
    explicit_bank_source_identity: str | None
    component_identities: tuple[str, ...] = ()
    source_system: str | None = None
    source_digest: str | None = None
    evidence_strength: str = "structured_review"
    expected_direction: str | None = None


@dataclass(frozen=True)
class MatchDecision:
    state: MatchState
    target_type: str | None
    target_identity: str | None
    deterministic: bool
    reason_code: str
    candidates: tuple[CanonicalMatchCandidate, ...]


@dataclass(frozen=True)
class ReconciliationPreview:
    book_balance: Decimal
    cleared_total: Decimal
    outstanding_total: Decimal
    difference: Decimal
    status: str


def source_transition(
    *,
    existing_state: str,
    existing_digest: str,
    incoming_state: str,
    incoming_digest: str,
) -> str:
    if existing_digest == incoming_digest:
        return "idempotent_replay"
    if existing_state == "pending" and incoming_state == "posted":
        return "promote_to_posted"
    raise AccountingConflict("Posted bank transaction source identity replay drifted")


def _digest(value: object) -> str:
    def canonical_json_value(item: object) -> str:
        if isinstance(item, Decimal):
            return format(item.normalize(), "f")
        return str(item)

    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            default=canonical_json_value,
        ).encode()
    ).hexdigest()


def _money_digest_value(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def statement_binding_prefix(statement_identity: str) -> str:
    identity_digest = hashlib.sha256(statement_identity.encode()).hexdigest()
    return f"statement:{identity_digest}:"


@dataclass(frozen=True, slots=True)
class StatementEvidenceBinding:
    preview_digest: str
    period_start: date | None
    period_end: date | None
    opening_balance: Decimal | None
    ending_balance: Decimal | None
    ledger_balance_as_of: date | None

    @property
    def has_original_scope(self) -> bool:
        return self.period_start is not None and self.period_end is not None


def _binding_money(value: Decimal | None) -> str:
    if value is None:
        return "none"
    if not value.is_finite():
        raise AccountingValidation("Statement binding balance must be exact cents")
    quantized = value.quantize(Decimal("0.01"))
    if quantized != value:
        raise AccountingValidation("Statement binding balance must be exact cents")
    return str(int(quantized * 100))


def statement_binding_key(
    *,
    statement_identity: str,
    preview_digest: str,
    period_start: date,
    period_end: date,
    opening_balance: Decimal | None,
    ending_balance: Decimal | None,
    ledger_balance_as_of: date | None,
) -> str:
    if re.fullmatch(r"[0-9a-f]{64}", preview_digest) is None:
        raise AccountingValidation("Statement preview digest must be SHA-256")
    if period_start > period_end:
        raise AccountingValidation("Statement period is reversed")
    key = ":".join(
        (
            f"{statement_binding_prefix(statement_identity)}v2",
            preview_digest,
            period_start.strftime("%Y%m%d"),
            period_end.strftime("%Y%m%d"),
            _binding_money(opening_balance),
            _binding_money(ending_balance),
            ledger_balance_as_of.strftime("%Y%m%d")
            if ledger_balance_as_of is not None
            else "none",
        )
    )
    if len(key) > 240:
        raise AccountingValidation("Statement binding exceeds persisted capacity")
    return key


def statement_evidence_binding(
    group_key: object, statement_identity: str
) -> StatementEvidenceBinding | None:
    if not isinstance(group_key, str):
        return None
    prefix = statement_binding_prefix(statement_identity)
    legacy = re.fullmatch(rf"{re.escape(prefix)}([0-9a-f]{{64}})", group_key)
    if legacy:
        return StatementEvidenceBinding(
            preview_digest=legacy.group(1),
            period_start=None,
            period_end=None,
            opening_balance=None,
            ending_balance=None,
            ledger_balance_as_of=None,
        )
    current = re.fullmatch(
        rf"{re.escape(prefix)}v2:([0-9a-f]{{64}}):(\d{{8}}):(\d{{8}}):"
        r"(-?\d+|none):(-?\d+|none):(\d{8}|none)",
        group_key,
    )
    if current is None:
        return None

    def compact_date(value: str) -> date:
        return date.fromisoformat(f"{value[:4]}-{value[4:6]}-{value[6:8]}")

    try:
        period_start = compact_date(current.group(2))
        period_end = compact_date(current.group(3))
        ledger_date = (
            compact_date(current.group(6)) if current.group(6) != "none" else None
        )
    except ValueError:
        return None
    if period_start > period_end:
        return None

    def amount(token: str) -> Decimal | None:
        return Decimal(token) / 100 if token != "none" else None

    return StatementEvidenceBinding(
        preview_digest=current.group(1),
        period_start=period_start,
        period_end=period_end,
        opening_balance=amount(current.group(4)),
        ending_balance=amount(current.group(5)),
        ledger_balance_as_of=ledger_date,
    )


def governed_statement_transactions(
    transactions: tuple[BankTransaction, ...], statement_identity: str
) -> tuple[BankTransaction, ...]:
    """Return every transaction carrying this statement's exact evidence binding."""

    prefix = statement_binding_prefix(statement_identity)
    return tuple(
        row
        for row in transactions
        if isinstance(getattr(row, "group_key", None), str)
        and row.group_key.startswith(prefix)
        and statement_evidence_binding(row.group_key, statement_identity) is not None
    )


def malformed_statement_transactions(
    transactions: tuple[BankTransaction, ...], statement_identity: str
) -> tuple[BankTransaction, ...]:
    prefix = statement_binding_prefix(statement_identity)
    return tuple(
        row
        for row in transactions
        if isinstance(getattr(row, "group_key", None), str)
        and row.group_key.startswith(prefix)
        and statement_evidence_binding(row.group_key, statement_identity) is None
    )


def _canonical_outstanding_items(
    outstanding_total: Decimal, items: list[dict[str, object]]
) -> list[dict[str, object]]:
    if outstanding_total != 0 or items:
        raise AccountingValidation(
            "Outstanding reconciliation items require persisted authoritative coverage"
        )
    return []


def normalize_evidence(evidence: NormalizedBankEvidence) -> NormalizedBankEvidence:
    if not evidence.external_transaction_id.strip():
        raise AccountingValidation("Bank source identity is required")
    if len(evidence.source_digest) != 64:
        raise AccountingValidation("Bank source digest must be SHA-256")
    if evidence.amount <= 0 or not evidence.amount.is_finite():
        raise AccountingValidation(
            "Bank transaction amount must be positive and finite"
        )
    if evidence.currency != evidence.currency.upper() or len(evidence.currency) != 3:
        raise AccountingValidation("Bank transaction currency must be ISO uppercase")
    if evidence.direction not in {"inflow", "outflow"}:
        raise AccountingValidation("Bank transaction direction is invalid")
    if evidence.kind not in {
        "deposit",
        "withdrawal",
        "check",
        "ach",
        "merchant_settlement",
        "fee",
        "interest",
        "refund",
        "reversal",
        "transfer",
        "payroll",
        "vendor_payment",
        "owner_movement",
        "other",
    }:
        raise AccountingValidation("Bank transaction kind is invalid")
    if evidence.state not in {"pending", "posted"}:
        raise AccountingValidation("Bank transaction state is invalid")
    return evidence


def deterministic_match(
    transaction: NormalizedBankEvidence,
    candidates: tuple[CanonicalMatchCandidate, ...],
) -> MatchDecision:
    """Auto-match only a unique exact candidate with explicit source linkage."""
    exact = tuple(
        candidate
        for candidate in candidates
        if candidate.amount == transaction.amount
        and candidate.currency == transaction.currency
        and candidate.effective_date
        == (transaction.effective_date or transaction.posted_date)
        and candidate.expected_direction in (None, transaction.direction)
        and (
            transaction.related_identity == candidate.target_identity
            or (
                transaction.group_key is not None
                and transaction.group_key == candidate.explicit_bank_source_identity
            )
        )
    )
    if len(exact) == 1:
        candidate = exact[0]
        return MatchDecision(
            MatchState.MATCHED,
            candidate.target_type,
            candidate.target_identity,
            True,
            "EXACT_EXPLICIT_SOURCE_LINK",
            exact,
        )
    if len(exact) > 1:
        return MatchDecision(
            MatchState.AMBIGUOUS,
            None,
            None,
            False,
            "MULTIPLE_EXACT_SOURCE_LINKS",
            exact,
        )
    similar = tuple(
        candidate
        for candidate in candidates
        if candidate.amount == transaction.amount
        and candidate.currency == transaction.currency
        and candidate.expected_direction in (None, transaction.direction)
    )
    if similar:
        return MatchDecision(
            MatchState.REVIEW_REQUIRED,
            None,
            None,
            False,
            "VALUE_MATCH_WITHOUT_EXPLICIT_LINEAGE",
            similar,
        )
    return MatchDecision(MatchState.UNMATCHED, None, None, False, "NO_CANDIDATE", ())


def grouped_deposit_candidate(
    *,
    target_identity: str,
    external_transaction_id: str,
    currency: str,
    effective_date: date,
    components: tuple[tuple[str, Decimal], ...],
) -> CanonicalMatchCandidate:
    if len({identity for identity, _ in components}) != len(components):
        raise AccountingValidation("Grouped-deposit components must be unique")
    return CanonicalMatchCandidate(
        "grouped_deposit",
        target_identity,
        sum((amount for _, amount in components), Decimal(0)),
        currency,
        effective_date,
        external_transaction_id,
        tuple(identity for identity, _ in components),
    )


def transfer_control(
    *,
    source_account_id: UUID,
    destination_account_id: UUID,
    source_amount: Decimal,
    destination_amount: Decimal,
) -> dict[str, object]:
    if source_account_id == destination_account_id:
        raise AccountingValidation("A bank transfer requires two distinct accounts")
    if (
        source_amount <= 0
        or destination_amount <= 0
        or source_amount != destination_amount
    ):
        return {
            "state": "review_required",
            "income_expense_effect": None,
            "reason": "Transfer legs must be equal and opposite.",
        }
    return {
        "state": "matched",
        "income_expense_effect": Decimal(0),
        "reason": "Inter-account transfer is balance-sheet neutral.",
    }


def control_integrity(
    *,
    bank_delta: Decimal,
    cash_gl_delta: Decimal,
    undeposited_clearing: Decimal = Decimal(0),
    merchant_clearing: Decimal = Decimal(0),
) -> dict[str, object]:
    explained = cash_gl_delta + undeposited_clearing + merchant_clearing
    difference = bank_delta - explained
    return {
        "state": "matched" if difference == 0 else "review_required",
        "difference": difference,
        "double_recognition_guard": (
            "Grouped deposits clear control accounts and never create revenue."
        ),
    }


def reconciliation_preview(
    *,
    ending_balance: Decimal,
    book_balance: Decimal,
    cleared_total: Decimal,
    outstanding_total: Decimal,
    unresolved_count: int,
) -> ReconciliationPreview:
    # book_balance is the canonical posted balance at the statement cutoff.
    # Cleared and outstanding totals explain its composition; applying them a
    # second time would double-count the selected transactions.
    difference = ending_balance - book_balance
    status = (
        "ready_to_close"
        if difference == 0 and unresolved_count == 0
        else "review_required"
    )
    return ReconciliationPreview(
        book_balance, cleared_total, outstanding_total, difference, status
    )


def _reconciliation_source_evidence(
    *,
    company_id: UUID,
    bank_account_id: UUID,
    statement_identity: str,
    period_start: date,
    period_end: date,
    beginning_balance: Decimal,
    ending_balance: Decimal,
    book_balance: Decimal,
    cleared_total: Decimal,
    outstanding_total: Decimal,
    difference: Decimal,
    currency: str,
    transaction_sources: list[tuple[str, str, str, str]],
) -> dict[str, object]:
    sources = sorted(transaction_sources)
    return {
        "source_digest": _digest(
            {
                "company_id": str(company_id),
                "bank_account_id": str(bank_account_id),
                "statement_identity": statement_identity,
                "period_start": period_start.isoformat(),
                "period_end": period_end.isoformat(),
                "beginning_balance": _money_digest_value(beginning_balance),
                "ending_balance": _money_digest_value(ending_balance),
                "book_balance": _money_digest_value(book_balance),
                "cleared_total": _money_digest_value(cleared_total),
                "outstanding_total": _money_digest_value(outstanding_total),
                "difference": _money_digest_value(difference),
                "currency": currency,
                "transactions": sources,
            }
        ),
        "currency": currency,
        "persisted_transaction_sources": sources,
    }


class BankAuthorityService:
    async def match_transaction(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        bank_account_id: UUID,
        bank_transaction_id: UUID,
    ) -> BankTransactionMatch:
        """Project canonical evidence and persist the deterministic decision."""
        transaction = await session.scalar(
            select(BankTransaction).where(
                BankTransaction.company_id == context.company.id,
                BankTransaction.bank_account_id == bank_account_id,
                BankTransaction.id == bank_transaction_id,
            )
        )
        if transaction is None:
            raise AccountingNotFound("Bank transaction was not found")
        account = await session.scalar(
            select(BankAccount).where(
                BankAccount.company_id == context.company.id,
                BankAccount.id == bank_account_id,
            )
        )
        if account is None:
            raise AccountingNotFound("Bank account was not found")
        target_date = transaction.effective_date or transaction.posted_date
        from app.accounting.banking_candidates import bank_match_candidate_adapters

        candidates = await bank_match_candidate_adapters.all_candidates(
            session,
            bank_account=account,
            period_start=target_date - timedelta(days=7),
            period_end=target_date,
        )
        evidence = NormalizedBankEvidence(
            external_transaction_id=transaction.external_transaction_id,
            source_version=transaction.source_version,
            source_digest=transaction.source_digest,
            acquired_at=transaction.acquired_at,
            source_as_of=transaction.source_as_of,
            posted_date=transaction.posted_date,
            effective_date=transaction.effective_date,
            amount=transaction.amount,
            currency=transaction.currency,
            direction=transaction.direction,
            kind=transaction.kind,
            description=transaction.description,
            memo=transaction.memo,
            state=transaction.state,
            related_identity=transaction.related_identity,
            group_key=transaction.group_key,
        )
        return await self.record_match(
            session,
            context=context,
            bank_transaction_id=transaction.id,
            decision=deterministic_match(evidence, candidates),
        )

    async def create_account(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        ledger_account_id: UUID,
        institution_name: str,
        account_name: str,
        account_type: str,
        masked_identity: str,
        currency: str,
        source_system: str,
        source_account_id: str,
        source_version: str,
        source_digest: str,
        source_as_of: datetime,
        opening_balance: Decimal | None = None,
        opening_balance_date: date | None = None,
        opening_balance_provenance: dict[str, object] | None = None,
    ) -> BankAccount:
        ledger = await session.scalar(
            select(Account).where(
                Account.company_id == context.company.id,
                Account.id == ledger_account_id,
            )
        )
        if ledger is None:
            raise AccountingNotFound("Mapped bank/cash account was not found")
        if source_as_of.tzinfo is None:
            raise AccountingValidation("Bank source cutoff requires a timezone")
        source_date = source_as_of.astimezone(ZoneInfo(context.company.timezone)).date()
        control = await session.scalar(
            select(ControlAccountAssignment.id).where(
                ControlAccountAssignment.company_id == context.company.id,
                ControlAccountAssignment.account_id == ledger_account_id,
                ControlAccountAssignment.control_role == "bank_cash",
                ControlAccountAssignment.effective_from <= source_date,
                (
                    ControlAccountAssignment.effective_to.is_(None)
                    | (ControlAccountAssignment.effective_to >= source_date)
                ),
            )
        )
        if control is None:
            raise AccountingValidation(
                "Bank authority requires a mapped bank/cash control account"
            )
        if opening_balance is not None and (
            opening_balance_date is None or not opening_balance_provenance
        ):
            raise AccountingValidation("Opening balance requires dated provenance")
        if (
            opening_balance is not None
            and opening_balance_provenance.get("currency") != currency
        ):
            raise AccountingValidation(
                "Opening balance currency must match the bank account currency"
            )
        existing = await session.scalar(
            select(BankAccount).where(
                BankAccount.company_id == context.company.id,
                BankAccount.source_system == source_system,
                BankAccount.source_account_id == source_account_id,
            )
        )
        if existing is not None:
            if existing.source_digest != source_digest:
                raise AccountingConflict("Bank account source identity replay drifted")
            return existing
        record = BankAccount(
            company_id=context.company.id,
            ledger_account_id=ledger_account_id,
            institution_name=institution_name.strip(),
            account_name=account_name.strip(),
            account_type=account_type,
            masked_identity=masked_identity.strip(),
            currency=currency,
            source_system=source_system,
            source_account_id=source_account_id,
            source_version=source_version,
            source_digest=source_digest,
            source_as_of=source_as_of,
            opening_balance=opening_balance,
            opening_balance_date=opening_balance_date,
            opening_balance_provenance=opening_balance_provenance or {},
            created_by_user_id=context.user.id,
        )
        session.add(record)
        await session.flush()
        self._audit(
            session,
            context,
            "accounting.bank_account.created",
            "bank_account",
            record.id,
        )
        return record

    async def _validate_current_reconciliation_scope(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        record: BankReconciliation,
    ) -> None:
        """Re-derive the immutable reconciliation evidence before transitions."""
        account = await session.scalar(
            select(BankAccount).where(
                BankAccount.company_id == context.company.id,
                BankAccount.id == record.bank_account_id,
            )
        )
        if account is None:
            raise AccountingNotFound("Bank account was not found")
        transactions = tuple(
            (
                await session.scalars(
                    select(BankTransaction).where(
                        BankTransaction.company_id == context.company.id,
                        BankTransaction.bank_account_id == record.bank_account_id,
                        BankTransaction.state == "posted",
                    )
                )
            ).all()
        )
        governed = governed_statement_transactions(
            transactions, record.statement_identity
        )
        malformed = malformed_statement_transactions(
            transactions, record.statement_identity
        )
        if malformed:
            raise AccountingConflict(
                "Reconciliation statement membership contains malformed evidence"
            )
        try:
            cleared_ids = tuple(UUID(value) for value in record.cleared_transaction_ids)
        except (TypeError, ValueError, AttributeError) as error:
            raise AccountingConflict(
                "Reconciliation cleared identities are invalid"
            ) from error
        if len(cleared_ids) != len(set(cleared_ids)):
            raise AccountingConflict("Reconciliation cleared identities are invalid")
        selected_ids = set(cleared_ids)
        selected = tuple(row for row in transactions if row.id in selected_ids)
        if (
            not selected
            or len(selected) != len(cleared_ids)
            or {row.id for row in selected} != {row.id for row in governed}
        ):
            raise AccountingConflict(
                "Reconciliation statement membership changed after preparation"
            )
        if any(row.currency != account.currency for row in selected):
            raise AccountingConflict(
                "Reconciliation transaction currency changed after preparation"
            )
        if any(
            re.fullmatch(r"[0-9a-f]{64}", row.source_digest) is None for row in selected
        ):
            raise AccountingConflict(
                "Reconciliation transaction evidence changed after preparation"
            )
        bindings = {getattr(row, "group_key", None) for row in selected}
        statement_binding = next(iter(bindings), None)
        persisted_statement = statement_evidence_binding(
            statement_binding, record.statement_identity
        )
        if (
            len(bindings) != 1
            or not isinstance(statement_binding, str)
            or persisted_statement is None
            or not persisted_statement.has_original_scope
        ):
            raise AccountingConflict(
                "Reconciliation statement evidence changed after preparation"
            )
        if (
            persisted_statement.period_start,
            persisted_statement.period_end,
            persisted_statement.ending_balance,
        ) != (record.period_start, record.period_end, record.ending_balance):
            raise AccountingConflict(
                "Reconciliation statement scope changed after preparation"
            )
        journal_rows = tuple(
            (
                await session.execute(
                    select(Journal, JournalLine)
                    .join(JournalLine, JournalLine.journal_id == Journal.id)
                    .where(
                        Journal.company_id == context.company.id,
                        Journal.status == "posted",
                        Journal.effective_date <= record.period_end,
                        JournalLine.company_id == context.company.id,
                        JournalLine.account_id == account.ledger_account_id,
                    )
                )
            ).all()
        )
        if any(journal.currency != account.currency for journal, _ in journal_rows):
            raise AccountingConflict(
                "Reconciliation cash journal currency changed after preparation"
            )
        book_balance = sum(
            (line.debit - line.credit for _, line in journal_rows), Decimal(0)
        )
        prior = await session.scalar(
            select(BankReconciliation)
            .where(
                BankReconciliation.company_id == context.company.id,
                BankReconciliation.bank_account_id == record.bank_account_id,
                BankReconciliation.status == "closed",
                BankReconciliation.period_end < record.period_start,
            )
            .order_by(BankReconciliation.period_end.desc())
            .limit(1)
        )
        beginning_balance = (
            prior.ending_balance
            if prior is not None
            else (account.opening_balance or Decimal(0))
        )
        if (
            persisted_statement.opening_balance is not None
            and persisted_statement.opening_balance != beginning_balance
        ):
            raise AccountingConflict(
                "Reconciliation opening balance changed after preparation"
            )
        cleared_total = sum(
            (
                row.amount if row.direction == "inflow" else -row.amount
                for row in selected
            ),
            Decimal(0),
        )
        outstanding_total = book_balance - beginning_balance - cleared_total
        outstanding_items = _canonical_outstanding_items(
            outstanding_total, record.outstanding_items
        )
        difference = record.ending_balance - book_balance
        authoritative_sources = sorted(
            (
                row.source_system,
                row.external_transaction_id,
                row.source_digest,
                row.currency,
            )
            for row in selected
        )
        source_evidence = _reconciliation_source_evidence(
            company_id=context.company.id,
            bank_account_id=record.bank_account_id,
            statement_identity=record.statement_identity,
            period_start=record.period_start,
            period_end=record.period_end,
            beginning_balance=beginning_balance,
            ending_balance=record.ending_balance,
            book_balance=book_balance,
            cleared_total=cleared_total,
            outstanding_total=outstanding_total,
            difference=difference,
            currency=account.currency,
            transaction_sources=authoritative_sources,
        )
        source_evidence["statement_binding"] = statement_binding
        digest = _digest(
            {
                "account": str(record.bank_account_id),
                "statement": record.statement_identity,
                "period": [
                    record.period_start.isoformat(),
                    record.period_end.isoformat(),
                ],
                "ending_balance": _money_digest_value(record.ending_balance),
                "cleared": sorted(str(value) for value in cleared_ids),
                "outstanding": outstanding_items,
                "source": source_evidence,
            }
        )
        if (
            record.book_balance != book_balance
            or record.cleared_total != cleared_total
            or record.outstanding_total != outstanding_total
            or record.difference != difference
            or record.outstanding_items != outstanding_items
            or record.source_evidence != source_evidence
            or record.evidence_digest != digest
        ):
            raise AccountingConflict(
                "Reconciliation evidence changed after preparation"
            )

    async def ingest(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        bank_account_id: UUID,
        source_system: str,
        evidence: NormalizedBankEvidence,
    ) -> BankTransaction:
        evidence = normalize_evidence(evidence)
        account = await session.scalar(
            select(BankAccount).where(
                BankAccount.company_id == context.company.id,
                BankAccount.id == bank_account_id,
            )
        )
        if account is None:
            raise AccountingNotFound("Bank account was not found")
        if account.currency != evidence.currency:
            raise AccountingValidation("Transaction currency differs from bank account")
        existing = await session.scalar(
            select(BankTransaction)
            .where(
                BankTransaction.company_id == context.company.id,
                BankTransaction.bank_account_id == bank_account_id,
                BankTransaction.source_system == source_system,
                BankTransaction.external_transaction_id
                == evidence.external_transaction_id,
            )
            .with_for_update()
        )
        if existing is not None:
            transition = source_transition(
                existing_state=existing.state,
                existing_digest=existing.source_digest,
                incoming_state=evidence.state,
                incoming_digest=evidence.source_digest,
            )
            if transition == "idempotent_replay":
                return existing
            if (
                transition == "promote_to_posted"
                and evidence.source_as_of >= existing.source_as_of
            ):
                existing.prior_source_digest = existing.source_digest
                existing.source_digest = evidence.source_digest
                existing.source_version = evidence.source_version
                existing.source_as_of = evidence.source_as_of
                existing.acquired_at = evidence.acquired_at
                existing.posted_date = evidence.posted_date
                existing.effective_date = evidence.effective_date
                existing.amount = evidence.amount
                existing.direction = evidence.direction
                existing.kind = evidence.kind
                existing.description = evidence.description
                existing.memo = evidence.memo
                existing.related_identity = evidence.related_identity
                existing.group_key = evidence.group_key
                existing.state = "posted"
                existing.updated_at = datetime.now(timezone.utc)
                self._audit(
                    session,
                    context,
                    "accounting.bank_transaction.posted",
                    "bank_transaction",
                    existing.id,
                )
                return existing
            raise AccountingConflict(
                "Posted bank transaction source identity replay drifted"
            )
        transaction = BankTransaction(
            company_id=context.company.id,
            bank_account_id=bank_account_id,
            source_system=source_system,
            external_transaction_id=evidence.external_transaction_id,
            related_identity=evidence.related_identity,
            group_key=evidence.group_key,
            source_version=evidence.source_version,
            source_digest=evidence.source_digest,
            acquired_at=evidence.acquired_at,
            source_as_of=evidence.source_as_of,
            posted_date=evidence.posted_date,
            effective_date=evidence.effective_date,
            amount=evidence.amount,
            currency=evidence.currency,
            direction=evidence.direction,
            kind=evidence.kind,
            description=evidence.description,
            memo=evidence.memo,
            state=evidence.state,
        )
        session.add(transaction)
        await session.flush()
        self._audit(
            session,
            context,
            "accounting.bank_transaction.ingested",
            "bank_transaction",
            transaction.id,
        )
        return transaction

    async def record_match(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        bank_transaction_id: UUID,
        decision: MatchDecision,
    ) -> BankTransactionMatch:
        transaction = await session.scalar(
            select(BankTransaction).where(
                BankTransaction.company_id == context.company.id,
                BankTransaction.id == bank_transaction_id,
            )
        )
        if transaction is None:
            raise AccountingNotFound("Bank transaction was not found")
        payload = [asdict(candidate) for candidate in decision.candidates]
        decision_digest = _digest(
            {"transaction": transaction.source_digest, "decision": asdict(decision)}
        )
        existing = await session.scalar(
            select(BankTransactionMatch)
            .where(
                BankTransactionMatch.company_id == context.company.id,
                BankTransactionMatch.bank_transaction_id == transaction.id,
            )
            .with_for_update()
        )
        if existing is not None:
            if existing.evidence_digest == decision_digest:
                return existing
            raise AccountingConflict("Bank transaction match decision already exists")
        record = BankTransactionMatch(
            company_id=context.company.id,
            bank_transaction_id=transaction.id,
            state=decision.state.value,
            target_type=decision.target_type,
            target_identity=decision.target_identity,
            candidate_evidence=payload,
            deterministic=decision.deterministic,
            reason_code=decision.reason_code,
            evidence_digest=decision_digest,
            decided_by_user_id=None if decision.deterministic else context.user.id,
        )
        session.add(record)
        await session.flush()
        self._audit(
            session,
            context,
            "accounting.bank_transaction.matched",
            "bank_transaction_match",
            record.id,
        )
        return record

    async def prepare_reconciliation(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        bank_account_id: UUID,
        statement_identity: str,
        period_start: date,
        period_end: date,
        ending_balance: Decimal,
        book_balance: Decimal,
        cleared_total: Decimal,
        outstanding_total: Decimal,
        cleared_transaction_ids: tuple[UUID, ...],
        outstanding_items: list[dict[str, object]],
        source_evidence: dict[str, object],
    ) -> BankReconciliation:
        request_amounts = (
            ending_balance,
            book_balance,
            cleared_total,
            outstanding_total,
        )
        if any(
            not value.is_finite()
            or value.as_tuple().exponent < -2
            or abs(value) >= Decimal(10000000000000000)
            for value in request_amounts
        ):
            raise AccountingValidation(
                "Reconciliation amounts require exact cents within Numeric(18,2)"
            )
        supplied_digest = source_evidence.get("source_digest")
        if supplied_digest is not None and (
            not isinstance(supplied_digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", supplied_digest) is None
        ):
            raise AccountingValidation(
                "Statement source evidence requires a lowercase SHA-256 digest"
            )
        account = await session.scalar(
            select(BankAccount).where(
                BankAccount.company_id == context.company.id,
                BankAccount.id == bank_account_id,
            )
        )
        if account is None:
            raise AccountingNotFound("Bank account was not found")
        if (
            account.opening_balance is not None
            and account.opening_balance_provenance.get("currency") != account.currency
        ):
            raise AccountingValidation(
                "Opening balance currency must match the bank account currency"
            )
        scoped_transactions = tuple(
            (
                await session.scalars(
                    select(BankTransaction).where(
                        BankTransaction.company_id == context.company.id,
                        BankTransaction.bank_account_id == bank_account_id,
                        BankTransaction.state == "posted",
                    )
                )
            ).all()
        )
        selected_ids = set(cleared_transaction_ids)
        selected = tuple(row for row in scoped_transactions if row.id in selected_ids)
        governed = governed_statement_transactions(
            scoped_transactions, statement_identity
        )
        malformed = malformed_statement_transactions(
            scoped_transactions, statement_identity
        )
        if len(cleared_transaction_ids) != len(set(cleared_transaction_ids)):
            raise AccountingValidation(
                "Cleared transaction identities must not be repeated"
            )
        if len(selected) != len(cleared_transaction_ids):
            raise AccountingConflict(
                "Cleared transaction is not posted in the reconciliation scope"
            )
        if not selected:
            raise AccountingValidation(
                "Reconciliation requires persisted statement transaction evidence"
            )
        if any(row.currency != account.currency for row in selected):
            raise AccountingConflict(
                "Cleared transaction currency differs from the bank account"
            )
        if any(
            re.fullmatch(r"[0-9a-f]{64}", row.source_digest) is None for row in selected
        ):
            raise AccountingValidation(
                "Persisted transaction evidence requires a lowercase SHA-256 digest"
            )
        statement_prefix = statement_binding_prefix(statement_identity)
        statement_bindings = {getattr(row, "group_key", None) for row in selected}
        statement_binding = next(iter(statement_bindings), None)
        persisted_statement = statement_evidence_binding(
            statement_binding, statement_identity
        )
        if (
            len(statement_bindings) != 1
            or not isinstance(statement_binding, str)
            or not statement_binding.startswith(statement_prefix)
            or persisted_statement is None
        ):
            raise AccountingValidation(
                "Reconciliation transactions are not bound to authoritative statement evidence"
            )
        if malformed:
            raise AccountingValidation(
                "Statement evidence contains a malformed persisted binding"
            )
        if {row.id for row in selected} != {row.id for row in governed}:
            raise AccountingConflict(
                "Cleared transactions must include the complete governed statement membership"
            )
        if not persisted_statement.has_original_scope:
            raise AccountingConflict(
                "Persisted statement evidence does not retain original period provenance"
            )
        if (persisted_statement.period_start, persisted_statement.period_end) != (
            period_start,
            period_end,
        ):
            raise AccountingConflict(
                "Requested period must equal the persisted governed statement period"
            )
        if persisted_statement.ending_balance != ending_balance:
            raise AccountingConflict(
                "Ending balance must equal persisted statement evidence"
            )
        journal_rows = tuple(
            (
                await session.execute(
                    select(Journal, JournalLine)
                    .join(JournalLine, JournalLine.journal_id == Journal.id)
                    .where(
                        Journal.company_id == context.company.id,
                        Journal.status == "posted",
                        Journal.effective_date <= period_end,
                        JournalLine.company_id == context.company.id,
                        JournalLine.account_id == account.ledger_account_id,
                    )
                )
            ).all()
        )
        if any(journal.currency != account.currency for journal, _ in journal_rows):
            raise AccountingValidation(
                "Cash journal currency differs from the bank account currency"
            )
        book_balance = sum(
            (line.debit - line.credit for _, line in journal_rows), Decimal(0)
        )
        prior = await session.scalar(
            select(BankReconciliation)
            .where(
                BankReconciliation.company_id == context.company.id,
                BankReconciliation.bank_account_id == bank_account_id,
                BankReconciliation.status == "closed",
                BankReconciliation.period_end < period_start,
            )
            .order_by(BankReconciliation.period_end.desc())
            .limit(1)
        )
        beginning_balance = (
            prior.ending_balance
            if prior is not None
            else (account.opening_balance or Decimal(0))
        )
        if (
            persisted_statement.opening_balance is not None
            and persisted_statement.opening_balance != beginning_balance
        ):
            raise AccountingConflict(
                "Opening balance must equal persisted statement evidence"
            )
        cleared_total = sum(
            (
                row.amount if row.direction == "inflow" else -row.amount
                for row in selected
            ),
            Decimal(0),
        )
        outstanding_total = book_balance - beginning_balance - cleared_total
        outstanding_items = _canonical_outstanding_items(
            outstanding_total, outstanding_items
        )
        difference = ending_balance - book_balance
        preview = ReconciliationPreview(
            book_balance=book_balance,
            cleared_total=cleared_total,
            outstanding_total=outstanding_total,
            difference=difference,
            status=(
                "ready_to_close"
                if difference == 0
                and not any(
                    item.get("state") != "explained" for item in outstanding_items
                )
                else "review_required"
            ),
        )
        authoritative_sources = sorted(
            (
                row.source_system,
                row.external_transaction_id,
                row.source_digest,
                row.currency,
            )
            for row in selected
        )
        source_evidence = _reconciliation_source_evidence(
            company_id=context.company.id,
            bank_account_id=bank_account_id,
            statement_identity=statement_identity,
            period_start=period_start,
            period_end=period_end,
            beginning_balance=beginning_balance,
            ending_balance=ending_balance,
            book_balance=book_balance,
            cleared_total=cleared_total,
            outstanding_total=outstanding_total,
            difference=difference,
            currency=account.currency,
            transaction_sources=authoritative_sources,
        )
        source_evidence["statement_binding"] = statement_binding
        digest_payload: dict[str, Any] = {
            "account": str(bank_account_id),
            "statement": statement_identity,
            "period": [period_start.isoformat(), period_end.isoformat()],
            "ending_balance": _money_digest_value(ending_balance),
            "cleared": sorted(str(value) for value in cleared_transaction_ids),
            "outstanding": outstanding_items,
            "source": source_evidence,
        }
        reconciliation_digest = _digest(digest_payload)
        existing = await session.scalar(
            select(BankReconciliation)
            .where(
                BankReconciliation.company_id == context.company.id,
                BankReconciliation.bank_account_id == bank_account_id,
                BankReconciliation.statement_identity == statement_identity,
            )
            .with_for_update()
        )
        if existing is not None:
            if existing.evidence_digest == reconciliation_digest:
                return existing
            if existing.status in {"submitted_for_review", "closed"}:
                raise AccountingConflict("Submitted bank reconciliation is immutable")
            if existing.preparer_user_id != context.user.id:
                raise AccountingConflict("Another preparer owns this reconciliation")
            raise AccountingConflict("Create a new preparation from current evidence")
        now = datetime.now(timezone.utc)
        record = BankReconciliation(
            company_id=context.company.id,
            bank_account_id=bank_account_id,
            statement_identity=statement_identity,
            period_start=period_start,
            period_end=period_end,
            ending_balance=ending_balance,
            book_balance=book_balance,
            cleared_total=cleared_total,
            outstanding_total=outstanding_total,
            difference=preview.difference,
            status=(
                "ready_to_submit" if preview.status == "ready_to_close" else "draft"
            ),
            cleared_transaction_ids=[str(value) for value in cleared_transaction_ids],
            outstanding_items=outstanding_items,
            source_evidence=source_evidence,
            evidence_digest=reconciliation_digest,
            preparer_user_id=context.user.id,
            preparer_membership_id=context.membership.id,
            prepared_at=now,
            version=1,
        )
        session.add(record)
        await session.flush()
        self._audit(
            session,
            context,
            "accounting.bank_reconciliation.prepared",
            "bank_reconciliation",
            record.id,
        )
        return record

    async def submit_reconciliation(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        bank_account_id: UUID,
        reconciliation_id: UUID,
        expected_version: int,
    ) -> BankReconciliation:
        record = await session.scalar(
            select(BankReconciliation)
            .where(
                BankReconciliation.company_id == context.company.id,
                BankReconciliation.bank_account_id == bank_account_id,
                BankReconciliation.id == reconciliation_id,
            )
            .with_for_update()
        )
        if record is None:
            raise AccountingNotFound("Bank reconciliation was not found")
        if record.preparer_user_id != context.user.id:
            raise AccountingConflict("Only the authenticated preparer may submit")
        await self._validate_current_reconciliation_scope(
            session, context=context, record=record
        )
        if record.status == "submitted_for_review":
            return record
        if record.status == "closed":
            raise AccountingConflict("Closed bank reconciliation is immutable")
        if record.version != expected_version:
            raise AccountingConflict("Bank reconciliation version is stale")
        unresolved = sum(
            1 for item in record.outstanding_items if item.get("state") != "explained"
        )
        if record.difference != 0 or unresolved:
            raise AccountingConflict(
                "Reconciliation requires zero difference and no blocking exceptions"
            )
        record.status = "submitted_for_review"
        record.submitted_at = datetime.now(timezone.utc)
        record.version += 1
        await session.flush()
        self._audit(
            session,
            context,
            "accounting.bank_reconciliation.submitted",
            "bank_reconciliation",
            record.id,
        )
        return record

    async def close_reconciliation(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        bank_account_id: UUID,
        reconciliation_id: UUID,
        expected_version: int,
    ) -> BankReconciliation:
        record = await session.scalar(
            select(BankReconciliation)
            .where(
                BankReconciliation.company_id == context.company.id,
                BankReconciliation.bank_account_id == bank_account_id,
                BankReconciliation.id == reconciliation_id,
            )
            .with_for_update()
        )
        if record is None:
            raise AccountingNotFound("Bank reconciliation was not found")
        await self._validate_current_reconciliation_scope(
            session, context=context, record=record
        )
        if record.status == "closed":
            return record
        if record.version != expected_version:
            raise AccountingConflict("Bank reconciliation version is stale")
        if record.status != "submitted_for_review":
            raise AccountingConflict("Reconciliation must be submitted for review")
        if record.preparer_user_id == context.user.id:
            raise AccountingConflict("Reconciliation preparer cannot self-close")
        if record.difference != 0:
            raise AccountingConflict("Bank reconciliation difference must be zero")
        record.status = "closed"
        record.reviewer_user_id = context.user.id
        record.closed_at = datetime.now(timezone.utc)
        record.version += 1
        await session.flush()
        self._audit(
            session,
            context,
            "accounting.bank_reconciliation.closed",
            "bank_reconciliation",
            record.id,
        )
        return record

    @staticmethod
    def _audit(
        session: AsyncSession,
        context: AuthorizationContext,
        action: str,
        resource_type: str,
        resource_id: UUID,
    ) -> None:
        AuditService.stage(
            session,
            AuditEntry(
                action=action,
                outcome="success",
                actor_user_id=context.user.id,
                company_id=context.company.id,
                branch_id=context.active_branch.id if context.active_branch else None,
                resource_type=resource_type,
                resource_id=resource_id,
            ),
        )


bank_authority_service = BankAuthorityService()
