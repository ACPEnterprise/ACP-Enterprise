from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from app.qbo_source.bounded_evidence import (
    BoundedEvidenceError,
    BoundedEvidencePacket,
    latest_bounded_evidence,
    load_bounded_attachment_bodies,
    load_bounded_envelopes,
)
from app.qbo_source.contracts import (
    AcquisitionRequest,
    EntityKind,
    QboSourceEnvelope,
    SnapshotIdentity,
)
from app.qbo_source.evidence import ProtectedFilesystemEvidenceStore, RunState
from app.qbo_source.intuit import AttachmentEvidence
from app.qbo_source.runner import AcquisitionRunner
from app.qbo_source.snapshot_policy import SNAPSHOT_POLICY_VERSION


def _snapshot() -> SnapshotIdentity:
    return SnapshotIdentity(
        snapshot_id="bounded-generation",
        realm_id="synthetic-realm",
        environment="production",
        accounting_date_cutoff=date(2026, 8, 31),
        cutoff_timezone="America/New_York",
        started_at=datetime(2026, 9, 1, 12, tzinfo=timezone.utc),
        api_minor_version=75,
    )


def _envelope(
    kind: str,
    native_id: str,
    payload: dict[str, object],
    *,
    updated_at: datetime | None = None,
) -> QboSourceEnvelope:
    return QboSourceEnvelope.from_native(
        snapshot=_snapshot(),
        native_entity_type=kind,
        native_id=native_id,
        payload={"Id": native_id, **payload},
        acquired_at=datetime(2026, 9, 1, 12, tzinfo=timezone.utc),
        source_updated_at=updated_at,
    )


