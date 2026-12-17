"""Run only on an allocated disposable PostgreSQL database with baseline RLS helpers.

Set CRM_TEST_POSTGRES_URL to a postgresql+psycopg URL for a migration role
with BYPASSRLS and CRM_TEST_RESTRICTED_ROLE to a role it can assume without
BYPASSRLS. All objects and grants are local to a new schema and rolled back.
"""

import os
from hashlib import sha256
from pathlib import Path
from runpy import run_path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
REVISIONS = (
    ("b8512f7ac469", "customer_files"),
    ("d35f9743c2a8", "customer_file_locations"),
    ("f6912854dc71", "customer_file_captions"),
    ("713f84cd5e62", "customer_file_archives"),
    ("e27a30c16bd9", "customer_file_jobs"),
)


def _create_parents(db, values):
    # Use only the parent keys needed by these migrations. The RLS functions
    # delegate to the installed baseline. No public tables are in search_path.
    for name, keys in (
        ("customers", "company_id,id"),
        ("branches", "company_id,id"),
        ("service_locations", "id,customer_id"),
        ("jobs", "company_id,branch_id,id"),
    ):
        columns = ", ".join(f"{key} uuid" for key in keys.split(","))
        db.exec_driver_sql(f"CREATE TABLE {name} ({columns}, PRIMARY KEY ({keys}))")
    db.exec_driver_sql(
        "CREATE FUNCTION acp_rls_company_id() RETURNS uuid LANGUAGE sql STABLE "
        "AS $$ SELECT public.acp_rls_company_id() $$"
    )
    db.exec_driver_sql(
        "CREATE FUNCTION acp_rls_branch_allowed(uuid) RETURNS boolean LANGUAGE sql STABLE "
        "AS $$ SELECT public.acp_rls_branch_allowed($1) $$"
    )
    for sql in (
        "INSERT INTO customers VALUES (:company, :customer)",
        "INSERT INTO branches VALUES (:company, :branch)",
        "INSERT INTO service_locations VALUES (:site, :customer)",
        "INSERT INTO jobs VALUES (:company, :branch, :job)",
    ):
        db.execute(sa.text(sql), values)


def _seed(db, values):
    for sql in (
        (
            "INSERT INTO customer_files VALUES "
            "(:file, :company, :branch, :customer, :author, 'test.pdf', 'application/pdf', "
            ":digest, :size, :body, now())"
        ),
        (
            "INSERT INTO customer_file_locations VALUES "
            "(:file, :site, :company, :branch, :customer, :author, now())"
        ),
        (
            "INSERT INTO customer_file_captions VALUES "
            "(:file, :company, :branch, :customer, :author, 'Fixture', 1, now())"
        ),
        (
            "INSERT INTO customer_file_archives VALUES "
            "(:file, :company, :branch, :customer, :author, false, 1, now())"
        ),
        (
            "INSERT INTO customer_file_jobs VALUES "
            "(:file, :job, :company, :branch, :customer, :author, now())"
        ),
    ):
        db.execute(sa.text(sql), values)


def _visibility(db, values, role):
    with db.begin_nested() as scope:
        db.exec_driver_sql(f"SET LOCAL ROLE {role}")
        assert not db.scalar(
            sa.text(
                "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"
            )
        )
        for company, branch, count in (
            (values["company"], values["branch"], 1),
            (uuid4(), values["branch"], 0),
            (values["company"], uuid4(), 0),
        ):
            db.execute(
                sa.text(
                    "SELECT set_config('app.company_id', :company, true), "
                    "set_config('app.branch_ids', :branch, true)"
                ),
                {"company": str(company), "branch": str(branch)},
            )
            for _, table in REVISIONS:
                assert db.scalar(sa.text(f"SELECT count(*) FROM {table}")) == count
                if count:
                    for column in ("company_id", "branch_id"):
                        with (
                            pytest.raises(sa.exc.DBAPIError) as invalid,
                            db.begin_nested(),
                        ):
                            db.execute(
                                sa.text(f"UPDATE {table} SET {column} = :foreign_id"),
                                {"foreign_id": uuid4()},
                            )
                        assert invalid.value.orig.sqlstate == "42501"
        scope.rollback()


def _rollback_checks(db, migrations, role):
    for table, migration in reversed(migrations):
        snapshot = db.exec_driver_sql(f"SELECT * FROM {table}").one()
        # Cover both ways an occupied table must prevent rollback. Check the
        # lock permission separately so a privilege error cannot pass for RLS.
        with db.begin_nested() as scope:
            db.exec_driver_sql(f"SET LOCAL ROLE {role}")
            db.exec_driver_sql("SET LOCAL app.branch_ids = ''")
            db.exec_driver_sql(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")
            assert db.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 0
            with pytest.raises(sa.exc.DBAPIError) as denied, db.begin_nested():
                migration["downgrade"]()
            assert denied.value.orig.sqlstate == "42501"
            scope.rollback()
        with pytest.raises(sa.exc.DBAPIError) as refused, db.begin_nested():
            migration["downgrade"]()
        assert refused.value.orig.sqlstate == "P0001"
        assert "before rollback" in str(refused.value.orig)
        assert db.exec_driver_sql(f"SELECT * FROM {table}").one() == snapshot
        db.exec_driver_sql(f"DELETE FROM {table}")
        migration["downgrade"]()
        assert db.scalar(sa.text("SHOW row_security")) == "on"
        assert db.scalar(sa.text("SELECT to_regclass(:name)"), {"name": table}) is None


def test_file_migration_rollback_and_hidden_rows():
    target = os.getenv("CRM_TEST_POSTGRES_URL")
    principal = os.getenv("CRM_TEST_RESTRICTED_ROLE")
    if not target and not principal:
        pytest.skip("Requires allocated disposable CRM PostgreSQL fixture")
    assert target and principal
    url = sa.engine.make_url(target)
    assert url.drivername == "postgresql+psycopg"
    engine = sa.create_engine(url, poolclass=sa.pool.NullPool)
    schema = "crm_test_" + uuid4().hex
    role = engine.dialect.identifier_preparer.quote_identifier(principal)
    values = {
        key: uuid4()
        for key in ("company", "branch", "customer", "author", "site", "job", "file")
    }
    body = b"%PDF-1.4\nfixture\n%%EOF"
    values.update(body=body, size=len(body), digest=sha256(body).hexdigest())
    # Closing without a commit rolls back DDL even on assertion failure.
    with engine.connect() as db:
        db.exec_driver_sql("SET LOCAL lock_timeout = '2s'")
        db.exec_driver_sql("SET LOCAL row_security = on")
        db.exec_driver_sql(f"CREATE SCHEMA {schema}")
        db.exec_driver_sql(f"SET LOCAL search_path TO {schema}, pg_catalog, pg_temp")
        _create_parents(db, values)
        migrations = []
        with Operations.context(MigrationContext.configure(db)):
            for rev, table in REVISIONS:
                migration = run_path(str(VERSIONS / f"{rev}_{table}.py"))
                migration["upgrade"]()
                migrations.append((table, migration))
            _seed(db, values)
            db.exec_driver_sql(f"GRANT USAGE ON SCHEMA {schema} TO {role}")
            db.exec_driver_sql(f"GRANT ALL ON ALL TABLES IN SCHEMA {schema} TO {role}")
            _visibility(db, values, role)
            _rollback_checks(db, migrations, role)
        db.rollback()
        assert (
            db.scalar(sa.text("SELECT to_regnamespace(:schema)"), {"schema": schema})
            is None
        )
