from types import SimpleNamespace
from uuid import uuid4

from app.customers.detail import CustomerDetailService


def test_primary_contact_requires_current_customer_and_membership():
    owner = uuid4()

    def contact(parent, preferred=True):
        return SimpleNamespace(
            id=uuid4(),
            customer_id=parent,
            active=True,
            archived_at=None,
            is_preferred=preferred,
        )

    foreign = contact(uuid4())
    inactive = contact(owner)
    inactive.active = False
    archived = contact(owner)
    archived.archived_at = "earlier"
    local = contact(owner)
    roster = [foreign, inactive, archived, local]
    select = CustomerDetailService.preferred_contact
    for pointer in (foreign, inactive, archived, contact(owner), None):
        assert select(pointer, roster, customer_id=owner) is local
    assert select(foreign, roster[:-1], customer_id=owner) is None
    primary = contact(owner, False)
    assert select(primary, [primary, local], customer_id=owner) is primary
