from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from app.payroll import historical_migration


def test_name_normalization_equates_source_and_native_formats() -> None:
    assert historical_migration.normalized_employee_name("Donahue, Alex") == (
        historical_migration.normalized_employee_name("Alex Donahue")
    )
    assert historical_migration.normalized_employee_name("  Hernández, Lianne ") == (
        "lianne hernandez"
    )
    assert historical_migration._name_without_middle_initials("Donahue, Alex G") == (
        "alex donahue"
    )


def _records() -> list[dict[str, object]]:
    names = [
        "Alex Donahue",
        "Lianne Hernandez",
        *[f"Historical Person {index}" for index in range(1, 29)],
    ]
    records: list[dict[str, object]] = []
    for index in range(709):
        amount = "302958.77" if index == 0 else "0.00"
        records.append(
            {
                "source_identity": f"{index:064x}",
                "source_file_sha256": "a" * 64,
                "row_sha256": f"{index + 1000:064x}",
                "source_row_number": index + 1,
                "transaction_date": "2026-01-09",
                "name": names[index % len(names)],
                "amount": amount,
                "net_amount": "250000.00" if index == 0 else "0.00",
                "payment_method": "Check",
                "reference": str(index + 1),
                "status": "Paid",
            }
        )
    return records


def test_plan_preserves_counts_totals_and_active_alex(monkeypatch) -> None:
    records = _records()
    monkeypatch.setattr(
        historical_migration,
        "historical_archive_catalog",
        lambda **_: {"custody_manifest_sha256": "b" * 64},
    )
    monkeypatch.setattr(
        historical_migration,
        "historical_payroll_records",
        lambda **_: {"total": 709, "records": records},
    )
    monkeypatch.setattr(
        historical_migration,
        "historical_employee_evidence",
        lambda **_: [{"name": "Donahue, Alex", "email": "alex@example.test"}],
    )
    monkeypatch.setattr(
        historical_migration,
        "historical_payroll_detail_evidence",
        lambda **_: [
            {
                "dataset": "payroll_summary",
                "name": "Donahue, Alex",
                "metrics": {
                    "employee_taxes": "123.45",
                    "employer_taxes": "67.89",
                    "ytd_gross": "302958.77",
                },
            },
            {
                "dataset": "payroll_deductions",
                "name": "Alex Donahue",
                "metrics": {"deductions": "10.00"},
            },
        ],
    )
    monkeypatch.setattr(
        historical_migration,
        "historical_2026_wage_control",
        lambda **_: {"verified_unique": True, "matches": [{"amount": "302958.77"}]},
    )
    active_alex = SimpleNamespace(
        id=uuid4(), display_name="Alex Donahue", status="active"
    )
    stale_alex = SimpleNamespace(
        id=uuid4(), display_name="Alex Donahue", status="inactive"
    )
    lianne = SimpleNamespace(
        id=uuid4(), display_name="Lianne Hernandez", status="active"
    )

    plan = historical_migration.build_plan(
        archive_root=Path("/sealed"),
        employees=[active_alex, stale_alex, lianne],
        native_identifiers={active_alex.id: ["email:alex@example.test"]},
    )

    assert len(plan.paychecks) == 709
    assert len(plan.identities) == 30
    assert plan.gross_2026 == Decimal("302958.77")
    alex = next(item for item in plan.identities if item.display_name == "Alex Donahue")
    assert alex.native_employee_id == active_alex.id
    assert alex.resolution_state == "MATCHED"
    assert alex.resolution_reason == "unique_supporting_identifier"
    assert alex.employee_taxes == Decimal("123.45")
    assert alex.employer_taxes == Decimal("67.89")
    assert alex.deductions == Decimal("10.00")
    assert alex.ytd_totals == {"ytd_gross": "302958.77"}
    assert plan.detail_control_totals == {
        "employee_taxes": "123.45",
        "employer_taxes": "67.89",
        "deductions": "10.00",
    }
    unmatched = [
        item for item in plan.identities if item.resolution_state == "UNRESOLVED"
    ]
    assert len(unmatched) == 28
    assert all(item.native_employee_id is None for item in unmatched)


def test_plan_refuses_incomplete_source_population(monkeypatch) -> None:
    monkeypatch.setattr(
        historical_migration,
        "historical_archive_catalog",
        lambda **_: {"custody_manifest_sha256": "b" * 64},
    )
    monkeypatch.setattr(
        historical_migration,
        "historical_payroll_records",
        lambda **_: {"total": 708, "records": []},
    )
    monkeypatch.setattr(
        historical_migration, "historical_employee_evidence", lambda **_: []
    )
    monkeypatch.setattr(
        historical_migration, "historical_payroll_detail_evidence", lambda **_: []
    )
    monkeypatch.setattr(
        historical_migration,
        "historical_2026_wage_control",
        lambda **_: {"verified_unique": True},
    )

    try:
        historical_migration.build_plan(archive_root=Path("/sealed"), employees=[])
    except ValueError as error:
        assert str(error) == "historical_paycheck_count_mismatch"
    else:
        raise AssertionError("incomplete custody population was accepted")
