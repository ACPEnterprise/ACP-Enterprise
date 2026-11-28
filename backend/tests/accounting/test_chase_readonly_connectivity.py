from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.accounting.bank_connectivity import (
    AccountKind,
    ExternalAccountingEvidence,
    BankingIntegrityError,
    ProviderAccount,
    ProviderTransaction,
    ReadOnlyConnection,
    SecretReference,
    SyncPage,
    acquire_read_only_batch,
    assess_historical_coverage,
    consolidate_cash,
    financial_intelligence_input,
    identify_internal_transfers,
    reconcile_accounting_evidence,
    recurring_debt_candidates,
    rolling_cash_forecasts,
)

NOW = datetime(2026, 11, 28, 15, tzinfo=timezone.utc)


def account(identity: str, current: str, available: str) -> ProviderAccount:
    return ProviderAccount(
        identity,
        f"Operating {identity}",
        identity[-4:],
        AccountKind.CHECKING,
        "USD",
        Decimal(current),
        Decimal(available),
        NOW,
    )


class SyntheticPlaid:
    def __init__(self) -> None:
        self.calls: list[str | None] = []

    def accounts(self, connection: ReadOnlyConnection):
        return (
            account("chase-1111", "10000", "9500"),
            account("chase-2222", "5000", "4800"),
        )

    def sync(self, connection: ReadOnlyConnection, cursor: str | None):
        self.calls.append(cursor)
        if cursor is None:
            return SyncPage(
                (
                    tx("out", "chase-1111", "500", "INTERNAL TRANSFER", False),
                    tx("deposit", "chase-1111", "-1200", "CUSTOMER DEPOSIT", False),
                ),
                (),
                (),
                "cursor-1",
                True,
                "request-1",
                NOW,
            )
        return SyncPage(
            (
                tx("in", "chase-2222", "-500", "INTERNAL TRANSFER", False),
                tx("pending", "chase-1111", "90", "SUPPLY STORE", True),
            ),
            (),
            (),
            "cursor-2",
            False,
            "request-2",
            NOW,
        )


def tx(
    identity: str,
    account_id: str,
    amount: str,
    name: str,
    pending: bool,
    *,
    day: int = 28,
) -> ProviderTransaction:
    return ProviderTransaction(
        identity,
        account_id,
        Decimal(amount),
        "USD",
        date(2026, 11, day),
        date(2026, 11, day),
        name,
        pending,
        category="transfer" if "TRANSFER" in name else None,
    )


def connection() -> ReadOnlyConnection:
    return ReadOnlyConnection(
        uuid4(),
        "plaid",
        "ins_chase",
        "Chase",
        "item-safe",
        SecretReference("vault", "banking/all-county/plaid/item-safe"),
        NOW.replace(year=2027),
        ("transactions", "balance", "recurring_transactions"),
    )


def test_two_chase_accounts_complete_incremental_sync_and_transfer_neutrality() -> None:
    provider = SyntheticPlaid()
    batch = acquire_read_only_batch(provider, connection(), cursor=None)
    assert provider.calls == [None, "cursor-1"]
    assert batch.next_cursor == "cursor-2"
    assert len(batch.evidence) == 4
    assert len(batch.digest) == 64
    pending = next(
        item for item in batch.evidence if item.external_transaction_id == "pending"
    )
    assert pending.state == "pending"
    transfers = identify_internal_transfers(batch.evidence)
    assert [
        (item.outflow_id, item.inflow_id, item.income_expense_effect)
        for item in transfers
    ] == [("out", "in", Decimal(0))]


def test_balances_and_luminary_lia_beacon_input_keep_actual_and_projection_distinct() -> (
    None
):
    accounts = SyntheticPlaid().accounts(connection())
    cash = consolidate_cash(accounts)
    assert cash.current == Decimal("15000")
    assert cash.available == Decimal("14300")
    packet = financial_intelligence_input(
        company_id=connection().company_id,
        cash=cash,
        projection_end=date(2026, 12, 15),
        upcoming_obligations=Decimal("2000"),
        payroll_requirement=Decimal("7000"),
        debt_service_requirement=Decimal("500"),
        operating_break_even_revenue=Decimal("45000"),
        projected_collections=Decimal("3000"),
        evidence_digests=("a" * 64,),
    )
    assert packet.actual_cash == Decimal("15000")
    assert packet.projected_cash == Decimal("7800")
    assert packet.projected_shortfall == Decimal(0)
    assert packet.required_collection_target == Decimal(0)
    incomplete = financial_intelligence_input(
        company_id=connection().company_id,
        cash=cash,
        projection_end=date(2026, 12, 15),
        upcoming_obligations=None,
        payroll_requirement=Decimal("7000"),
        debt_service_requirement=Decimal("500"),
        operating_break_even_revenue=None,
        projected_collections=Decimal("3000"),
        evidence_digests=("b" * 64,),
    )
    assert incomplete.projected_cash is None
    assert incomplete.required_collection_target is None


