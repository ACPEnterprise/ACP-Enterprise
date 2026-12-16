from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.qbo_source.accounting_admission_package import build_family_admission_plan
from app.qbo_source.admission_authority import QboAdmissionAuthority, QboFamilyAuthority
from app.qbo_source.chart_admission import (
    QboChartAdmissionError,
    account_draft,
    chart_authority_digest,
    existing_account_outcome,
)
from app.qbo_source.contracts import QboSourceEnvelope, SnapshotIdentity

SNAPSHOT = SnapshotIdentity(
    snapshot_id="all-county-chart-2026-11-19",
    realm_id="all-county-realm",
    environment="production",
    accounting_date_cutoff=date(2026, 11, 19),
    cutoff_timezone="America/New_York",
    started_at=datetime(2026, 11, 19, 20, tzinfo=timezone.utc),
    api_minor_version=75,
)


def account(
    index: int,
    *,
    account_type: str = "Bank",
    code: str | None = None,
    currency: str | None = "USD",
) -> QboSourceEnvelope:
    return QboSourceEnvelope.from_native(
        snapshot=SNAPSHOT,
        native_entity_type="account",
        native_id=f"provider-account-{index}",
        payload={
            "Id": f"provider-account-{index}",
            "SyncToken": "1",
            "AcctNum": code if code is not None else f"{1000 + index}",
            "Name": f"Source Account {index}",
            "AccountType": account_type,
            "AccountSubType": "Checking" if account_type == "Bank" else "",
            "Active": True,
        },
        sync_token="1",
        acquired_at=datetime(2026, 11, 19, 21, tzinfo=timezone.utc),
        currency=currency,
    )


def authority() -> QboAdmissionAuthority:
    return QboAdmissionAuthority(
        source_manifest_sha256="a" * 64,
        bounded_snapshot_sha256="b" * 64,
        admission_plan_sha256="c" * 64,
        admission_plan_digest="d" * 64,
        family_plan_digest="e" * 64,
        accountant_register_sha256="f" * 64,
        accountant_register_digest="1" * 64,
        reconciliation_register_sha256="2" * 64,
        archive_controls_sha256="3" * 64,
        population_reconciliation_sha256="4" * 64,
        archive_custody_manifest_sha256="5" * 64,
        package_receipt_sha256="6" * 64,
        source_record_count=131,
        family_authorities=(
            QboFamilyAuthority(
                family="account",
                source_count=131,
                disposition="ADMIT_SOURCE_BACKED_NATIVE_ACCOUNTS",
                integrity_rule="exact source authority",
            ),
        ),
        chart_currency="USD",
        accounting_basis="accrual",
    )


def test_exact_131_account_population_has_versioned_source_authority() -> None:
    envelopes = tuple((str(index).zfill(64), account(index)) for index in range(131))

    plan = build_family_admission_plan(envelopes)
    family = plan["families"][0]
    drafts = tuple(
        account_draft(item, currency="USD", cutoff=date(2026, 11, 19))
        for _, item in envelopes
    )

    assert plan["chart_currency"] == "USD"
    assert plan["accounting_basis"] == "accrual"
    assert family["source_count"] == 131
    assert family["disposition"] == "ADMIT_SOURCE_BACKED_NATIVE_ACCOUNTS"
    assert len(drafts) == len({item.provider_id for item in drafts}) == 131
    assert len({item.code for item in drafts}) == 131
    assert all(item.classification == "asset" for item in drafts)
    assert all(item.normal_balance == "debit" for item in drafts)


@pytest.mark.parametrize(
    ("account_type", "classification", "normal"),
    (
        ("Accounts Receivable", "asset", "debit"),
        ("Accounts Payable", "liability", "credit"),
        ("Equity", "equity", "credit"),
        ("Income", "revenue", "credit"),
        ("Cost of Goods Sold", "expense", "debit"),
    ),
)
def test_qbo_account_types_map_without_inventing_balances_or_controls(
    account_type: str, classification: str, normal: str
) -> None:
    draft = account_draft(
        account(1, account_type=account_type),
        currency="USD",
        cutoff=date(2026, 11, 19),
    )
    assert draft.classification == classification
    assert draft.normal_balance == normal
    assert not hasattr(draft, "balance")
    assert not hasattr(draft, "control_role")


def test_invalid_account_is_held_without_invalidating_independent_drafts() -> None:
    sources = (
        account(1),
        account(2, account_type="Unsupported Provider Type"),
        account(3),
    )
    admitted = []
    held = []
    for source in sources:
        try:
            admitted.append(
                account_draft(source, currency="USD", cutoff=date(2026, 11, 19))
            )
        except QboChartAdmissionError as error:
            held.append(str(error))
    assert [item.provider_id for item in admitted] == [
        "provider-account-1",
        "provider-account-3",
    ]
    assert held == ["source_account_type_is_unsupported"]


def test_missing_code_and_currency_conflict_fail_closed() -> None:
    missing_code = account(1, code="")
    wrong_currency = account(2, currency="CAD")
    with pytest.raises(QboChartAdmissionError, match="code_is_missing"):
        account_draft(missing_code, currency="USD", cutoff=date(2026, 11, 19))
    with pytest.raises(QboChartAdmissionError, match="currency_conflicts"):
        account_draft(wrong_currency, currency="USD", cutoff=date(2026, 11, 19))


def test_chart_authority_digest_is_tenant_bound_and_replay_stable() -> None:
    company = uuid4()
    kwargs = {
        "authority": authority(),
        "company_id": company,
        "realm_id": "all-county-realm",
        "cutoff": date(2026, 11, 19),
        "account_count": 131,
    }
    first = chart_authority_digest(**kwargs)
    assert first == chart_authority_digest(**kwargs)
    assert first != chart_authority_digest(**{**kwargs, "company_id": uuid4()})
    assert first != chart_authority_digest(**{**kwargs, "account_count": 130})


def test_exact_existing_account_replays_but_conflict_and_foreign_tenant_hold() -> None:
    company, chart = uuid4(), uuid4()
    draft = account_draft(account(1), currency="USD", cutoff=date(2026, 11, 19))
    identity = SimpleNamespace(source_checksum=draft.source_checksum)
    existing = SimpleNamespace(
        company_id=company,
        chart_version_id=chart,
        code=draft.code,
        name=draft.name,
        classification=draft.classification,
        normal_balance=draft.normal_balance,
        status=draft.status,
    )
    assert (
        existing_account_outcome(
            existing,
            identity,
            draft=draft,
            company_id=company,
            chart_id=chart,
        )
        == "replayed"
    )
    assert (
        existing_account_outcome(
            existing,
            SimpleNamespace(source_checksum="f" * 64),
            draft=draft,
            company_id=company,
            chart_id=chart,
        )
        == "held"
    )
    assert (
        existing_account_outcome(
            existing,
            identity,
            draft=draft,
            company_id=uuid4(),
            chart_id=chart,
        )
        == "held"
    )
