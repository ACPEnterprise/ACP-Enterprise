from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = (
    ROOT / "alembic" / "versions" / "c8e2g4i6k8m1_create_native_pricing_intelligence.py"
)
SERVICE = ROOT / "app" / "pricing_intelligence" / "service.py"


def test_migration_is_additive_single_head_successor_with_forced_rls() -> None:
    source = MIGRATION.read_text()
    assert 'down_revision: str | Sequence[str] | None = "b7d9f1h3j5l8"' in source
    assert source.count("FORCE ROW LEVEL SECURITY") == 1  # loop applies to all tables
    assert '"pricing_financial_objectives"' in source
    assert '"pricing_benchmark_observations"' in source
    assert '"pricing_calculation_runs"' in source
    assert 'CREATE POLICY "acp_tenant_isolation"' in source
    assert "uq_pricing_objective_one_approved" in source
    assert "price_book_price_versions" not in source
    assert "estimates" not in source
    assert "invoices" not in source


def test_every_persistence_query_is_explicitly_tenant_scoped() -> None:
    source = SERVICE.read_text()
    # Each persisted model is selected only through a context.company.id predicate;
    # forced RLS supplies the independent database boundary.
    assert source.count("== context.company.id") >= 11
    assert "PriceBookServiceItem.company_id == context.company.id" in source
    assert "PriceBookComponent.company_id == context.company.id" in source