def test_recurring_capital_loan_requires_three_monthly_observations() -> None:
    from app.accounting.bank_connectivity import _normalize

    provider_rows = tuple(
        ProviderTransaction(
            f"loan-{month}",
            "chase-1111",
            Decimal("400"),
            "USD",
            date(2026, month, 1),
            date(2026, month, 1),
            "CAPITAL LOAN PAYMENT",
            False,
        )
        for month in (9, 10, 11)
    )
    evidence = tuple(_normalize(item, NOW) for item in provider_rows)
    assert recurring_debt_candidates(evidence) == (
        ("capital loan payment", Decimal("400"), ("loan-9", "loan-10", "loan-11")),
    )


def test_security_fails_closed_for_inline_secrets_non_chase_and_write_products() -> (
    None
):
    with pytest.raises(BankingIntegrityError, match="opaque"):
        SecretReference("vault", "access_token=do-not-store").validate()
    bad = ReadOnlyConnection(
        uuid4(),
        "plaid",
        "other",
        "Other Bank",
        "item",
        SecretReference("vault", "bank/item"),
        None,
        ("transactions",),
    )
    with pytest.raises(BankingIntegrityError, match="Chase"):
        bad.validate()
    write = ReadOnlyConnection(
        uuid4(),
        "plaid",
        "chase",
        "Chase",
        "item",
        SecretReference("vault", "bank/item"),
        None,
        ("transactions", "transfer"),
    )
    with pytest.raises(BankingIntegrityError, match="read-only"):
        write.validate()


def test_maximum_provider_history_reports_supplemental_chase_import_gap() -> None:
    batch = acquire_read_only_batch(SyntheticPlaid(), connection(), cursor=None)
    coverage = assess_historical_coverage(
        requested_start=date(2020, 1, 1),
        evidence=batch.evidence,
        today=date(2026, 11, 28),
    )
    assert coverage.state == "SUPPLEMENT_REQUIRED"
    assert coverage.gap_start == date(2020, 1, 1)
    assert coverage.supplemental_formats == ("CSV", "OFX", "QFX", "PDF_STATEMENT")


def test_qbo_reconciliation_preserves_evidence_and_never_recognizes_revenue_again() -> (
    None
):
    batch = acquire_read_only_batch(SyntheticPlaid(), connection(), cursor=None)
    transfers = identify_internal_transfers(batch.evidence)
    qbo = (
        ExternalAccountingEvidence(
            "quickbooks",
            "qbo-deposit-1",
            "chase-1111",
            date(2026, 11, 28),
            Decimal("1200"),
            "inflow",
            "USD",
            "c" * 64,
            explicit_bank_transaction_id="deposit",
            target_type="invoice_payment",
            target_identity="invoice-1",
        ),
    )
    dispositions = reconcile_accounting_evidence(batch.evidence, qbo, transfers)
    by_id = {item.bank_transaction_id: item for item in dispositions}
    assert by_id["deposit"].state == "EXACT"
    assert by_id["deposit"].revenue_expense_effect == Decimal(0)
    assert by_id["out"].state == "INTERNAL_TRANSFER"
    assert by_id["in"].state == "INTERNAL_TRANSFER"


def test_governed_forecasts_require_all_five_horizons_and_preserve_missing_inputs() -> (
    None
):
    cash = consolidate_cash(SyntheticPlaid().accounts(connection()))
    company_id = uuid4()
    inputs = tuple(
        financial_intelligence_input(
            company_id=company_id,
            cash=cash,
            projection_end=NOW.date() + timedelta(days=days),
            upcoming_obligations=None if days == 90 else Decimal("1000"),
            payroll_requirement=Decimal("7000"),
            debt_service_requirement=Decimal("500"),
            operating_break_even_revenue=Decimal("45000"),
            projected_collections=Decimal("3000"),
            evidence_digests=(str(days).zfill(64),),
        )
        for days in (7, 14, 30, 60, 90)
    )
    forecasts = rolling_cash_forecasts(inputs)
    assert tuple(item.horizon_days for item in forecasts) == (7, 14, 30, 60, 90)
    assert forecasts[-1].completeness == "MISSING_INPUTS"
    assert forecasts[-1].projected_cash is None
    with pytest.raises(BankingIntegrityError, match="five"):
        rolling_cash_forecasts(inputs[:-1])
