import pytest
from scripts.migrate_all_county_payroll_history import _guard


def test_guard_accepts_only_isolated_authorized_apply(monkeypatch) -> None:
    monkeypatch.setenv("PRODUCTION_ACCESS_ENABLED", "false")
    monkeypatch.setenv("TARGET_ENVIRONMENT", "payroll_recovery")
    monkeypatch.setenv("PAYROLL_HISTORY_APPLY", "AUTHORIZED_ISOLATED_COPY")
    _guard("postgresql+asyncpg://user:secret@127.0.0.1:18290/recovery", apply=True)


def test_guard_refuses_non_loopback_database(monkeypatch) -> None:
    monkeypatch.setenv("PRODUCTION_ACCESS_ENABLED", "false")
    monkeypatch.setenv("TARGET_ENVIRONMENT", "payroll_recovery")
    with pytest.raises(RuntimeError, match="loopback-only"):
        _guard("postgresql+asyncpg://user:secret@beta.example/recovery", apply=False)
