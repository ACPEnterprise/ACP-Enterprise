import pytest
from app.payroll.historical_import import (
    HistoricalPayrollImportError,
    _date,
    preview_historical_payroll,
)


def test_csv_preview_maps_employees_periods_totals_and_holds_unmatched_rows() -> None:
    content = (
        b"Employee,Employee Number,Period Start,Period End,Pay Date,Check Number,Gross Pay,Net Pay,Employer Taxes\n"
        b"Lianne Hernandez,EMP-0006,2026-11-28,2026-12-04,2026-12-11,1001,1000.00,800.00,120.00\n"
        b"Unknown Worker,,2026-11-28,2026-12-04,2026-12-11,1002,500.00,400.00,60.00\n"
    )
    preview = preview_historical_payroll(
        content,
        filename="payroll.csv",
        employees=[
            {
                "id": "employee-6",
                "employee_number": "EMP-0006",
                "display_name": "Lianne Hernandez",
            }
        ],
    )

    assert preview.file_format == "csv"
    assert preview.counts["source_rows"] == 2
    assert preview.counts["ready"] == 1
    assert preview.counts["held"] == 1
    assert preview.source_totals == {
        "gross": "1500.00",
        "gross_unknown_rows": 0,
        "net": "1200.00",
        "net_unknown_rows": 0,
    }
    assert preview.rows[0].employee_id == "employee-6"
    assert preview.rows[1].status == "HELD"
    assert "employee_unmatched" in preview.rows[1].errors
    assert preview.period_totals[0]["gross"] == "1500.00"


def test_preview_flags_existing_and_within_import_duplicates_without_mutating() -> None:
    content = (
        b"Employee,Period Start,Period End,Pay Date,Check Number,Gross,Net\n"
        b"Lianne Hernandez,2026-11-28,2026-12-04,2026-12-11,1001,1000,800\n"
        b"Lianne Hernandez,2026-11-28,2026-12-04,2026-12-11,1001,1000,800\n"
    )
    preview = preview_historical_payroll(
        content,
        filename="payroll.csv",
        employees=[{"id": "employee-6", "display_name": "Lianne Hernandez"}],
        existing_records=[
            {
                "employee_id": "employee-6",
                "pay_date": "2026-12-11",
                "check_number": "999",
                "gross": "900.00",
                "net": "700.00",
            }
        ],
    )

    assert preview.counts["duplicates"] == 1
    assert preview.rows[1].duplicate_of == "row:2"
    assert preview.existing_overlap_count == 0


def test_preview_requires_source_columns_and_never_treats_missing_money_as_zero() -> (
    None
):
    with pytest.raises(HistoricalPayrollImportError, match="required columns"):
        preview_historical_payroll(
            b"Employee,Gross\nLianne,100\n", filename="payroll.csv"
        )

    content = (
        b"Employee,Period Start,Period End,Pay Date,Gross,Net\n"
        b"Lianne Hernandez,2026-11-28,2026-12-04,2026-12-11,,800\n"
    )
    preview = preview_historical_payroll(content, filename="payroll.csv")
    assert preview.rows[0].gross is None
    assert "gross_missing" in preview.rows[0].errors
    assert preview.source_totals["gross"] == "UNKNOWN"
    assert preview.source_totals["gross_unknown_rows"] == 1


def test_preview_accepts_excel_serial_dates_and_preserves_aggregate_employee_taxes() -> (
    None
):
    assert _date("46336").isoformat() == "2026-11-10"
    content = (
        b"Employee,Period Start,Period End,Pay Date,Gross,Net,Employee Taxes\n"
        b"Lianne Hernandez,2026-11-28,2026-12-04,2026-12-11,1000,800,200\n"
    )
    preview = preview_historical_payroll(
        content,
        filename="payroll.csv",
        employees=[{"id": "employee-6", "display_name": "Lianne Hernandez"}],
    )
    assert preview.rows[0].employee_taxes == 200
