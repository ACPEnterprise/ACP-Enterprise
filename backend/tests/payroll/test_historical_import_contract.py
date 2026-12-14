"""Contract checks for previously-paid historical payroll recovery."""

from app.payroll.historical_import_router import COMMIT_CONFIRMATION, router
from app.payroll.models import (
    HistoricalPayrollImportBatch,
    HistoricalPayrollImportRow,
    HistoricalPayrollReconciliation,
)


def test_import_ledger_is_separate_from_executable_payroll() -> None:
    assert (
        HistoricalPayrollImportBatch.__tablename__
        == "historical_payroll_import_batches"
    )
    assert HistoricalPayrollImportRow.__tablename__ == "historical_payroll_import_rows"
    assert (
        HistoricalPayrollReconciliation.__tablename__
        == "historical_payroll_reconciliations"
    )
    assert "payroll_runs" in HistoricalPayrollImportBatch.metadata.tables
    assert COMMIT_CONFIRMATION == "IMPORT_AS_PREVIOUSLY_PAID"


def test_import_api_exposes_preview_and_explicit_commit_only() -> None:
    paths = {route.path for route in router.routes}
    assert "/api/v1/payroll/historical-import/preview" in paths
    assert "/api/v1/payroll/historical-import/batches/{batch_id}" in paths
    assert "/api/v1/payroll/historical-import/batches/{batch_id}/commit" in paths
    assert "/api/v1/payroll/historical-import/manual-draft" in paths
    assert "/api/v1/payroll/historical-import/batches/{batch_id}/reconcile" in paths
    assert (
        "/api/v1/payroll/historical-import/reconciliations/{reconciliation_id}/approve"
        in paths
    )
    assert not any("payment" in path or "execute" in path for path in paths)
