"""Execute the production directory predicate against small in-memory fixtures."""

import sqlite3
from contextlib import closing

import pytest
from app.customers.models import Customer
from app.customers.repository import _directory_match
from sqlalchemy import select
from sqlalchemy.dialects import sqlite


@pytest.mark.parametrize(
    ("query", "ids"),
    [
        ("(727) 555-0123", [1]),
        ("+1 813 555 0456", [1]),
        ("dispatch1@EXAMPLE.ORG", [1]),
        ("María Chen", [1]),
        ("Maria Chen", [1]),
        ("555 Lake Rd, Largo", [2]),
        ("555 Missing Street", []),
        ("pump HOUSE", [2]),
        ("A_1", [2]),
        ("%", []),
        ("727.555.9876", [2]),
        ("secondary@example.org", [2]),
    ],
)
def test_matches(query, ids):
    with closing(sqlite3.connect(":memory:")) as db:
        db.create_function(
            "concat_ws", -1, lambda sep, *parts: sep.join(p for p in parts if p)
        )
        db.executescript("""
        CREATE TABLE customers (id, company_id, customer_number, display_name, legal_name, business_name, email, normalized_email, first_name,last_name,normalized_name,normalized_primary_phone,normalized_secondary_phone);
        CREATE TABLE customer_contacts(customer_id,first_name,last_name,email,normalized_email,normalized_phone,normalized_office_phone);
        CREATE TABLE service_locations(customer_id,address_line_1,address_line_2,city,postal_code,normalized_address,nickname);
        INSERT INTO customers (id,company_id,customer_number,first_name,last_name,normalized_name,email,normalized_primary_phone,normalized_secondary_phone) VALUES
          (1,1,'AB1','María','Chen','maria chen','dispatch1@example.org','+17275550123','8135550456'),
          (2,1,'A_1',NULL,NULL,NULL,NULL,NULL,NULL),
          (3,2,'A_1','María','Chen','maria chen','dispatch1@example.org','+17275550123','8135550456');
        INSERT INTO service_locations VALUES (2,'555 Lake Rd',NULL,'Largo',NULL,'555 lake rd largo','Pump House');
        INSERT INTO customer_contacts (customer_id,normalized_office_phone,email) VALUES (2,'+17275559876','secondary@example.org');
        """)
        statement = select(Customer.__table__.c.id).where(
            Customer.__table__.c.company_id == 1, _directory_match(query)
        )
        compiled = statement.compile(dialect=sqlite.dialect())
        result = db.execute(
            str(compiled), tuple(compiled.params[name] for name in compiled.positiontup)
        )
        assert [row[0] for row in result] == ids
