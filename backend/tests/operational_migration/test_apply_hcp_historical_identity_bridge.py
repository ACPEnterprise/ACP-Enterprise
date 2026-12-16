import json
from dataclasses import asdict
from pathlib import Path

import pytest
from app.operational_migration.hcp_historical_identity_bridge import (
    AddressEvidence,
    BridgeDisposition,
    CanonicalCustomerEvidence,
    CanonicalLocationEvidence,
    SourceCustomerEvidence,
    _digest,
)
from scripts.apply_hcp_historical_identity_bridge import (
    AUTHORITY_CONTRACT,
    BridgeAuthority,
    _harden_plan,
    _source_root_digest,
)


def _address(identity: str, line: str = "123 Main St") -> AddressEvidence:
    return AddressEvidence(identity, line, None, "Clearwater", "FL", "33755")


def _canonical(
    identity: str,
    *,
    source_ids: tuple[str, ...] = (),
    email: str = "person@example.test",
    phone: str = "7275550101",
    line: str = "123 Main St",
    location_source_ids: tuple[str, ...] = (),
) -> CanonicalCustomerEvidence:
    return CanonicalCustomerEvidence(
        identity,
        "Example Person",
        email,
        (phone,),
        (
            CanonicalLocationEvidence(
                f"location-{identity}", _address("", line), location_source_ids
            ),
        ),
        source_ids,
    )


def _source(
    identity: str,
    *,
    email: str = "person@example.test",
    phone: str = "7275550101",
    line: str = "123 Main St",
) -> SourceCustomerEvidence:
    return SourceCustomerEvidence(
        identity,
        "Example Person",
        email,
        (phone,),
        (_address(f"source-location-{identity}", line),),
    )


def test_all_new_claimants_are_held_for_one_native_target() -> None:
    plan = _harden_plan(
        source=(_source("source-a"), _source("source-b")),
        canonical=(_canonical("native"),),
    )

    assert plan.bridged == 0
    assert plan.ambiguous == 2
    assert plan.duplicates_prevented == 2
    assert all(item.native_customer_id is None for item in plan.decisions)


def test_existing_binding_is_preserved_and_new_claimant_is_held() -> None:
    plan = _harden_plan(
        source=(_source("new-claim"), _source("established")),
        canonical=(_canonical("native", source_ids=("established",)),),
    )

    decisions = {item.source_customer_id: item for item in plan.decisions}
    assert decisions["established"].disposition is BridgeDisposition.ALREADY_BOUND
    assert decisions["established"].native_customer_id == "native"
    assert decisions["new-claim"].disposition is BridgeDisposition.AMBIGUOUS
    assert decisions["new-claim"].native_customer_id is None


def test_target_reserved_by_source_outside_input_is_not_awarded() -> None:
    plan = _harden_plan(
        source=(_source("new-claim"),),
        canonical=(_canonical("native", source_ids=("prior-source",)),),
    )

    assert plan.bridged == 0
    assert plan.decisions[0].disposition is BridgeDisposition.AMBIGUOUS


def test_duplicate_source_identity_is_rejected_before_indexing() -> None:
    with pytest.raises(ValueError, match="source Customer identities must be unique"):
        _harden_plan(
            source=(_source("duplicate"), _source("duplicate")),
            canonical=(_canonical("native"),),
        )


@pytest.mark.parametrize("identity", ["", "   "])
def test_blank_customer_identity_is_rejected(identity: str) -> None:
    with pytest.raises(ValueError, match="identities must not be blank"):
        _harden_plan(source=(_source(identity),), canonical=(_canonical("native"),))


def test_blank_location_address_never_corroborates() -> None:
    blank = AddressEvidence("source-location-source", "", None, "", "", "")
    source = SourceCustomerEvidence(
        "source",
        "Example Person",
        "person@example.test",
        ("7275550101",),
        (blank,),
    )
    target = CanonicalCustomerEvidence(
        "native",
        "Example Person",
        "person@example.test",
        ("7275550101",),
        (CanonicalLocationEvidence("location-native", blank),),
    )

    plan = _harden_plan(source=(source,), canonical=(target,))

    assert plan.bridged == 1
    assert plan.decisions[0].locations[0].native_location_id is None
    assert plan.decisions[0].locations[0].disposition is BridgeDisposition.QUARANTINED


def test_location_identity_reserved_under_other_customer_is_held() -> None:
    plan = _harden_plan(
        source=(_source("source"),),
        canonical=(
            _canonical("selected"),
            _canonical(
                "other",
                email="other@example.test",
                phone="7275559999",
                line="900 Other St",
                location_source_ids=("source-location-source",),
            ),
        ),
    )

    [location] = plan.decisions[0].locations
    assert location.native_location_id is None
    assert location.disposition is BridgeDisposition.AMBIGUOUS


def test_whitespace_source_location_identity_is_rejected() -> None:
    invalid = SourceCustomerEvidence(
        "source",
        "Example Person",
        "person@example.test",
        ("7275550101",),
        (_address("   "),),
    )

    with pytest.raises(ValueError, match="Location identities must not be blank"):
        _harden_plan(source=(invalid,), canonical=(_canonical("native"),))


