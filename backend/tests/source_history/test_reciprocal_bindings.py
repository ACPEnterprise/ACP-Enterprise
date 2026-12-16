from uuid import uuid4

from app.operational_migration.product_router import _history_bindings
from sqlalchemy import create_engine


def test_directory_and_detail_use_same_scoped_successor():
    company, other, branch, elsewhere = (uuid4() for _ in range(4))
    a, b, c, d = (uuid4() for _ in range(4))
    with create_engine("sqlite://").connect() as conn:
        conn.exec_driver_sql("CREATE TABLE customers (id,company_id,archived_at)")
        conn.exec_driver_sql(
            "CREATE TABLE customer_source_identities (customer_id,company_id,branch_id,source_system,source_customer_id)"
        )
        for target, tenant in ((a, company), (b, company), (c, company), (d, other)):
            conn.exec_driver_sql(
                "INSERT INTO customers VALUES (?,?,NULL)", (target.hex, tenant.hex)
            )
        for target, site, system, key in (
            (a, branch, "housecall_pro", "old"),
            (a, branch, "housecall_pro_source4", "new"),
            (b, branch, "housecall_pro", "new"),
            (c, branch, "housecall_pro", "single"),
            (c, elsewhere, "housecall_pro_source4", "different-branch"),
            (d, branch, "housecall_pro_source4", "foreign"),
        ):
            conn.exec_driver_sql(
                "INSERT INTO customer_source_identities VALUES (?,?,?,?,?)",
                (target.hex, company.hex, site.hex, system, key),
            )
        assert set(conn.execute(_history_bindings(company, branch))) == {
            ("new", a),
            ("single", c),
        }
        conn.exec_driver_sql(
            "UPDATE customers SET archived_at = 'archived' WHERE id = ?", (a.hex,)
        )
        assert set(conn.execute(_history_bindings(company, branch))) == {("single", c)}
