import hashlib
import json
from datetime import datetime, time
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from app.accounting.exception_governance import (
    AccountingExceptionGovernanceService,
    OperationalExceptionDraft,
    SourcePopulationDraft,
)
from app.accounting.service import accounting_service
from app.core.config import settings
from app.financial_reporting.service import FinancialReportingService

from tests.accounting.test_service_persistence import journal_command


@pytest.mark.asyncio
async def test_scoped_source_reconciliation_requires_all_posted_legs(
    accounting_fixture,
    tmp_path,
    monkeypatch,
):
    factory, company, branch, actors, period, accounts = accounting_fixture
    command = journal_command(
        company, branch, period, accounts, key=f"control-{company.id}"
    )
    async with factory() as session:
        draft = await accounting_service.create_journal(
            session, context=actors[0], data=command
        )
    async with factory() as session:
        prepared = await accounting_service.prepare_journal(
            session,
            context=actors[0],
            journal_id=draft.id,
            expected_version=draft.version,
        )
    async with factory() as session:
        approved = await accounting_service.approve_journal(
            session,
            context=actors[1],
            journal_id=draft.id,
            expected_version=prepared.version,
            evidence_digest="3" * 64,
            reason="Synthetic approval",
        )
    async with factory() as session:
        await accounting_service.post_journal(
            session,
            context=actors[2],
            journal_id=draft.id,
            expected_version=approved.version,
        )

    context = SimpleNamespace(
        **vars(actors[0]),
        membership=SimpleNamespace(has_all_branch_access=True),
        has_permission=lambda _: True,
    )
    reports = FinancialReportingService()
    scope = {"context": context, "branch_id": branch.id}
    dates = {"start_date": period.start_date, "end_date": period.end_date}

    async def read():
        async with factory() as session:
            return await reports.trial_balance(session, **scope, as_of=period.end_date)

    assert (await read()).quality.variance is None
    directory = tmp_path / "ledger-controls-v1"
    directory.mkdir()
    monkeypatch.setattr(settings, "qbo_production_evidence_root", str(tmp_path))
    key = f"{company.id}/{branch.id}/{period.end_date}"
    raw = b"synthetic,2026-08-30,1000,4000,75.25"
    digest = hashlib.sha256(raw).hexdigest()
    export = directory / f"{digest}.raw"
    export.write_bytes(raw)
    governance = AccountingExceptionGovernanceService()
    authority = {"company_id": company.id, "actor_id": actors[0].user.id}

    async def register(version, *, credit="75.2500", pin=True):
        # Independently specified source fixture. Never derive control legs from report rows.
        common = {
            "source_system": "qualification",
            "source_type": "balanced_rehearsal",
            "source_identity": f"source-{company.id}",
            "source_digest": "2" * 64,
            "posting_rule_version": "qualification-v1",
            "branch_id": str(branch.id),
            "effective_date": "2026-08-30",
        }
        doc = {
            "contract": "accounting-ledger-control/v1",
            "version": version,
            "raw_sha256": digest,
            "company_id": str(company.id),
            "branch_id": str(branch.id),
            "chart_version_id": str(accounts[0].chart_version_id),
            "currency": "USD",
            "basis": "accrual",
            "timezone": "America/New_York",
            "through": "2026-08-31",
            "movements": [
                {
                    **common,
                    "ordinal": 1,
                    "account_id": str(accounts[0].id),
                    "code": "1000",
                    "classification": "asset",
                    "normal_balance": "debit",
                    "debit": "75.2500",
                    "credit": "0.0000",
                },
                {
                    **common,
                    "ordinal": 2,
                    "account_id": str(accounts[1].id),
                    "code": "4000",
                    "classification": "revenue",
                    "normal_balance": "credit",
                    "debit": "0.0000",
                    "credit": credit,
                },
            ],
        }
        payload = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
        sha = hashlib.sha256(payload).hexdigest()
        (directory / f"{sha}.json").write_bytes(payload)
        if pin:
            monkeypatch.setattr(settings, "accounting_ledger_control_pins", {key: sha})
        async with factory() as session, session.begin():
            return await governance.register_population(
                session,
                **authority,
                draft=SourcePopulationDraft(
                    source_system=doc["contract"],
                    population_key=key,
                    version=version,
                    as_of=datetime.combine(
                        period.end_date, time.max, ZoneInfo(company.timezone)
                    ),
                    record_count=2,
                    manifest_digest=sha,
                    evidence_digest=digest,
                ),
            )

    first = await register(1)
    trial = await read()
    async with factory() as session:
        sheet = await reports.balance_sheet(session, **scope, as_of=period.end_date)
        income = await reports.income_statement(session, **scope, **dates)
        ledger = await reports.general_ledger(
            session, **scope, **dates, account_id=accounts[0].id
        )
        whole = await reports.trial_balance(
            session, context=context, as_of=period.end_date
        )
    assert whole.quality.variance is None
    for report in (trial, sheet, income, ledger):
        assert report.quality.control_state == "matched"
        assert report.quality.control_digest == first.manifest_digest
        assert report.quality.control_version == 1
        assert report.quality.completeness == "complete"
        assert report.quality.freshness == "current"
        assert report.quality.variance == Decimal(0)
    assert trial.quality.reconciliation == sheet.quality.reconciliation == "reconciled"
    assert (
        ledger.quality.reconciliation
        == income.quality.reconciliation
        == "not_applicable"
    )
    manifest = directory / f"{first.manifest_digest}.json"
    payload = manifest.read_bytes()
    manifest.write_bytes(payload + b" ")
    assert (await read()).quality.control_state == "invalid_manifest"
    manifest.write_bytes(payload)
    export.write_bytes(b"changed")
    assert (await read()).quality.control_state == "invalid_source"
    export.write_bytes(raw)
    await register(2, credit="75.2400", pin=False)
    assert (await read()).quality.control_state == "unavailable"
    await register(2, credit="75.2400")
    async with factory() as session:
        filtered = await reports.general_ledger(
            session, **scope, **dates, account_id=accounts[0].id
        )
    assert filtered.quality.control_state == "difference"
    assert filtered.quality.variance is None
    assert filtered.quality.reconciliation == "review_required"
    matched = await register(3)
    assert (await read()).quality.control_state == "matched"
    # A disclosure on an earlier version must remain visible without
    # invalidating an independently reconciled replacement.
    async with factory() as session, session.begin():
        await governance.record_exception(
            session,
            **authority,
            draft=OperationalExceptionDraft(
                population_id=first.id,
                exception_identity="older:orphan",
                family="legacy_payment",
                classification="unlinked",
                severity="warning",
                operation_restriction="none",
                source_identity="historic",
                native_identity=None,
                amount=None,
                currency=None,
                description="Earlier unmatched customer reference",
                evidence_digest="e" * 64,
            ),
        )
    disclosed = await read()
    assert disclosed.quality.control_state == "matched"
    assert disclosed.quality.review == "not_required"
    assert disclosed.quality.active_exception_count == 1
    assert disclosed.quality.variance == Decimal(0)
    async with factory() as session, session.begin():
        await governance.record_exception(
            session,
            **authority,
            draft=OperationalExceptionDraft(
                population_id=matched.id,
                exception_identity="review:amount",
                family="balanced_rehearsal",
                classification="variance",
                severity="blocking",
                operation_restriction="source_identity",
                source_identity=command.source_identity,
                native_identity=None,
                amount=Decimal("0.01"),
                currency="USD",
                description="Synthetic discrepancy",
                evidence_digest="d" * 64,
            ),
        )
    held = await read()
    assert held.quality.control_state == "held"
    assert held.quality.variance is None
    assert held.total_debits == trial.total_debits
