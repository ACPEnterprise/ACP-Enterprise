from __future__ import annotations

import json

import pytest
from app.qbo_source.population_authority import (
    QboPopulationAuthorityError,
    assert_population_scope,
    canonical_digest,
    load_population_authority_value,
)


def _authority() -> dict[str, object]:
    value: dict[str, object] = {
        "contract": "twelvehats.qbo-population-authority.v1",
        "state": "APPROVED",
        "authority_id": "all-county-qbo-population",
        "version": 1,
        "scope": {
            "company_id": "company-1",
            "realm_id": "realm-1",
            "source_run_id": "run-1",
            "accounting_date_cutoff": "2026-11-19",
            "currency": "USD",
            "accounting_basis": "accrual",
        },
        "source_authorities": {
            "source_manifest_sha256": "a" * 64,
            "bounded_snapshot_sha256": "b" * 64,
        },
        "populations": {"archive": 20_702, "bounded": 20_748, "bounded_only": 46},
        "financial_controls": {
            "invoice_open_balance": "500584.34",
            "balance_sheet_accounts_receivable": "399782.43",
            "ar_bridge": "100801.91",
            "provider_unapplied_amount": "87544.91",
            "unlinked_payment_count": 73,
            "unlinked_payment_total": "85414.91",
        },
        "approval": {
            "approved_by": "independent-reviewer",
            "approved_at": "2026-12-16T00:00:00Z",
        },
    }
    value["authority_digest"] = canonical_digest(value)
    return value


def test_loads_exact_versioned_population_and_controls() -> None:
    authority = load_population_authority_value(_authority())

    assert authority.population_version == "all-county-qbo-population/v1"
    assert authority.counts.bounded == 20_748
    assert authority.counts.bounded_only == 46
    assert str(authority.controls.ar_bridge) == "100801.91"


@pytest.mark.parametrize(
    ("path", "value", "error"),
    [
        (("populations", "bounded_only"), 45, "population_relationship_invalid"),
        (("financial_controls", "ar_bridge"), "100801.90", "ar_bridge_relationship_invalid"),
        (("financial_controls", "unlinked_payment_total"), "90000.00", "unlinked_payment_control_invalid"),
        (("state",), "PENDING", "population_authority_not_approved"),
    ],
)
def test_rejects_unapproved_or_internally_inconsistent_authority(
    path: tuple[str, ...], value: object, error: str
) -> None:
    authority = _authority()
    target: dict[str, object] = authority
    for key in path[:-1]:
        child = target[key]
        assert isinstance(child, dict)
        target = child
    target[path[-1]] = value
    authority.pop("authority_digest")
    authority["authority_digest"] = canonical_digest(authority)

    with pytest.raises(QboPopulationAuthorityError, match=error):
        load_population_authority_value(authority)


def test_rejects_mutation_without_independent_reseal() -> None:
    value = _authority()
    populations = value["populations"]
    assert isinstance(populations, dict)
    populations["bounded"] = 20_749

    with pytest.raises(QboPopulationAuthorityError, match="digest_mismatch"):
        load_population_authority_value(value)


def test_exact_scope_rejects_successor_source_without_new_authority() -> None:
    authority = load_population_authority_value(_authority())

    with pytest.raises(QboPopulationAuthorityError, match="scope_mismatch"):
        assert_population_scope(
            authority,
            company_id="company-1",
            realm_id="realm-1",
            source_run_id="successor-run",
            accounting_date_cutoff="2026-11-19",
            source_manifest_sha256="a" * 64,
            bounded_snapshot_sha256="b" * 64,
        )


def test_canonical_digest_is_order_independent() -> None:
    left = {"a": 1, "b": {"x": 2}}
    right = json.loads('{"b":{"x":2},"a":1}')
    assert canonical_digest(left) == canonical_digest(right)