def _manual_packet(
    tmp_path: Path,
    *,
    native_id: str = "payment-1",
    raw_id: str = "payment-1",
    envelope_currency: str | None = "USD",
    payload_currency: str | None = "USD",
    snapshot_overrides: dict[str, object] | None = None,
    transaction_fields: dict[str, object] | None = None,
    authoritative_date: object = "2026-08-30",
) -> BoundedEvidencePacket:
    root = tmp_path / "evidence"
    (root / "envelopes").mkdir(parents=True)
    payload: dict[str, object] = {"Id": raw_id}
    if payload_currency is not None:
        payload["CurrencyRef"] = {"value": payload_currency}
    payload.update(
        {"TxnDate": "2026-08-30"} if transaction_fields is None else transaction_fields
    )
    raw_bytes = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    raw_digest = hashlib.sha256(raw_bytes).hexdigest()
    (root / "blobs" / raw_digest[:2]).mkdir(parents=True)
    (root / "blobs" / raw_digest[:2] / raw_digest).write_bytes(raw_bytes)
    snapshot: dict[str, object] = {
        "snapshot_id": "bounded-generation",
        "realm_id": "synthetic-realm",
        "environment": "production",
        "accounting_date_cutoff": "2026-08-31",
        "cutoff_timezone": "America/New_York",
        "started_at": "2026-09-01T12:00:00+00:00",
        "api_minor_version": 75,
    }
    snapshot.update(snapshot_overrides or {})
    envelope_document = {
        "schema_version": "qbo-source-envelope/v1",
        "provider": "quickbooks_online",
        "snapshot": snapshot,
        "native_entity_type": "payment",
        "native_id": native_id,
        "sync_token": "1",
        "source_created_at": None,
        "source_updated_at": None,
        "acquired_at": "2026-09-01T12:00:00+00:00",
        "raw_sha256": raw_digest,
        "relationship_ids": [],
        "currency": envelope_currency,
        "source_status": None,
        "source_accounting_meaning": {},
    }
    envelope_bytes = json.dumps(
        envelope_document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    envelope_digest = hashlib.sha256(envelope_bytes).hexdigest()
    (root / "envelopes" / f"{envelope_digest}.json").write_bytes(envelope_bytes)
    manifest_snapshot = {
        "snapshot_id": "bounded-generation",
        "realm_id": "synthetic-realm",
        "environment": "production",
        "accounting_date_cutoff": "2026-08-31",
        "cutoff_timezone": "America/New_York",
        "started_at": "2026-09-01T12:00:00+00:00",
        "api_minor_version": 75,
    }
    manifest_path = root / "manifest.json"
    manifest_path.write_text("{}")
    return BoundedEvidencePacket(
        root=root,
        manifest_path=manifest_path,
        manifest={"snapshot": manifest_snapshot},
        bounded_manifest={
            "included_counts": {"payment": 1},
            "included_entities": [
                {
                    "entity_kind": "payment",
                    "source_identity_digest": hashlib.sha256(
                        f"payment:{native_id}".encode()
                    ).hexdigest(),
                    "envelope_sha256": envelope_digest,
                    "raw_sha256": raw_digest,
                    "authoritative_transaction_date": authoritative_date,
                }
            ],
        },
    )


def test_bounded_snapshot_preserves_raw_and_excludes_post_cutoff(
    tmp_path: Path,
) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    store = ProtectedFilesystemEvidenceStore(
        root=tmp_path / "evidence",
        repository_root=repository,
        bounded_snapshot=True,
    )
    store.begin_run(
        run_id="bounded-generation", snapshot=_snapshot(), company_name="Synthetic"
    )
    for item in (
        _envelope("invoice", "before", {"TxnDate": "2026-08-30"}),
        _envelope(
            "invoice",
            "on-cutoff",
            {"TxnDate": "2026-08-31"},
            updated_at=datetime(2026, 9, 1, 13, tzinfo=timezone.utc),
        ),
        _envelope("deposit", "after", {"TxnDate": "2026-09-01"}),
        _envelope("customer", "current", {"Active": True}),
    ):
        store.store_envelope(run_id="bounded-generation", envelope=item)
    source_digest = store.finish_run(
        run_id="bounded-generation",
        state=RunState.COMPLETE,
        ended_at=datetime(2026, 9, 1, 14, tzinfo=timezone.utc),
    )

    run_root = tmp_path / "evidence/runs/bounded-generation"
    source = json.loads((run_root / "manifest.json").read_bytes())
    bounded_bytes = (run_root / "bounded-manifest.json").read_bytes()
    bounded = json.loads(bounded_bytes)
    assert (
        hashlib.sha256((run_root / "manifest.json").read_bytes()).hexdigest()
        == source_digest
    )
    assert source["entity_counts"] == {"customer": 1, "deposit": 1, "invoice": 2}
    assert source["snapshot_policy_version"] == SNAPSHOT_POLICY_VERSION
    assert (
        source["bounded_snapshot_sha256"] == hashlib.sha256(bounded_bytes).hexdigest()
    )
    assert store.bounded_snapshot_summary(run_id="bounded-generation") == {
        "state": "BOUNDED_COMPLETE",
        "snapshot_policy_version": SNAPSHOT_POLICY_VERSION,
        "bounded_snapshot_sha256": hashlib.sha256(bounded_bytes).hexdigest(),
        "post_cutoff_exclusion_sha256": bounded["exclusion_digest"],
        "excluded_post_cutoff_counts": {"deposit": 1},
        "maximum_included_transaction_dates": {"invoice": "2026-08-31"},
    }
    latest = store.latest_bounded_snapshot_summary()
    assert latest is not None
    assert latest["run_id"] == "bounded-generation"
    assert (
        latest["bounded_snapshot_sha256"] == hashlib.sha256(bounded_bytes).hexdigest()
    )
    assert latest["included_counts"] == {"customer": 1, "invoice": 2}
    assert bounded["included_counts"] == {"customer": 1, "invoice": 2}
    assert bounded["state"] == "BOUNDED_COMPLETE"
    assert bounded["excluded_post_cutoff_counts"] == {"deposit": 1}
    assert bounded["maximum_included_transaction_dates"] == {"invoice": "2026-08-31"}
    assert bounded["excluded_post_cutoff"][0]["reason"] == "EXCLUDED_POST_CUTOFF"
    assert bounded["post_cutoff_source_modifications"][0]["classification"] == (
        "POST_CUTOFF_SOURCE_MODIFICATION"
    )
    assert bounded["per_family_policy"]["customer"]["classification"] == (
        "REFERENCE_MASTER_CURRENT"
    )
    assert bounded["per_family_policy"]["bill"]["classification"] == ("EMPTY_CONFIRMED")
    assert "after" not in json.dumps(bounded)


def test_bounded_snapshot_preserves_and_verifies_attachment_bodies(
    tmp_path: Path,
) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    root = tmp_path / "evidence"
    store = ProtectedFilesystemEvidenceStore(
        root=root,
        repository_root=repository,
        bounded_snapshot=True,
    )
    store.begin_run(
        run_id="bounded-generation", snapshot=_snapshot(), company_name="Synthetic"
    )
    store.store_envelope(
        run_id="bounded-generation",
        envelope=_envelope(
            "attachable",
            "attachment-1",
            {"FileName": "receipt.pdf", "Size": 4},
        ),
    )
    body = b"%PDF"
    digest = hashlib.sha256(body).hexdigest()
    store.record_attachment(
        run_id="bounded-generation",
        evidence=AttachmentEvidence(
            attachable_id="attachment-1",
            filename="receipt.pdf",
            content_type="application/pdf",
            declared_size=len(body),
            disposition="BODY_SEALED",
            body_sha256=digest,
            observed_at="2026-09-01T12:00:00+00:00",
        ),
        raw_body=body,
    )
    store.finish_run(
        run_id="bounded-generation",
        state=RunState.COMPLETE,
        ended_at=datetime(2026, 9, 1, 14, tzinfo=timezone.utc),
    )

    packet = latest_bounded_evidence(root)
    assert packet is not None
    attachments = load_bounded_attachment_bodies(packet)
    assert len(attachments) == 1
    assert attachments[0][0]["attachable_id"] == "attachment-1"
    assert attachments[0][0]["body_sha256"] == digest
    assert attachments[0][1] == body
    assert (tmp_path / "evidence/blobs").is_dir()


@pytest.mark.parametrize(
    "snapshot_overrides",
    [
        {"snapshot_id": "wrong-snapshot"},
        {"realm_id": "wrong-realm"},
        {"accounting_date_cutoff": "2026-08-30"},
    ],
)
def test_bounded_envelope_must_match_manifest_snapshot(
    tmp_path: Path, snapshot_overrides: dict[str, object]
) -> None:
    packet = _manual_packet(tmp_path, snapshot_overrides=snapshot_overrides)
    with pytest.raises(BoundedEvidenceError, match="snapshot_conflict"):
        load_bounded_envelopes(packet)


def test_bounded_envelope_native_id_must_match_raw_id(tmp_path: Path) -> None:
    packet = _manual_packet(tmp_path, raw_id="different-payment")
    with pytest.raises(BoundedEvidenceError, match="native_identity_conflict"):
        load_bounded_envelopes(packet)


@pytest.mark.parametrize(
    ("envelope_currency", "payload_currency"),
    [
        ("EUR", "USD"),
        ("EUR", "EUR"),
        ("USD", "EUR"),
        (None, "USD"),
        ("USD", None),
    ],
)
def test_bounded_envelope_currency_must_agree_and_be_usd(
    tmp_path: Path, envelope_currency: str | None, payload_currency: str | None
) -> None:
    packet = _manual_packet(
        tmp_path,
        envelope_currency=envelope_currency,
        payload_currency=payload_currency,
    )
    with pytest.raises(BoundedEvidenceError, match="currency_conflict"):
        load_bounded_envelopes(packet)


def test_bounded_envelope_accepts_manifest_bound_usd_identity(tmp_path: Path) -> None:
    packet = _manual_packet(tmp_path)
    envelopes = load_bounded_envelopes(packet)
    assert len(envelopes) == 1
    assert envelopes[0][1].native_id == "payment-1"


def test_bounded_included_counts_must_match_included_population(tmp_path: Path) -> None:
    packet = _manual_packet(tmp_path)
    packet.bounded_manifest["included_counts"] = {"payment": 2}  # type: ignore[index]
    with pytest.raises(BoundedEvidenceError, match="included_counts_conflict"):
        load_bounded_envelopes(packet)


@pytest.mark.parametrize(
    ("transaction_fields", "authoritative_date", "error"),
    [
        ({}, "2026-08-30", "transaction_date_missing"),
        ({"TxnDate": "not-a-date"}, "2026-08-30", "transaction_date_invalid"),
        ({"Date": "2026-08-30"}, "2026-08-30", "transaction_date_missing"),
        ({"TxnDate": "2026-09-01"}, "2026-09-01", "transaction_date_conflict"),
        ({"TxnDate": "2026-08-30"}, False, "transaction_date_invalid"),
        ({"TxnDate": "2026-08-30"}, "2026-08-29", "transaction_date_conflict"),
    ],
)
def test_bounded_transaction_date_is_revalidated_at_consumption(
    tmp_path: Path,
    transaction_fields: dict[str, object],
    authoritative_date: object,
    error: str,
) -> None:
    packet = _manual_packet(
        tmp_path,
        transaction_fields=transaction_fields,
        authoritative_date=authoritative_date,
    )
    with pytest.raises(BoundedEvidenceError, match=error):
        load_bounded_envelopes(packet)


def test_bounded_payment_date_fallback_is_accepted(tmp_path: Path) -> None:
    packet = _manual_packet(
        tmp_path,
        transaction_fields={"PaymentDate": "2026-08-30"},
        authoritative_date="2026-08-30",
    )
    assert load_bounded_envelopes(packet)[0][1].native_id == "payment-1"


@pytest.mark.asyncio
async def test_missing_authoritative_date_seals_partial(tmp_path: Path) -> None:
    class Provider:
        async def acquire(self, request):  # type: ignore[no-untyped-def]
            yield _envelope("invoice", "missing-date", {})

    repository = tmp_path / "repository"
    repository.mkdir()
    store = ProtectedFilesystemEvidenceStore(
        root=tmp_path / "evidence",
        repository_root=repository,
        bounded_snapshot=True,
    )
    result = await AcquisitionRunner(provider=Provider(), evidence_store=store).run(
        run_id="missing-date",
        request=AcquisitionRequest(_snapshot(), (EntityKind.INVOICE,)),
        company_name="Synthetic",
    )
    manifest = json.loads(
        (tmp_path / "evidence/runs/missing-date/manifest.json").read_bytes()
    )
    assert result.state is RunState.PARTIAL
    assert result.failure_code == "authoritative_transaction_date_missing"
    assert manifest["failure_evidence"]["error_classification"] == (
        "DATA_VALIDATION_FAILURE"
    )