def test_customers_sharing_source_location_are_both_held_order_invariant() -> None:
    first = SourceCustomerEvidence(
        "source-a",
        "Example Person",
        "person@example.test",
        ("7275550101",),
        (_address("shared-location"),),
    )
    second = SourceCustomerEvidence(
        "source-b",
        "Example Person",
        "person@example.test",
        ("7275550101",),
        (_address("shared-location"),),
    )
    canonical = (_canonical("native"),)

    forward = _harden_plan(source=(first, second), canonical=canonical)
    reverse = _harden_plan(source=(second, first), canonical=canonical)

    assert forward.digest == reverse.digest
    assert forward.bridged == 0
    assert forward.ambiguous == 2
    assert all(item.native_customer_id is None for item in forward.decisions)


def test_conflicting_existing_location_reservations_hold_source_customer() -> None:
    plan = _harden_plan(
        source=(_source("source"),),
        canonical=(
            _canonical("one", location_source_ids=("source-location-source",)),
            _canonical(
                "two",
                email="other@example.test",
                phone="7275559999",
                line="900 Other St",
                location_source_ids=("source-location-source",),
            ),
        ),
    )

    assert plan.bridged == 0
    assert plan.decisions[0].disposition is BridgeDisposition.AMBIGUOUS


def test_duplicate_native_location_across_parents_is_rejected_order_invariant() -> None:
    shared_location = CanonicalLocationEvidence("shared-native-location", _address(""))
    first = CanonicalCustomerEvidence(
        "first-parent",
        "First Person",
        "first@example.test",
        ("7275550101",),
        (shared_location,),
    )
    second = CanonicalCustomerEvidence(
        "second-parent",
        "Second Person",
        "second@example.test",
        ("7275550102",),
        (shared_location,),
    )

    for canonical in ((first, second), (second, first)):
        with pytest.raises(
            ValueError,
            match="native Location identities must be globally unique",
        ):
            _harden_plan(source=(_source("source"),), canonical=canonical)


def test_weak_phone_and_blank_address_do_not_corroborate_email() -> None:
    blank = AddressEvidence("blank", "", None, "", "", "")
    source = SourceCustomerEvidence(
        "weak", "!!!", "person@example.test", ("1",), (blank,)
    )
    target = CanonicalCustomerEvidence(
        "native",
        "???",
        "person@example.test",
        ("1",),
        (CanonicalLocationEvidence("location", blank),),
    )

    plan = _harden_plan(source=(source,), canonical=(target,))

    assert plan.bridged == 0
    assert plan.quarantined == 1


def test_plan_digest_binds_changed_contact_evidence() -> None:
    first = _harden_plan(
        source=(_source("source", email="first@example.test"),),
        canonical=(_canonical("native", email="first@example.test"),),
    )
    second = _harden_plan(
        source=(_source("source", email="second@example.test"),),
        canonical=(_canonical("native", email="second@example.test"),),
    )

    assert first.digest != second.digest
    assert first.decisions[0].reason != second.decisions[0].reason


def _authority(root: Path, *, cutoff: str) -> BridgeAuthority:
    value = {
        "contract": AUTHORITY_CONTRACT,
        "master_run_id": "00000000-0000-0000-0000-000000000001",
        "company_id": "00000000-0000-0000-0000-000000000002",
        "branch_id": "00000000-0000-0000-0000-000000000003",
        "package_digest": "a" * 64,
        "acquisition_cutoff": cutoff,
        "source_root_digest": _source_root_digest(root),
    }
    return BridgeAuthority(**value, digest=_digest(value))


def test_authority_requires_exact_digest_and_timezone_cutoff(tmp_path: Path) -> None:
    family = tmp_path / "raw" / "customers"
    family.mkdir(parents=True)
    (family / "page.json").write_text('{"customers": []}')
    invalid = _authority(tmp_path, cutoff="2026-12-16")
    manifest = tmp_path / "authority.json"
    manifest.write_text(json.dumps(asdict(invalid)))

    with pytest.raises(ValueError, match="acquisition cutoff"):
        BridgeAuthority.load(
            manifest, source_root=tmp_path, expected_digest=invalid.digest
        )

    valid = _authority(tmp_path, cutoff="2026-12-16T12:00:00-05:00")
    manifest.write_text(json.dumps(asdict(valid)))
    loaded = BridgeAuthority.load(
        manifest, source_root=tmp_path, expected_digest=valid.digest
    )
    assert loaded == valid


def test_source_evidence_symlink_is_rejected(tmp_path: Path) -> None:
    family = tmp_path / "raw" / "customers"
    family.mkdir(parents=True)
    outside = tmp_path / "outside.json"
    outside.write_text('{"customers": []}')
    (family / "page.json").symlink_to(outside)

    with pytest.raises(ValueError, match="must not be a symlink"):
        _source_root_digest(tmp_path)
