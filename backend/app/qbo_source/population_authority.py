"""Versioned authority for one exact sealed QBO source population.

The authority is data, not an application constant.  A successor acquisition is
therefore accepted only when an independently approved authority document names
its exact custody identities, population relationship, and financial controls.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path


class QboPopulationAuthorityError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class QboPopulationCounts:
    archive: int
    bounded: int
    bounded_only: int


@dataclass(frozen=True, slots=True)
class QboPopulationControls:
    invoice_open_balance: Decimal
    balance_sheet_accounts_receivable: Decimal
    ar_bridge: Decimal
    provider_unapplied_amount: Decimal
    unlinked_payment_count: int
    unlinked_payment_total: Decimal


@dataclass(frozen=True, slots=True)
class QboPopulationAuthority:
    authority_id: str
    version: int
    company_id: str
    realm_id: str
    source_run_id: str
    accounting_date_cutoff: str
    currency: str
    accounting_basis: str
    source_manifest_sha256: str
    bounded_snapshot_sha256: str
    counts: QboPopulationCounts
    controls: QboPopulationControls
    approved_by: str
    approved_at: str
    authority_digest: str

    @property
    def population_version(self) -> str:
        return f"{self.authority_id}/v{self.version}"


def canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _required_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise QboPopulationAuthorityError(f"{label}_invalid")
    return value


def _digest(value: object, label: str) -> str:
    result = _required_text(value, label)
    if re.fullmatch(r"[0-9a-f]{64}", result) is None:
        raise QboPopulationAuthorityError(f"{label}_invalid")
    return result


def _count(value: object, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise QboPopulationAuthorityError(f"{label}_invalid")
    return value


def _money(value: object, label: str) -> Decimal:
    if value is None or isinstance(value, bool):
        raise QboPopulationAuthorityError(f"{label}_invalid")
    try:
        raw = Decimal(str(value))
        result = raw.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as error:
        raise QboPopulationAuthorityError(f"{label}_invalid") from error
    if not result.is_finite() or raw != result or result < 0:
        raise QboPopulationAuthorityError(f"{label}_invalid")
    return result


def load_population_authority_value(
    value: Mapping[str, object],
) -> QboPopulationAuthority:
    """Validate and return an independently approved, exact authority value."""

    if value.get("contract") != "twelvehats.qbo-population-authority.v1":
        raise QboPopulationAuthorityError("population_authority_contract_invalid")
    if value.get("state") != "APPROVED":
        raise QboPopulationAuthorityError("population_authority_not_approved")
    unsigned = dict(value)
    declared_digest = _digest(
        unsigned.pop("authority_digest", None), "population_authority_digest"
    )
    if canonical_digest(unsigned) != declared_digest:
        raise QboPopulationAuthorityError("population_authority_digest_mismatch")

    scope = value.get("scope")
    sources = value.get("source_authorities")
    populations = value.get("populations")
    controls = value.get("financial_controls")
    approval = value.get("approval")
    if not all(
        isinstance(item, Mapping)
        for item in (scope, sources, populations, controls, approval)
    ):
        raise QboPopulationAuthorityError("population_authority_content_invalid")
    assert isinstance(scope, Mapping)
    assert isinstance(sources, Mapping)
    assert isinstance(populations, Mapping)
    assert isinstance(controls, Mapping)
    assert isinstance(approval, Mapping)

    version = _count(value.get("version"), "population_authority_version")
    if version < 1:
        raise QboPopulationAuthorityError("population_authority_version_invalid")
    counts = QboPopulationCounts(
        archive=_count(populations.get("archive"), "archive_record_count"),
        bounded=_count(populations.get("bounded"), "bounded_record_count"),
        bounded_only=_count(
            populations.get("bounded_only"), "bounded_only_record_count"
        ),
    )
    if counts.bounded != counts.archive + counts.bounded_only:
        raise QboPopulationAuthorityError("population_relationship_invalid")

    parsed_controls = QboPopulationControls(
        invoice_open_balance=_money(
            controls.get("invoice_open_balance"), "invoice_open_balance"
        ),
        balance_sheet_accounts_receivable=_money(
            controls.get("balance_sheet_accounts_receivable"),
            "balance_sheet_accounts_receivable",
        ),
        ar_bridge=_money(controls.get("ar_bridge"), "ar_bridge"),
        provider_unapplied_amount=_money(
            controls.get("provider_unapplied_amount"), "provider_unapplied_amount"
        ),
        unlinked_payment_count=_count(
            controls.get("unlinked_payment_count"), "unlinked_payment_count"
        ),
        unlinked_payment_total=_money(
            controls.get("unlinked_payment_total"), "unlinked_payment_total"
        ),
    )
    if (
        parsed_controls.invoice_open_balance
        - parsed_controls.balance_sheet_accounts_receivable
        != parsed_controls.ar_bridge
    ):
        raise QboPopulationAuthorityError("ar_bridge_relationship_invalid")
    if (
        parsed_controls.unlinked_payment_total
        > parsed_controls.provider_unapplied_amount
    ):
        raise QboPopulationAuthorityError("unlinked_payment_control_invalid")

    currency = _required_text(scope.get("currency"), "population_currency")
    if re.fullmatch(r"[A-Z]{3}", currency) is None:
        raise QboPopulationAuthorityError("population_currency_invalid")
    basis = _required_text(scope.get("accounting_basis"), "accounting_basis")
    if basis not in {"accrual", "cash"}:
        raise QboPopulationAuthorityError("accounting_basis_invalid")

    return QboPopulationAuthority(
        authority_id=_required_text(
            value.get("authority_id"), "population_authority_id"
        ),
        version=version,
        company_id=_required_text(scope.get("company_id"), "company_id"),
        realm_id=_required_text(scope.get("realm_id"), "realm_id"),
        source_run_id=_required_text(scope.get("source_run_id"), "source_run_id"),
        accounting_date_cutoff=_required_text(
            scope.get("accounting_date_cutoff"), "accounting_date_cutoff"
        ),
        currency=currency,
        accounting_basis=basis,
        source_manifest_sha256=_digest(
            sources.get("source_manifest_sha256"), "source_manifest_sha256"
        ),
        bounded_snapshot_sha256=_digest(
            sources.get("bounded_snapshot_sha256"), "bounded_snapshot_sha256"
        ),
        counts=counts,
        controls=parsed_controls,
        approved_by=_required_text(approval.get("approved_by"), "approved_by"),
        approved_at=_required_text(approval.get("approved_at"), "approved_at"),
        authority_digest=declared_digest,
    )


def load_population_authority(
    path: Path, *, expected_digest: str | None = None
) -> QboPopulationAuthority:
    if path.is_symlink() or not path.is_file():
        raise QboPopulationAuthorityError("population_authority_artifact_invalid")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise QboPopulationAuthorityError(
            "population_authority_artifact_invalid"
        ) from error
    if not isinstance(value, Mapping):
        raise QboPopulationAuthorityError("population_authority_artifact_invalid")
    authority = load_population_authority_value(value)
    if expected_digest is not None and authority.authority_digest != _digest(
        expected_digest, "expected_population_authority_digest"
    ):
        raise QboPopulationAuthorityError("population_authority_selection_mismatch")
    return authority


def assert_population_scope(
    authority: QboPopulationAuthority,
    *,
    company_id: object,
    realm_id: object,
    source_run_id: object,
    accounting_date_cutoff: object,
    source_manifest_sha256: object,
    bounded_snapshot_sha256: object,
) -> None:
    observed = {
        "company_id": company_id,
        "realm_id": realm_id,
        "source_run_id": source_run_id,
        "accounting_date_cutoff": accounting_date_cutoff,
        "source_manifest_sha256": source_manifest_sha256,
        "bounded_snapshot_sha256": bounded_snapshot_sha256,
    }
    expected = {
        "company_id": authority.company_id,
        "realm_id": authority.realm_id,
        "source_run_id": authority.source_run_id,
        "accounting_date_cutoff": authority.accounting_date_cutoff,
        "source_manifest_sha256": authority.source_manifest_sha256,
        "bounded_snapshot_sha256": authority.bounded_snapshot_sha256,
    }
    if observed != expected:
        raise QboPopulationAuthorityError("population_authority_scope_mismatch")
