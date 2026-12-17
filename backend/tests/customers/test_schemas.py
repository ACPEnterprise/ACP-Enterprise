import pytest
from app.customers.schemas import (
    ContactCreate,
    CustomerCreate,
    CustomerType,
    ServiceLocationCreate,
    ServiceLocationUpdate,
)
from pydantic import ValidationError


def test_customer_taxonomy_and_unknown_fields_are_strict() -> None:
    customer = CustomerCreate(
        customer_type=CustomerType.PROPERTY_MANAGEMENT,
        display_name="  Gulf Coast Management  ",
        legal_name="Gulf Coast Management LLC",
    )
    assert customer.display_name == "Gulf Coast Management"
    with pytest.raises(ValidationError):
        CustomerCreate.model_validate(
            {
                "customer_type": "individual",
                "display_name": "Legacy taxonomy",
            }
        )
    with pytest.raises(ValidationError):
        CustomerCreate.model_validate(
            {
                "customer_type": "residential",
                "display_name": "Strict Customer",
                "company_id": "00000000-0000-0000-0000-000000000001",
            }
        )


def test_contact_and_service_location_validation() -> None:
    contact = ContactCreate(
        first_name="Ada",
        last_name="Lovelace",
        email="ADA@EXAMPLE.COM",
        mobile_phone="7275550100",
        is_preferred=True,
    )
    assert contact.email == "ada@example.com"
    with pytest.raises(ValidationError):
        ContactCreate(
            first_name="Ada",
            last_name="Lovelace",
            is_preferred=True,
            active=False,
        )

    location = ServiceLocationCreate(
        address="123 Main Street",
        city="Clearwater",
        state="Florida",
        postal_code="33755",
        country="us",
        gps_latitude=27.9659,
        gps_longitude=-82.8001,
    )
    assert location.country == "US"
    with pytest.raises(ValidationError):
        ServiceLocationCreate(
            address="123 Main Street",
            city="Clearwater",
            state="Florida",
            postal_code="33755",
            gps_latitude=91,
        )


@pytest.mark.parametrize(
    "change",
    [
        {"address": " "},
        {"city": None},
        {"state": "  "},
        {"postal_code": None},
        {"country": None},
        {"is_primary": None},
        {"active": None},
        {"billing_address_override": None},
    ],
)
def test_location_patch_rejects_cleared_required_fields(change):
    with pytest.raises(ValidationError):
        ServiceLocationUpdate.model_validate(change)


def test_location_patch_allows_omissions_and_clears_optional_access_code():
    patch = ServiceLocationUpdate(gate_code=None, city=" Tampa ")
    assert patch.model_dump(exclude_unset=True) == {"city": "Tampa", "gate_code": None}


def test_long_stored_note_does_not_relax_customer_write_limits():
    from datetime import datetime, timezone
    from uuid import uuid4

    from app.customers.schemas import CustomerResponse, CustomerUpdateRequest

    note = "n" * 10001
    data = {"display_name": "Historical", "customer_type": "residential", "notes": note}
    for schema in (CustomerCreate, CustomerUpdateRequest):
        with pytest.raises(ValidationError):
            schema.model_validate(data)
    now = datetime.now(timezone.utc)
    response = CustomerResponse.model_validate({
        **data, "id": uuid4(), "company_id": uuid4(), "primary_contact_id": None,
        "customer_number": "CUS-000001", "created_at": now, "updated_at": now, "archived_at": None,
    })
    assert response.notes == note


@pytest.mark.parametrize("field", ["display_name", "customer_type", "status", "preferred_contact_method", "is_vip"])
def test_customer_patch_rejects_null_required_columns_but_preserves_omissions(field):
    from app.customers.schemas import CustomerUpdateRequest

    with pytest.raises(ValidationError):
        CustomerUpdateRequest.model_validate({field: None})
    patch = CustomerUpdateRequest(email=None, is_vip=False)
    assert patch.model_dump(exclude_unset=True) == {"email": None, "is_vip": False}
