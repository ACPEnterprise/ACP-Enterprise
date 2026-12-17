import asyncio
import hashlib
import json
from pathlib import Path

import pytest
from app.operational_migration.hcp_customer_source_history import (
    HcpCustomerSourceHistoryError,
    project_customer_source_history,
    search_customer_source_history,
    verified_source_attachment,
)
from app.operational_migration.product_router import _immutable_attachment_response


def _page(root: Path, family: str, rows: list[dict[str, object]]) -> None:
    target = root / "raw" / family
    target.mkdir(parents=True)
    (target / "page-0001.json").write_text(json.dumps({family: rows}))


def _source(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "acquisition-package-manifest.json").write_text(
        json.dumps(
            {
                "contract": "hcp-source-4-acquisition-package/v1",
                "request_methods": ["GET"],
            }
        )
    )
    _page(
        root,
        "customers",
        [
            {
                "id": "customer-1",
                "display_name": "Richard Example",
                "email": "richard@example.test",
                "notes": "Customer-level access instructions",
                "addresses": [
                    {
                        "id": "location-1",
                        "street": "123 Main St",
                        "street_line_2": "Suite 100",
                        "city": "Clearwater",
                        "state": "FL",
                        "zip": "33755",
                    }
                ],
            }
        ],
    )
    _page(
        root,
        "estimates",
        [
            {
                "id": "estimate-1",
                "estimate_number": "100",
                "customer": {"id": "customer-1"},
                "address": {
                    "id": "location-1",
                    "street": "123 Main St",
                    "street_line_2": "Suite 100",
                    "city": "Clearwater",
                    "state": "FL",
                    "zip": "33755",
                },
                "work_status": "approved",
                "options": [
                    {
                        "id": "option-1",
                        "name": "Repair",
                        "total_amount": 12500,
                        "notes": [
                            {"id": "shared-note", "content": "Repair access note"},
                            {"id": "blank-note", "content": "   "},
                        ],
                    },
                    {
                        "id": "option-2",
                        "name": "Replace",
                        "total_amount": 22500,
                        "notes": [
                            {"id": "shared-note", "content": "Replacement access note"}
                        ],
                    },
                ],
            },
            {
                "id": "estimate-other",
                "customer": {"id": "customer-other"},
                "options": [],
            },
        ],
    )
    _page(
        root,
        "jobs",
        [
            {
                "id": "job-1",
                "customer": {"id": "customer-1"},
                "address": {
                    "id": "location-1",
                    "street": "123 Main St",
                    "street_line_2": "Suite 100",
                    "city": "Clearwater",
                    "state": "FL",
                    "zip": "33755",
                },
                "deleted_at": "2026-06-02T13:00:00Z",
                "canceled_at": "2026-06-01T12:00:00Z",
            },
            {"id": "job-other", "customer": {"id": "customer-other"}},
        ],
    )
    _page(
        root,
        "invoices",
        [
            {
                "id": "invoice-1",
                "job_id": "job-1",
                "invoice_number": "200",
                "status": "paid",
                "amount": 12500,
                "due_amount": 0,
                "items": [
                    {
                        "id": "invoice-line-1",
                        "name": "Source and billed values differ",
                        "amount": 12500,
                        "invoiced_amount": 10000,
                        "total": 11000,
                    },
                    {
                        "id": "invoice-line-zero",
                        "name": "Explicit zero billed value",
                        "amount": 2500,
                        "invoiced_amount": 0,
                        "total": 0,
                    },
                    {
                        "name": "Unavailable source values",
                        "amount": None,
                        "invoiced_amount": None,
                        "total": None,
                    },
                ],
                "payments": [
                    {
                        "id": "payment-1",
                        "status": "succeeded",
                        "amount": 12500,
                        "payment_method": "imported_from_quickbooks",
                        "note": "Deposit recorded by provider",
                    }
                ],
                "refunds": [
                    {
                        "id": None,
                        "status": "succeeded",
                        "amount": 2500,
                        "refunded_at": "2026-05-20T12:00:00Z",
                        "payment_method": "card",
                    }
                ],
            },
            {"id": "invoice-other", "job_id": "job-other", "payments": []},
        ],
    )
    return root


def _seal_collection_pages(
    root: Path, *, acquisition_completed_at: str | None = None
) -> None:
    collections = {}
    for family in ("customers", "jobs", "estimates", "invoices"):
        pages = sorted((root / "raw" / family).glob("*.json"))
        collections[family] = {
            "page_count": len(pages),
            "record_count": sum(
                len(json.loads(path.read_text())[family]) for path in pages
            ),
            "page_sha256s": [
                hashlib.sha256(path.read_bytes()).hexdigest() for path in pages
            ],
        }
    collection = root / "collection-manifest.json"
    collection.write_text(
        json.dumps(
            {
                "collections": collections,
                **(
                    {"acquisition_completed_at": acquisition_completed_at}
                    if acquisition_completed_at is not None
                    else {}
                ),
            }
        )
    )
    package = root / "acquisition-package-manifest.json"
    value = json.loads(package.read_text())
    value["collection_manifest_sha256"] = hashlib.sha256(
        collection.read_bytes()
    ).hexdigest()
    package.write_text(json.dumps(value))


def _replace_with_current_page_manifest(root: Path) -> None:
    families = {}
    for family in ("customers", "jobs", "estimates", "invoices"):
        pages = sorted((root / "raw" / family).glob("*.json"))
        families[family] = {
            "object_count": sum(
                len(json.loads(path.read_text())[family]) for path in pages
            ),
            "page_count": len(pages),
            "pages": [
                {
                    "count": len(json.loads(path.read_text())[family]),
                    "file": f"/custody/{path.name}",
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }
                for path in pages
            ],
        }
    (root / "acquisition-package-manifest.json").unlink()
    (root / "current-source-manifest.json").write_text(
        json.dumps(
            {
                "contract": "hcp-current-provider-acquisition/v1",
                "policy": "GET_ONLY",
                "families": families,
            }
        )
    )


def _bind_company(root: Path, company_id: str = "company-1") -> None:
    manifest = root / "acquisition-package-manifest.json"
    if not manifest.exists():
        manifest = root / "current-source-manifest.json"
    value = json.loads(manifest.read_text())
    value["company_id"] = company_id
    manifest.write_text(json.dumps(value))


def _sealed_custody_manifest(
    attachments: list[dict[str, object]],
    *,
    company_id: str | None = None,
    conflicts: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    value: dict[str, object] = {
        "attachments": attachments,
        "company_id": company_id,
        "conflicts": conflicts or [],
        "contract": "hcp-attachment-custody-manifest/v1",
        "count": len(attachments),
        "total_bytes": sum(
            int(row["size_bytes"])
            for row in attachments
            if row.get("status") == "RECOVERED"
        ),
    }
    value["digest"] = hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return value


def test_projects_exact_customer_history_without_accounting_promotion(
    tmp_path: Path,
) -> None:
    result = project_customer_source_history(
        _source(tmp_path), source_customer_id="customer-1"
    )

    assert result["counts"] == {
        "locations": 1,
        "jobs": 1,
        "appointments": 0,
        "estimates": 1,
        "invoices": 1,
        "payments": 1,
        "refunds": 1,
        "earlier_appointment_versions": 0,
        "held_earlier_appointment_versions": 0,
        "earlier_job_versions": 0,
        "held_earlier_job_versions": 0,
    }
    assert result["locations"][0]["source_id"] == "location-1"
    assert result["locations"][0]["address_line_2"] == "Suite 100"
    assert result["jobs"][0]["source_location_id"] == "location-1"
    assert result["jobs"][0]["source_location"]["address_line_2"] == "Suite 100"
    assert result["jobs"][0]["deleted_at"] == "2026-06-02T13:00:00Z"
    assert result["jobs"][0]["canceled_at"] == "2026-06-01T12:00:00Z"
    assert result["jobs"][0]["appointment_retrieval"]["disposition"] == (
        "NOT_REQUESTED"
    )
    assert result["accepted_as_acp_accounting"] is False
    assert result["mutation_authority"] == "none"
    assert result["estimates"][0]["source_id"] == "estimate-1"
    assert result["estimates"][0]["source_location_id"] == "location-1"
    assert result["estimates"][0]["source_location"]["address_line_2"] == "Suite 100"
    assert result["estimates"][0]["options"][0]["notes"] == [
        {
            "source_id": "shared-note",
            "content": "Repair access note",
            "authority": "HCP_SOURCE_BACKED_ESTIMATE_OPTION_NOTE",
        }
    ]
    assert result["estimates"][0]["options"][1]["notes"][0]["source_id"] == (
        "shared-note"
    )
    payment = result["invoices"][0]["payments"][0]
    assert payment["overlap_disposition"] == (
        "HOLD_FROM_AGGREGATION_PENDING_QBO_RECONCILIATION"
    )
    assert payment["source_note"] == {
        "content": "Deposit recorded by provider",
        "authority": "HCP_SOURCE_BACKED_PAYMENT_NOTE_NOT_TRANSACTION_AUTHORITY",
    }
    refund = result["invoices"][0]["refunds"][0]
    assert refund["identity_disposition"] == "SOURCE_BACKED_UNLINKED_REFUND"
    assert refund["aggregation_safe"] is False
    lines = result["invoices"][0]["line_items"]
    assert lines[0] == {
        "source_id": "invoice-line-1",
        "source_evidence_identity": lines[0]["source_evidence_identity"],
        "source_invoice_id": "invoice-1",
        "source_job_id": "job-1",
        "description": "Source and billed values differ",
        "source_amount_cents": 12500,
        "invoiced_amount_cents": 10000,
        "source_total_cents": 11000,
    }
    assert lines[1]["source_amount_cents"] == 2500
    assert lines[1]["invoiced_amount_cents"] == 0
    assert lines[1]["source_total_cents"] == 0
    assert lines[2]["source_id"] is None
    assert lines[2]["source_amount_cents"] is None
    assert lines[2]["invoiced_amount_cents"] is None
    assert lines[2]["source_total_cents"] is None
    assert len({line["source_evidence_identity"] for line in lines}) == 3


def test_invoice_line_identity_is_parent_bound_and_exact_duplicates_deduplicate(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    path = root / "raw" / "invoices" / "page-0001.json"
    page = json.loads(path.read_text())
    original = page["invoices"][0]["items"][0]
    page["invoices"][0]["items"].append(dict(original))
    path.write_text(json.dumps(page))

    result = project_customer_source_history(root, source_customer_id="customer-1")
    assert [line["source_id"] for line in result["invoices"][0]["line_items"]].count(
        "invoice-line-1"
    ) == 1

    conflict_root = _source(tmp_path / "conflict")
    conflict_path = conflict_root / "raw" / "invoices" / "page-0001.json"
    conflict_page = json.loads(conflict_path.read_text())
    conflict_page["invoices"][1]["items"] = [dict(original)]
    conflict_path.write_text(json.dumps(conflict_page))
    with pytest.raises(
        HcpCustomerSourceHistoryError, match="conflicting_invoice_line_identity"
    ):
        project_customer_source_history(conflict_root, source_customer_id="customer-1")


def test_invoice_line_identity_rejects_changed_value_within_invoice(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    path = root / "raw" / "invoices" / "page-0001.json"
    page = json.loads(path.read_text())
    changed = dict(page["invoices"][0]["items"][0])
    changed["invoiced_amount"] = 9999
    page["invoices"][0]["items"].append(changed)
    path.write_text(json.dumps(page))

    with pytest.raises(
        HcpCustomerSourceHistoryError, match="conflicting_invoice_line_identity"
    ):
        project_customer_source_history(root, source_customer_id="customer-1")


def test_invoice_line_alias_uses_populated_items_when_line_items_is_empty(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    path = root / "raw" / "invoices" / "page-0001.json"
    page = json.loads(path.read_text())
    page["invoices"][0]["line_items"] = []
    path.write_text(json.dumps(page))

    result = project_customer_source_history(root, source_customer_id="customer-1")
    assert [line["source_id"] for line in result["invoices"][0]["line_items"]] == [
        "invoice-line-1",
        "invoice-line-zero",
        None,
    ]
    assert result["invoices"][0]["line_items"][0]["source_total_cents"] == 11000


def test_invoice_line_alias_rejects_conflicting_populated_collections(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    path = root / "raw" / "invoices" / "page-0001.json"
    page = json.loads(path.read_text())
    page["invoices"][0]["line_items"] = [
        {"id": "other-line", "amount": 1, "invoiced_amount": 1, "total": 1}
    ]
    path.write_text(json.dumps(page))

    with pytest.raises(
        HcpCustomerSourceHistoryError,
        match="conflicting_invoice_line_collections",
    ):
        project_customer_source_history(root, source_customer_id="customer-1")


def test_rejects_non_read_only_source_package(tmp_path: Path) -> None:
    root = _source(tmp_path)
    (root / "acquisition-package-manifest.json").write_text(
        json.dumps(
            {
                "contract": "hcp-source-4-acquisition-package/v1",
                "request_methods": ["GET", "POST"],
            }
        )
    )

    with pytest.raises(HcpCustomerSourceHistoryError, match="not_read_only"):
        project_customer_source_history(root, source_customer_id="customer-1")


@pytest.mark.parametrize("tamper", ["digest", "extra_page", "missing_page", "count"])
def test_sealed_collection_pages_fail_closed(tmp_path: Path, tamper: str) -> None:
    root = _source(tmp_path)
    _seal_collection_pages(root)
    if tamper == "digest":
        path = root / "raw" / "invoices" / "page-0001.json"
        value = json.loads(path.read_text())
        value["invoices"][0]["amount"] = 99999
        path.write_text(json.dumps(value))
    elif tamper == "extra_page":
        (root / "raw" / "invoices" / "page-0002.json").write_text(
            json.dumps({"invoices": []})
        )
    elif tamper == "missing_page":
        (root / "raw" / "invoices" / "page-0001.json").unlink()
    else:
        collection = root / "collection-manifest.json"
        value = json.loads(collection.read_text())
        value["collections"]["invoices"]["record_count"] += 1
        collection.write_text(json.dumps(value))
        package = root / "acquisition-package-manifest.json"
        package_value = json.loads(package.read_text())
        package_value["collection_manifest_sha256"] = hashlib.sha256(
            collection.read_bytes()
        ).hexdigest()
        package.write_text(json.dumps(package_value))

    with pytest.raises(
        HcpCustomerSourceHistoryError,
        match="source_(page|collection)",
    ):
        project_customer_source_history(root, source_customer_id="customer-1")


@pytest.mark.parametrize("tamper", ["digest", "extra_page", "missing_page", "count"])
def test_current_family_pages_fail_closed(tmp_path: Path, tamper: str) -> None:
    root = _source(tmp_path)
    _replace_with_current_page_manifest(root)
    if tamper == "digest":
        path = root / "raw" / "invoices" / "page-0001.json"
        value = json.loads(path.read_text())
        value["invoices"][0]["amount"] = 99999
        path.write_text(json.dumps(value))
    elif tamper == "extra_page":
        (root / "raw" / "invoices" / "page-0002.json").write_text(
            json.dumps({"invoices": []})
        )
    elif tamper == "missing_page":
        (root / "raw" / "invoices" / "page-0001.json").unlink()
    else:
        manifest = root / "current-source-manifest.json"
        value = json.loads(manifest.read_text())
        value["families"]["invoices"]["object_count"] += 1
        manifest.write_text(json.dumps(value))

    with pytest.raises(HcpCustomerSourceHistoryError, match="source_page"):
        project_customer_source_history(root, source_customer_id="customer-1")


@pytest.mark.parametrize("layout", ["sealed", "current"])
def test_manifest_bound_source_pages_project_when_exact(
    tmp_path: Path, layout: str
) -> None:
    root = _source(tmp_path)
    if layout == "sealed":
        _seal_collection_pages(root)
    else:
        _replace_with_current_page_manifest(root)
    _bind_company(root)

    result = project_customer_source_history(
        root,
        source_customer_id="customer-1",
        expected_company_id="company-1",
    )
    search = search_customer_source_history(
        root, query="richard", expected_company_id="company-1"
    )

    assert result["counts"]["invoices"] == 1
    assert search["match_count"] == 1


@pytest.mark.parametrize("operation", ["project", "search"])
def test_company_bound_source_rejects_unsealed_page_fixture(
    tmp_path: Path, operation: str
) -> None:
    root = _source(tmp_path)
    _bind_company(root)

    with pytest.raises(HcpCustomerSourceHistoryError, match="source_page_manifest_missing"):
        if operation == "project":
            project_customer_source_history(
                root,
                source_customer_id="customer-1",
                expected_company_id="company-1",
            )
        else:
            search_customer_source_history(
                root,
                query="richard",
                expected_company_id="company-1",
            )


def test_projects_incomplete_job_facts_and_recovered_attachments_as_history(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    details = root / "raw" / "job-details"
    details.mkdir()
    (details / "job-detail-1.json").write_text(
        json.dumps(
            {
                "id": "job-1",
                "description": "Historical leak repair",
                "schedule": {"scheduled_start": "2026-05-20T12:00:00Z"},
                "notes": [{"id": "note-1", "content": "Technician note"}],
                "assigned_employees": [{"id": "employee-1"}],
            }
        )
    )
    appointments = root / "raw" / "appointments"
    appointments.mkdir()
    digest = hashlib.sha256(b"job-1").hexdigest()
    (appointments / f"job-appointments-{digest}-http-200.json").write_text(
        json.dumps(
            {
                "appointments": [
                    {"id": "appointment-1", "start_time": "2026-05-20T12:00:00Z"}
                ]
            }
        )
    )
    appointment_path = appointments / "job-job-1.json"
    appointment_path.write_text(
        json.dumps({"appointments": [{"id": "appointment-1", "job_id": "job-1", "start_time": "2026-05-20T12:00:00Z"}]})
    )
    current_manifest_path = root / "current-source-manifest.json"
    current_manifest_path.write_text(json.dumps({
        "families": {"appointments": {"results": [{
            "count": 1,
            "file": "/discarded/absolute/path/job-job-1.json",
            "job_id": "job-1",
            "sha256": hashlib.sha256(appointment_path.read_bytes()).hexdigest(),
            "status": 200,
        }]}}
    }))
    package_path = root / "acquisition-package-manifest.json"
    package = json.loads(package_path.read_text())
    package["artifacts"] = [{
        "artifact": "raw/job-details/job-detail-1.json",
        "sha256": hashlib.sha256((details / "job-detail-1.json").read_bytes()).hexdigest(),
    }]
    package["current_source_manifest_sha256"] = hashlib.sha256(current_manifest_path.read_bytes()).hexdigest()
    package_path.write_text(json.dumps(package))
    attachment_root = tmp_path / "attachments"
    attachment_root.mkdir()
    (attachment_root / "attachment-body.bin").write_bytes(b"image")
    (attachment_root / "attachment-custody-manifest.json").write_text(
        json.dumps(
            _sealed_custody_manifest(
                [
                    {
                        "source_id": "attachment-1",
                        "job_id": "job-1",
                        "file_name": "leak.jpg",
                        "file_type": "image/jpeg",
                        "size_bytes": 5,
                        "content_sha256": hashlib.sha256(b"image").hexdigest(),
                        "artifact": "attachment-body.bin",
                        "status": "RECOVERED",
                    }
                ]
            )
        )
    )

    result = project_customer_source_history(
        root,
        source_customer_id="customer-1",
        attachment_root=attachment_root,
    )

    job = result["jobs"][0]
    assert job["service_date"] == "2026-05-20T12:00:00Z"
    assert job["description"] == "Historical leak repair"
    assert job["notes"][0]["content"] == "Technician note"
    assert result["customer_note"] == {
        "content": "Customer-level access instructions",
        "source_customer_id": "customer-1",
        "source_manifest_sha256": result["source_manifest_sha256"],
        "source_cutoff": None,
        "authority": "HCP_SOURCE_BACKED_CUSTOMER_NOTE",
    }
    assert job["assigned_employee_source_ids"] == ["employee-1"]
    assert result["counts"]["appointments"] == 1
    assert job["attachments"][0]["body_available"] is True


def test_does_not_substitute_missing_or_earlier_customer_note(tmp_path: Path) -> None:
    root = _source(tmp_path)
    customers_path = root / "raw" / "customers" / "page-0001.json"
    page = json.loads(customers_path.read_text())
    page["customers"][0]["notes"] = "   "
    customers_path.write_text(json.dumps(page))

    result = project_customer_source_history(root, source_customer_id="customer-1")

    assert result["customer_note"] is None


def test_customer_note_uses_digest_bound_collection_cutoff(tmp_path: Path) -> None:
    root = _source(tmp_path)
    _seal_collection_pages(
        root, acquisition_completed_at="2026-08-31T23:59:59Z"
    )
    _bind_company(root)

    result = project_customer_source_history(
        root,
        source_customer_id="customer-1",
        expected_company_id="company-1",
    )

    assert result["customer_note"]["source_cutoff"] == "2026-08-31T23:59:59Z"


def test_searches_historical_customer_and_location_without_native_identity(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    by_name = search_customer_source_history(root, query="richard")
    by_location = search_customer_source_history(root, query="clearwater")
    assert by_location["items"] == [{
        **by_name["items"][0],
        "matching_sites": [{"id": "location-1", "address": "123 Main St, Suite 100, Clearwater, FL, 33755"}],
    }]
    assert by_name["items"][0] == {
        "source_customer_id": "customer-1",
        "display_name": "Richard Example",
        "primary_location": "123 Main St, Suite 100, Clearwater, FL, 33755",
        "authority": "HCP_SOURCE_BACKED_HISTORICAL_CUSTOMER",
        "accepted_as_native": False,
    }
    assert by_name["mutation_authority"] == "none"


def test_exposes_exact_job_embedded_customer_snapshot_when_collection_is_missing(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    details = root / "raw" / "job-details"
    details.mkdir()
    (details / "job-other.json").write_text(
        json.dumps(
            {
                "id": "job-other",
                "customer": {
                    "id": "customer-other",
                    "first_name": "Embedded",
                    "last_name": "Historical",
                },
            }
        )
    )
    manifest_path = root / "acquisition-package-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    detail_path = details / "job-other.json"
    manifest["artifacts"] = [{
        "artifact": "raw/job-details/job-other.json",
        "sha256": hashlib.sha256(detail_path.read_bytes()).hexdigest(),
    }]
    manifest_path.write_text(json.dumps(manifest))

    result = project_customer_source_history(root, source_customer_id="customer-other")
    assert result["counts"]["jobs"] == 1
    assert result["jobs"][0]["source_id"] == "job-other"

    search = search_customer_source_history(root, query="Embedded")
    assert search["items"][0]["source_customer_id"] == "customer-other"


def test_historical_customer_search_requires_bounded_meaningful_query(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    with pytest.raises(HcpCustomerSourceHistoryError, match="too_short"):
        search_customer_source_history(root, query="r")
    with pytest.raises(HcpCustomerSourceHistoryError, match="limit_invalid"):
        search_customer_source_history(root, query="richard", limit=51)


@pytest.mark.parametrize("body", [b"imag", b"imagd"])
def test_holds_attachment_when_body_no_longer_matches_custody(
    tmp_path: Path, body: bytes
) -> None:
    root = _source(tmp_path / "source")
    custody = tmp_path / "custody"
    custody.mkdir()
    (custody / "body.bin").write_bytes(body)
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(
        _sealed_custody_manifest([{
            "source_id": "attachment-1", "job_id": "job-1",
            "artifact": "body.bin", "status": "RECOVERED", "size_bytes": 5,
            "content_sha256": hashlib.sha256(b"image").hexdigest(),
        }])
    ))
    result = project_customer_source_history(root, source_customer_id="customer-1", attachment_root=custody)
    attachment = result["jobs"][0]["attachments"][0]
    assert attachment["body_available"] is False
    assert attachment["view_url"] is None


def test_attachment_display_and_serve_share_exact_custody_relationship(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    _bind_company(root)
    custody = tmp_path / "custody"
    custody.mkdir()
    body = b"verified"
    (custody / "body.bin").write_bytes(body)
    manifest = _sealed_custody_manifest([{
            "source_id": "attachment-1", "job_id": "job-1",
            "customer_id": "customer-1", "artifact": "body.bin",
            "status": "RECOVERED", "size_bytes": len(body),
            "content_sha256": hashlib.sha256(body).hexdigest(),
        }], company_id="company-1")
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))

    history = project_customer_source_history(
        root,
        source_customer_id="customer-1",
        attachment_root=custody,
        expected_company_id="company-1",
    )
    displayed = history["jobs"][0]["attachments"][0]
    served = verified_source_attachment(
        root,
        custody,
        attachment_id="attachment-1",
        expected_company_id="company-1",
    )

    assert displayed["body_available"] is True
    assert served is not None
    assert served[0]["content_sha256"] == displayed["content_sha256"]
    assert served[1].read_bytes() == body


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate", "wrong_job", "wrong_customer", "wrong_company",
        "source_conflict", "source_held", "zero_digest", "row_wrong_company",
        "symlink",
    ],
)
def test_attachment_custody_ambiguity_never_serves(
    tmp_path: Path, mutation: str
) -> None:
    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    _bind_company(root)
    custody = tmp_path / "custody"
    custody.mkdir()
    body = b"verified"
    (custody / "body.bin").write_bytes(body)
    item = {
        "source_id": "attachment-1", "job_id": "job-1",
        "customer_id": "customer-1", "artifact": "body.bin",
        "status": "RECOVERED", "size_bytes": len(body),
        "content_sha256": hashlib.sha256(body).hexdigest(),
    }
    rows = [item]
    company_id = "company-1"
    if mutation == "duplicate":
        rows.append({**item, "job_id": "job-other"})
    elif mutation == "wrong_job":
        item["job_id"] = "missing-job"
    elif mutation == "wrong_customer":
        item["customer_id"] = "customer-other"
    elif mutation == "wrong_company":
        company_id = "other-company"
    elif mutation == "source_conflict":
        (root / "attachment-custody-manifest.json").write_text(json.dumps(
            _sealed_custody_manifest(
                [{**item, "content_sha256": "f" * 64}],
                company_id="company-1",
            )
        ))
    elif mutation == "source_held":
        (root / "attachment-custody-manifest.json").write_text(json.dumps(
            _sealed_custody_manifest(
                [{**item, "status": "HELD"}],
                company_id="company-1",
            )
        ))
    elif mutation == "zero_digest":
        item["content_sha256"] = "0" * 64
    elif mutation == "row_wrong_company":
        item["company_id"] = "other-company"
    else:
        (custody / "body-link.bin").symlink_to(custody / "body.bin")
        item["artifact"] = "body-link.bin"
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(
        _sealed_custody_manifest(rows, company_id=company_id)
    ))

    if mutation == "wrong_company":
        with pytest.raises(HcpCustomerSourceHistoryError, match="company_mismatch"):
            verified_source_attachment(
                root, custody, attachment_id="attachment-1",
                expected_company_id="company-1",
            )
    else:
        assert verified_source_attachment(
            root, custody, attachment_id="attachment-1",
            expected_company_id="company-1",
        ) is None
        if mutation in {"source_held", "zero_digest", "row_wrong_company"}:
            history = project_customer_source_history(
                root,
                source_customer_id="customer-1",
                attachment_root=custody,
                expected_company_id="company-1",
            )
            displayed = history["jobs"][0]["attachments"][0]
            assert displayed["body_available"] is False
            assert displayed["view_url"] is None


def test_attachment_custody_manifest_digest_is_verified(tmp_path: Path) -> None:
    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    _bind_company(root)
    custody = tmp_path / "custody"
    custody.mkdir()
    body = b"verified"
    (custody / "body.bin").write_bytes(body)
    manifest = _sealed_custody_manifest(
        [{
            "source_id": "attachment-1",
            "job_id": "job-1",
            "customer_id": "customer-1",
            "artifact": "body.bin",
            "status": "RECOVERED",
            "size_bytes": len(body),
            "content_sha256": hashlib.sha256(body).hexdigest(),
        }],
        company_id="company-1",
    )
    manifest["digest"] = "0" * 64
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))

    with pytest.raises(
        HcpCustomerSourceHistoryError,
        match="attachment_custody_manifest_digest_mismatch",
    ):
        verified_source_attachment(
            root,
            custody,
            attachment_id="attachment-1",
            expected_company_id="company-1",
        )


def test_unavailable_custody_reference_remains_visible_but_never_serves(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    _bind_company(root)
    custody = tmp_path / "custody"
    custody.mkdir()
    manifest = _sealed_custody_manifest(
        [{
            "source_id": "attachment-1",
            "job_id": "job-1",
            "customer_id": "customer-1",
            "artifact": None,
            "file_name": "missing-photo.jpg",
            "file_type": "image/jpeg",
            "status": "UNAVAILABLE",
            "size_bytes": None,
            "content_sha256": None,
            "unavailable_reason": "NO_APPROVED_GET_REFERENCE",
        }],
        company_id="company-1",
    )
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))

    history = project_customer_source_history(
        root,
        source_customer_id="customer-1",
        attachment_root=custody,
        expected_company_id="company-1",
    )
    displayed = history["jobs"][0]["attachments"][0]
    assert displayed["file_name"] == "missing-photo.jpg"
    assert displayed["body_available"] is False
    assert displayed["view_url"] is None
    assert displayed["conflict_reason"] == "NO_APPROVED_GET_REFERENCE"
    assert verified_source_attachment(
        root,
        custody,
        attachment_id="attachment-1",
        expected_company_id="company-1",
    ) is None


def test_attachment_response_uses_verified_immutable_snapshot(tmp_path: Path) -> None:
    original = b"verified-body"
    body = tmp_path / "body.bin"
    body.write_bytes(original)
    response = _immutable_attachment_response(
        {
            "content_sha256": hashlib.sha256(original).hexdigest(),
            "file_type": "application/octet-stream",
            "size_bytes": len(original),
        },
        body,
    )
    assert response is not None
    body.write_bytes(b"replaced-body")

    messages: list[dict[str, object]] = []

    async def send(message: dict[str, object]) -> None:
        messages.append(message)

    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    asyncio.run(
        response(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "https",
                "path": "/attachment",
                "raw_path": b"/attachment",
                "query_string": b"",
                "headers": [],
                "client": ("test", 1),
                "server": ("test", 443),
            },
            receive,
            send,
        )
    )
    served = b"".join(
        message.get("body", b"")
        for message in messages
        if message.get("type") == "http.response.body"
    )
    assert served == original


def test_relationship_appointment_manifest_binds_retry_bytes_to_job(tmp_path: Path) -> None:
    root = _source(tmp_path)
    folder = root / "raw" / "job-appointments-retry"
    folder.mkdir(parents=True)
    path = folder / "retry.json"
    path.write_text(json.dumps({"appointments": [{"id": "appointment-retry"}]}))
    relationship_path = root / "relationship-appointments-manifest.json"
    relationship_path.write_text(json.dumps({
        "artifacts": [{
            "http_status": 200,
            "job_identity_sha256": hashlib.sha256(b"job-1").hexdigest(),
            "effective_retry_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }]
    }))
    package_path = root / "acquisition-package-manifest.json"
    package = json.loads(package_path.read_text())
    package["appointments_manifest_sha256"] = hashlib.sha256(relationship_path.read_bytes()).hexdigest()
    package_path.write_text(json.dumps(package))
    result = project_customer_source_history(root, source_customer_id="customer-1")
    assert result["appointments"][0]["source_job_id"] == "job-1"
    assert result["jobs"][0]["appointment_retrieval"]["disposition"] == "AVAILABLE"


@pytest.mark.parametrize(
    ("artifact", "envelope", "digest_field", "expected"),
    [
        (
            {"http_status": 400, "requested_at": "2026-08-31T12:00:00Z"},
            {
                "native_job_id": "job-1",
                "http_status": 400,
                "requested_at": "2026-08-31T12:00:00Z",
            },
            "response_sha256",
            "RETRIEVAL_FAILED",
        ),
        (
            {
                "http_status": 400,
                "retry_attempted": True,
                "retry_http_status": 400,
                "requested_at": "2026-08-31T12:00:00Z",
                "retry_requested_at": "2026-08-31T12:01:00Z",
            },
            {
                "native_job_id": "job-1",
                "http_status": 400,
                "requested_at": "2026-08-31T12:01:00Z",
            },
            "retry_response_sha256",
            "RETRY_EXHAUSTED",
        ),
        (
            {"http_status": 400, "requested_at": "2026-08-31T12:00:00Z"},
            {
                "native_job_id": "job-other",
                "http_status": 400,
                "requested_at": "2026-08-31T12:00:00Z",
            },
            "response_sha256",
            "HELD_INVALID_EVIDENCE",
        ),
        (
            {"http_status": 400, "requested_at": "2026-08-31T12:00:00Z"},
            {
                "native_job_id": "job-1",
                "http_status": 200,
                "requested_at": "2026-08-31T12:00:00Z",
            },
            "response_sha256",
            "HELD_INVALID_EVIDENCE",
        ),
        (
            {
                "http_status": 400,
                "retry_attempted": False,
                "retry_http_status": 400,
                "requested_at": "2026-08-31T12:00:00Z",
            },
            {
                "native_job_id": "job-1",
                "http_status": 400,
                "requested_at": "2026-08-31T12:00:00Z",
            },
            "retry_response_sha256",
            "HELD_INVALID_EVIDENCE",
        ),
        (
            {"http_status": 400, "requested_at": "2026-08-31T12:00:00Z"},
            None,
            None,
            "HELD_INVALID_EVIDENCE",
        ),
        (
            {"http_status": 400},
            {
                "native_job_id": "job-1",
                "http_status": 400,
                "requested_at": "2026-08-31T12:00:00Z",
            },
            "response_sha256",
            "HELD_INVALID_EVIDENCE",
        ),
        (
            {"http_status": 400, "requested_at": "2026-08-31T12:00:00Z"},
            {
                "native_job_id": "job-1",
                "http_status": 400,
                "requested_at": "2026-08-31T12:02:00Z",
            },
            "response_sha256",
            "HELD_INVALID_EVIDENCE",
        ),
        (
            {"http_status": 400, "requested_at": "not-a-timestamp"},
            {
                "native_job_id": "job-1",
                "http_status": 400,
                "requested_at": "not-a-timestamp",
            },
            "response_sha256",
            "HELD_INVALID_EVIDENCE",
        ),
    ],
)
def test_preserves_failed_appointment_retrieval_disposition(
    tmp_path: Path,
    artifact: dict[str, object],
    envelope: dict[str, object] | None,
    digest_field: str | None,
    expected: str,
) -> None:
    root = _source(tmp_path)
    if envelope is not None and digest_field is not None:
        folder = root / "raw" / "job-appointments-retry"
        folder.mkdir(parents=True)
        failure = folder / "failure.json"
        failure.write_text(json.dumps(envelope))
        artifact[digest_field] = hashlib.sha256(failure.read_bytes()).hexdigest()
        if artifact.get("retry_attempted") is True:
            original = folder / "original.json"
            original.write_text(
                json.dumps(
                    {
                        "native_job_id": "job-1",
                        "http_status": artifact["http_status"],
                        "requested_at": artifact["requested_at"],
                    }
                )
            )
            artifact["response_sha256"] = hashlib.sha256(
                original.read_bytes()
            ).hexdigest()
    relationship_path = root / "relationship-appointments-manifest.json"
    relationship_path.write_text(
        json.dumps(
            {
                "artifacts": [
                    {
                        **artifact,
                        "job_identity_sha256": hashlib.sha256(b"job-1").hexdigest(),
                    }
                ]
            }
        )
    )
    package_path = root / "acquisition-package-manifest.json"
    package = json.loads(package_path.read_text())
    package["appointments_manifest_sha256"] = hashlib.sha256(
        relationship_path.read_bytes()
    ).hexdigest()
    package_path.write_text(json.dumps(package))

    result = project_customer_source_history(root, source_customer_id="customer-1")
    retrieval = result["jobs"][0]["appointment_retrieval"]

    assert retrieval["disposition"] == expected
    assert result["jobs"][0]["canceled_at"] == "2026-06-01T12:00:00Z"
    assert result["jobs"][0]["deleted_at"] == "2026-06-02T13:00:00Z"
    if expected in {"RETRIEVAL_FAILED", "RETRY_EXHAUSTED"}:
        assert retrieval["request_timestamp"] == (
            artifact.get("retry_requested_at") or "2026-08-31T12:00:00Z"
        )
    if digest_field is None:
        assert retrieval["response_sha256"] is None


@pytest.mark.parametrize(
    ("original_job_id", "original_status"),
    [(None, 400), ("job-other", 400), ("job-1", 200)],
)
def test_retry_requires_matching_original_failure_envelope(
    tmp_path: Path, original_job_id: str | None, original_status: int
) -> None:
    root = _source(tmp_path)
    folder = root / "raw" / "job-appointments-retry"
    folder.mkdir(parents=True)
    retry = folder / "retry.json"
    retry.write_text(
        json.dumps(
            {
                "native_job_id": "job-1",
                "http_status": 400,
                "requested_at": "2026-08-31T12:01:00Z",
            }
        )
    )
    artifact: dict[str, object] = {
        "http_status": 400,
        "retry_attempted": True,
        "retry_http_status": 400,
        "requested_at": "2026-08-31T12:00:00Z",
        "retry_requested_at": "2026-08-31T12:01:00Z",
        "retry_response_sha256": hashlib.sha256(retry.read_bytes()).hexdigest(),
        "job_identity_sha256": hashlib.sha256(b"job-1").hexdigest(),
    }
    if original_job_id is not None:
        original = folder / "original.json"
        original.write_text(
            json.dumps(
                {
                    "native_job_id": original_job_id,
                    "http_status": original_status,
                    "requested_at": "2026-08-31T12:00:00Z",
                }
            )
        )
        artifact["response_sha256"] = hashlib.sha256(
            original.read_bytes()
        ).hexdigest()
    relationship_path = root / "relationship-appointments-manifest.json"
    relationship_path.write_text(json.dumps({"artifacts": [artifact]}))
    package_path = root / "acquisition-package-manifest.json"
    package = json.loads(package_path.read_text())
    package["appointments_manifest_sha256"] = hashlib.sha256(
        relationship_path.read_bytes()
    ).hexdigest()
    package_path.write_text(json.dumps(package))

    result = project_customer_source_history(root, source_customer_id="customer-1")

    assert result["jobs"][0]["appointment_retrieval"]["disposition"] == (
        "HELD_INVALID_EVIDENCE"
    )


def test_distinguishes_empty_success_from_not_requested(tmp_path: Path) -> None:
    root = _source(tmp_path)
    folder = root / "raw" / "job-appointments-2023-plus"
    folder.mkdir(parents=True)
    page = folder / "empty.json"
    page.write_text(json.dumps({"appointments": []}))
    relationship_path = root / "relationship-appointments-manifest.json"
    relationship_path.write_text(
        json.dumps(
            {
                "artifacts": [
                    {
                        "http_status": 200,
                        "job_identity_sha256": hashlib.sha256(b"job-1").hexdigest(),
                        "response_sha256": hashlib.sha256(page.read_bytes()).hexdigest(),
                    }
                ]
            }
        )
    )
    package_path = root / "acquisition-package-manifest.json"
    package = json.loads(package_path.read_text())
    package["appointments_manifest_sha256"] = hashlib.sha256(
        relationship_path.read_bytes()
    ).hexdigest()
    package_path.write_text(json.dumps(package))

    result = project_customer_source_history(root, source_customer_id="customer-1")
    retrieval = {
        job["source_id"]: job["appointment_retrieval"]
        for job in result["jobs"]
    }

    assert retrieval["job-1"]["disposition"] == "EMPTY_SUCCESS"


def test_conflicting_appointment_envelope_holds_without_erasing_visits(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    folder = root / "raw" / "job-appointments-2023-plus"
    folder.mkdir(parents=True)
    page = folder / "one.json"
    page.write_text(json.dumps({"appointments": [{"id": "appointment-1"}]}))
    relationship_path = root / "relationship-appointments-manifest.json"
    job_hash = hashlib.sha256(b"job-1").hexdigest()
    relationship_path.write_text(
        json.dumps(
            {
                "artifacts": [
                    {
                        "http_status": 200,
                        "job_identity_sha256": job_hash,
                        "response_sha256": hashlib.sha256(page.read_bytes()).hexdigest(),
                    },
                    {"http_status": 400, "job_identity_sha256": job_hash},
                ]
            }
        )
    )
    package_path = root / "acquisition-package-manifest.json"
    package = json.loads(package_path.read_text())
    package["appointments_manifest_sha256"] = hashlib.sha256(
        relationship_path.read_bytes()
    ).hexdigest()
    package_path.write_text(json.dumps(package))

    result = project_customer_source_history(root, source_customer_id="customer-1")

    assert [row["source_id"] for row in result["appointments"]] == ["appointment-1"]
    assert result["jobs"][0]["appointment_retrieval"]["disposition"] == (
        "HELD_INVALID_EVIDENCE"
    )


def test_current_manifest_failure_digest_is_held_as_retrieval_evidence(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    _replace_with_current_page_manifest(root)
    direct = root / "raw" / "appointments"
    direct.mkdir(parents=True)
    failure = direct / "job-job-1.json"
    failure.write_text(
        json.dumps(
            {
                "native_job_id": "job-1",
                "http_status": 400,
                "requested_at": "2026-10-03T12:00:00Z",
            }
        )
    )
    current = root / "current-source-manifest.json"
    manifest = json.loads(current.read_text())
    manifest["families"]["appointments"] = {
        "results": [
            {
                "job_id": "job-1",
                "status": 400,
                "file": str(failure),
                "sha256": hashlib.sha256(failure.read_bytes()).hexdigest(),
                "requested_at": "2026-10-03T12:00:00Z",
            }
        ]
    }
    current.write_text(json.dumps(manifest))

    result = project_customer_source_history(root, source_customer_id="customer-1")

    retrieval = result["jobs"][0]["appointment_retrieval"]
    assert retrieval["disposition"] == "RETRIEVAL_FAILED"
    assert retrieval["http_status"] == 400
    assert retrieval["request_timestamp"] == "2026-10-03T12:00:00Z"
    assert retrieval["response_sha256"] == hashlib.sha256(
        failure.read_bytes()
    ).hexdigest()


def test_attachment_availability_is_reverified_after_projection_cache(tmp_path: Path) -> None:
    root = _source(tmp_path / "source")
    custody = tmp_path / "custody"
    custody.mkdir()
    body = custody / "body.bin"
    body.write_bytes(b"image")
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(
        _sealed_custody_manifest([{
            "source_id": "attachment-1", "job_id": "job-1", "artifact": "body.bin",
            "status": "RECOVERED", "size_bytes": 5,
            "content_sha256": hashlib.sha256(b"image").hexdigest(),
        }])
    ))
    first = project_customer_source_history(root, source_customer_id="customer-1", attachment_root=custody)
    assert first["jobs"][0]["attachments"][0]["body_available"] is True
    body.write_bytes(b"alter")
    second = project_customer_source_history(root, source_customer_id="customer-1", attachment_root=custody)
    attachment = second["jobs"][0]["attachments"][0]
    assert attachment["body_available"] is False
    assert attachment["status"] == "UNRESOLVED"


def test_verified_referenced_customer_closure_without_list_row(tmp_path: Path) -> None:
    root = _source(tmp_path)
    detail_root = root / "raw" / "customer-details-referenced-not-listed"
    detail_root.mkdir()
    path = detail_root / "customer-other.json"
    customer_hash = hashlib.sha256(b"customer-other").hexdigest()
    path = detail_root / f"{customer_hash}.json"
    path.write_text(json.dumps({"id": "customer-other", "display_name": "Closure Customer"}))
    reconciliation = root / "reconciliation"
    reconciliation.mkdir()
    closure_path = reconciliation / "referenced-customer-closure-safe.json"
    closure_path.write_text(json.dumps({"results": [{
        "customer_native_id_sha256": customer_hash, "http_status": 200,
        "reference_count": 1, "response_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }]}))
    manifest_path = root / "acquisition-package-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["referenced_customer_closure_sha256"] = hashlib.sha256(closure_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    result = project_customer_source_history(root, source_customer_id="customer-other")
    assert result["source_customer_id"] == "customer-other"


def test_holds_child_referenced_customer_without_substituting_earlier_payload(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)

    result = project_customer_source_history(
        root, source_customer_id="customer-other"
    )
    search = search_customer_source_history(root, query="customer-other")

    assert result["customer_evidence_disposition"] == (
        "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"
    )
    assert result["customer_reference_domains"] == ["estimate", "job"]
    assert result["earlier_history_substituted"] is False
    assert result["counts"]["jobs"] == 1
    assert result["counts"]["estimates"] == 1
    assert search["items"][0]["customer_evidence_disposition"] == (
        "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"
    )


def _earlier_snapshot_index(root: Path, *, display_name="Earlier Family Name") -> tuple[Path, Path]:
    manifest_path = root / "acquisition-package-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest.update({
        "company_id": "company-1",
        "provider_company_id": "provider-company-1",
        "completed_at": "2026-10-03T19:50:27.235382+00:00",
    })
    detail_root = root / "raw" / "earlier-customer-snapshots"
    detail_root.mkdir()
    detail_path = detail_root / "customer-other.json"
    detail_path.write_text(json.dumps({
        "id": "customer-other",
        "company_id": "provider-company-1",
        "display_name": display_name,
        "addresses": [{
            "street": "44 Earlier Way",
            "notes": "private entry instructions",
            "street_line_2": "Unit 7",
            "city": "Clearwater",
            "state": "FL",
            "zip": "33755",
        }],
    }))
    reconciliation = root / "reconciliation"
    reconciliation.mkdir(exist_ok=True)
    index_path = reconciliation / "earlier-customer-snapshot-index.json"
    index_path.write_text(json.dumps({
        "contract": "hcp-earlier-customer-snapshot-index/v1",
        "company_id": "company-1",
        "provider_company_id": "provider-company-1",
        "earlier_source_manifest_sha256": "a" * 64,
        "acquisition_cutoff": "2026-08-31T23:59:59Z",
        "entries": [{
            "source_customer_id": "customer-other",
            "source_customer_id_sha256": hashlib.sha256(b"customer-other").hexdigest(),
            "response_sha256": hashlib.sha256(detail_path.read_bytes()).hexdigest(),
            "file": detail_path.name,
        }],
    }))
    manifest["earlier_customer_snapshot_index_sha256"] = hashlib.sha256(
        index_path.read_bytes()
    ).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    return index_path, detail_path


def test_searches_separately_sealed_earlier_snapshot_without_substitution(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    _earlier_snapshot_index(root)

    search = search_customer_source_history(root, query="Earlier Family")
    address_search = search_customer_source_history(root, query="Unit 7")
    earlier = search_customer_source_history(root, query="Earlier Family", location_query="Unit 7")
    assert earlier["items"][0]["matching_locations"][0]["kind"] == "earlier_snapshot"
    assert "private entry instructions" not in json.dumps(earlier)
    assert not search_customer_source_history(root, query="customer-1", location_query="Unit 7")["items"]
    result = project_customer_source_history(root, source_customer_id="customer-other")

    assert search["match_count"] == 1
    assert address_search["match_count"] == 1
    assert "private entry instructions" not in json.dumps(address_search)
    item = search["items"][0]
    assert item["display_name"] == "Name unavailable"
    assert item["primary_location"] is None
    assert item["earlier_customer_snapshot"]["display_name"] == "Earlier Family Name"
    assert result["customer_evidence_disposition"] == (
        "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"
    )
    assert result["earlier_history_substituted"] is False
    assert result["earlier_customer_snapshot"]["authority"] == (
        "HCP_SOURCE_BACKED_EARLIER_CUSTOMER_SNAPSHOT"
    )


def test_keeps_overlapping_earlier_names_and_addresses_distinct_by_source_id(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    index_path, first_detail = _earlier_snapshot_index(root)
    estimate_path = root / "raw" / "estimates" / "page-0001.json"
    estimate_page = json.loads(estimate_path.read_text())
    estimate_page["estimates"].append(
        {
            "id": "estimate-held-only",
            "customer": {"id": "customer-estimate-only"},
            "options": [],
        }
    )
    estimate_path.write_text(json.dumps(estimate_page))
    second_detail = first_detail.with_name("customer-estimate-only.json")
    second_detail.write_text(
        json.dumps(
            {
                "id": "customer-estimate-only",
                "company_id": "provider-company-1",
                "display_name": "Earlier Family Name",
                "addresses": [{"street": "44 Earlier Way", "city": "Clearwater"}],
            }
        )
    )
    index = json.loads(index_path.read_text())
    index["entries"].append(
        {
            "source_customer_id": "customer-estimate-only",
            "source_customer_id_sha256": hashlib.sha256(
                b"customer-estimate-only"
            ).hexdigest(),
            "response_sha256": hashlib.sha256(second_detail.read_bytes()).hexdigest(),
            "file": second_detail.name,
        }
    )
    index_path.write_text(json.dumps(index))
    manifest_path = root / "acquisition-package-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["earlier_customer_snapshot_index_sha256"] = hashlib.sha256(
        index_path.read_bytes()
    ).hexdigest()
    manifest_path.write_text(json.dumps(manifest))

    result = search_customer_source_history(root, query="44 Earlier Way")

    assert result["match_count"] == 2
    assert {row["source_customer_id"] for row in result["items"]} == {
        "customer-other",
        "customer-estimate-only",
    }
    assert all(row["display_name"] == "Name unavailable" for row in result["items"])


@pytest.mark.parametrize(
    "mutation",
    [
        "foreign_company",
        "future_cutoff",
        "stale_digest",
        "whitespace_digest",
        "whitespace_source_manifest",
        "duplicate_target",
        "foreign_row",
        "foreign_index_branch",
        "foreign_detail_branch",
    ],
)
def test_rejects_invalid_earlier_snapshot_authority(
    tmp_path: Path, mutation: str
) -> None:
    root = _source(tmp_path)
    index_path, detail_path = _earlier_snapshot_index(root)
    index = json.loads(index_path.read_text())
    if mutation == "foreign_company":
        index["provider_company_id"] = "provider-company-2"
    elif mutation == "future_cutoff":
        index["acquisition_cutoff"] = "2026-11-01T00:00:00Z"
    elif mutation == "stale_digest":
        index["entries"][0]["response_sha256"] = "b" * 64
    elif mutation == "whitespace_digest":
        index["entries"][0]["response_sha256"] = " " * 64
    elif mutation == "whitespace_source_manifest":
        index["earlier_source_manifest_sha256"] = "ab" * 31 + "  "
    elif mutation == "duplicate_target":
        index["entries"].append(dict(index["entries"][0]))
    elif mutation == "foreign_index_branch":
        manifest_path = root / "acquisition-package-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["branch_id"] = "branch-A"
        manifest_path.write_text(json.dumps(manifest))
        index["branch_id"] = "branch-B"
    elif mutation == "foreign_detail_branch":
        manifest_path = root / "acquisition-package-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["branch_id"] = "branch-A"
        manifest_path.write_text(json.dumps(manifest))
        detail = json.loads(detail_path.read_text())
        detail["branch_id"] = "branch-B"
        detail_path.write_text(json.dumps(detail))
        index["entries"][0]["response_sha256"] = hashlib.sha256(
            detail_path.read_bytes()
        ).hexdigest()
    else:
        detail = json.loads(detail_path.read_text())
        detail["company_id"] = "provider-company-2"
        detail_path.write_text(json.dumps(detail))
        index["entries"][0]["response_sha256"] = hashlib.sha256(
            detail_path.read_bytes()
        ).hexdigest()
    index_path.write_text(json.dumps(index))
    manifest_path = root / "acquisition-package-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["earlier_customer_snapshot_index_sha256"] = hashlib.sha256(
        index_path.read_bytes()
    ).hexdigest()
    manifest_path.write_text(json.dumps(manifest))

    with pytest.raises(HcpCustomerSourceHistoryError):
        search_customer_source_history(root, query="customer-other")


def test_holds_estimate_only_customer_identity_without_inferred_payload(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    path = root / "raw" / "estimates" / "page-0001.json"
    page = json.loads(path.read_text())
    page["estimates"].append(
        {
            "id": "estimate-held-only",
            "customer": {"id": "customer-estimate-only"},
            "options": [],
        }
    )
    path.write_text(json.dumps(page))

    result = project_customer_source_history(
        root, source_customer_id="customer-estimate-only"
    )

    assert result["customer_evidence_disposition"] == (
        "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"
    )
    assert result["customer_reference_domains"] == ["estimate"]
    assert result["earlier_history_substituted"] is False
    assert result["counts"]["jobs"] == 0
    assert result["counts"]["estimates"] == 1


def test_holds_child_identity_reused_under_different_invoice(tmp_path: Path) -> None:
    root = _source(tmp_path)
    invoice_path = root / "raw" / "invoices" / "page-0001.json"
    page = json.loads(invoice_path.read_text())
    page["invoices"].append({
        "id": "invoice-2", "job_id": "job-1",
        "payments": [{
            "id": "payment-1", "status": "succeeded", "amount": 12500,
            "payment_method": "imported_from_quickbooks",
        }],
    })
    invoice_path.write_text(json.dumps(page))
    with pytest.raises(HcpCustomerSourceHistoryError, match="conflicting_payment_identity"):
        project_customer_source_history(root, source_customer_id="customer-1")


def test_preserves_distinct_unlinked_refund_occurrences(tmp_path: Path) -> None:
    root = _source(tmp_path)
    invoice_path = root / "raw" / "invoices" / "page-0001.json"
    page = json.loads(invoice_path.read_text())
    page["invoices"][0]["refunds"].append(dict(page["invoices"][0]["refunds"][0]))
    invoice_path.write_text(json.dumps(page))
    result = project_customer_source_history(root, source_customer_id="customer-1")
    refunds = result["invoices"][0]["refunds"]
    assert len(refunds) == 2
    assert refunds[0]["source_evidence_identity"] != refunds[1]["source_evidence_identity"]
    assert all(row["source_id"] is None for row in refunds)


def test_holds_child_identity_conflict_outside_requested_customer(tmp_path: Path) -> None:
    root = _source(tmp_path)
    invoice_path = root / "raw" / "invoices" / "page-0001.json"
    page = json.loads(invoice_path.read_text())
    page["invoices"][1]["payments"] = [{
        "id": "payment-1", "status": "succeeded", "amount": 12500,
        "payment_method": "imported_from_quickbooks",
    }]
    invoice_path.write_text(json.dumps(page))
    with pytest.raises(HcpCustomerSourceHistoryError, match="conflicting_payment_identity"):
        project_customer_source_history(root, source_customer_id="customer-1")


def _earlier_appointment_index(root: Path) -> tuple[Path, Path, Path]:
    _seal_collection_pages(
        root, acquisition_completed_at="2026-10-03T00:00:00Z"
    )
    direct = root / "raw" / "appointments"
    direct.mkdir(parents=True, exist_ok=True)
    current_response = direct / "job-job-1.json"
    current_response.write_text(
        json.dumps(
            {
                "appointments": [
                    {
                        "id": "appointment-shared",
                        "job_id": "job-1",
                        "start_time": "2026-10-03T16:00:00Z",
                        "end_time": "2026-10-03T17:00:00Z",
                    }
                ]
            }
        )
    )
    current_manifest = root / "current-source-manifest.json"
    current_manifest.write_text(
        json.dumps(
            {
                "families": {
                    "appointments": {
                        "object_count": 1,
                        "parent_job_count": 1,
                        "results": [
                            {
                                "job_id": "job-1",
                                "status": 200,
                                "count": 1,
                                "file": str(current_response),
                                "sha256": hashlib.sha256(
                                    current_response.read_bytes()
                                ).hexdigest(),
                            }
                        ],
                    }
                }
            }
        )
    )

    earlier_root = root / "raw" / "earlier-appointment-snapshots"
    earlier_root.mkdir(parents=True)
    earlier_response = earlier_root / "job-job-1.json"
    earlier_response.write_text(
        json.dumps(
            {
                "appointments": [
                    {
                        "id": "appointment-prior-only",
                        "job_id": "job-1",
                        "customer_id": "customer-1",
                        "start_time": "2026-08-01T10:00:00Z",
                        "end_time": "2026-08-01T11:00:00Z",
                    },
                    {
                        "id": "appointment-shared",
                        "job_id": "job-1",
                        "customer_id": "customer-1",
                        "start_time": "2026-08-02T10:00:00Z",
                        "end_time": "2026-08-02T11:00:00Z",
                    },
                ]
            }
        )
    )
    response = {
        "source_job_id": "job-1",
        "source_customer_id": "customer-1",
        "file": earlier_response.name,
        "response_sha256": hashlib.sha256(earlier_response.read_bytes()).hexdigest(),
        "count": 2,
    }
    reconciliation = root / "reconciliation"
    reconciliation.mkdir(exist_ok=True)
    source_manifest = reconciliation / "earlier-appointment-source-manifest.json"
    source_manifest.write_text(
        json.dumps(
            {
                "contract": "hcp-earlier-appointment-source-manifest/v1",
                "company_id": "company-1",
                "branch_id": "branch-1",
                "acquisition_cutoff": "2026-08-03T00:00:00Z",
                "original_source_manifest_sha256": "a" * 64,
                "responses": [response],
            }
        )
    )
    index = reconciliation / "earlier-appointment-snapshot-index.json"
    index.write_text(
        json.dumps(
            {
                "contract": "hcp-earlier-appointment-snapshot-index/v1",
                "company_id": "company-1",
                "branch_id": "branch-1",
                "earlier_acquisition_cutoff": "2026-08-03T00:00:00Z",
                "earlier_source_manifest_sha256": hashlib.sha256(
                    source_manifest.read_bytes()
                ).hexdigest(),
                "original_source_manifest_sha256": "a" * 64,
                "entries": [
                    {
                        **response,
                        "source_job_id_sha256": hashlib.sha256(
                            b"job-1"
                        ).hexdigest(),
                        "source_customer_id_sha256": hashlib.sha256(
                            b"customer-1"
                        ).hexdigest(),
                    }
                ],
            }
        )
    )
    package = root / "acquisition-package-manifest.json"
    value = json.loads(package.read_text())
    value.update(
        {
            "company_id": "company-1",
            "branch_id": "branch-1",
            "completed_at": "2026-10-03T00:00:00Z",
            "current_source_manifest_sha256": hashlib.sha256(
                current_manifest.read_bytes()
            ).hexdigest(),
            "earlier_appointment_snapshot_index_sha256": hashlib.sha256(
                index.read_bytes()
            ).hexdigest(),
        }
    )
    package.write_text(json.dumps(value))
    return index, source_manifest, earlier_response


def _earlier_job_index(root: Path, *, snapshot=None, original="b" * 64) -> tuple[Path, Path, Path]:
    _seal_collection_pages(root, acquisition_completed_at="2026-10-03T00:00:00Z")
    reconciliation = root / "reconciliation"
    reconciliation.mkdir(exist_ok=True)
    earlier_root = root / "raw" / "earlier-job-snapshots"
    earlier_root.mkdir()
    body = earlier_root / "job-job-1.json"
    body.write_text(
        json.dumps(
            snapshot or {
                "id": "job-1",
                "customer": {"id": "customer-1"},
                "description": "Earlier leak description",
                "notes": [{"id": "note-1", "content": "Earlier field note"}],
                "work_status": "scheduled",
                "schedule": {"scheduled_start": "2026-08-01T10:00:00Z"},
                "assigned_employees": [{"id": "employee-1"}],
                "work_timestamps": {"on_my_way_at": "2026-08-01T09:30:00Z"},
            }
        )
    )
    entry = {
        "source_job_id": "job-1",
        "source_customer_id": "customer-1",
        "file": body.name,
        "body_sha256": hashlib.sha256(body.read_bytes()).hexdigest(),
        "source_job_id_sha256": hashlib.sha256(b"job-1").hexdigest(),
        "source_customer_id_sha256": hashlib.sha256(b"customer-1").hexdigest(),
    }
    source = reconciliation / "earlier-job-source-manifest.json"
    source.write_text(
        json.dumps(
            {
                "contract": "hcp-earlier-job-source-manifest/v1",
                "company_id": "company-1",
                "branch_id": "branch-1",
                "acquisition_cutoff": "2026-08-03T00:00:00Z",
                "original_source_manifest_sha256": original,
                "jobs": [entry],
            }
        )
    )
    index = reconciliation / "earlier-job-snapshot-index.json"
    index.write_text(
        json.dumps(
            {
                "contract": "hcp-earlier-job-snapshot-index/v1",
                "company_id": "company-1",
                "branch_id": "branch-1",
                "earlier_acquisition_cutoff": "2026-08-03T00:00:00Z",
                "earlier_source_manifest_sha256": hashlib.sha256(
                    source.read_bytes()
                ).hexdigest(),
                "original_source_manifest_sha256": original,
                "entries": [entry],
            }
        )
    )
    package = root / "acquisition-package-manifest.json"
    value = json.loads(package.read_text())
    value.update(
        {
            "company_id": "company-1",
            "branch_id": "branch-1",
            "completed_at": "2026-10-03T00:00:00Z",
            "earlier_job_snapshot_index_sha256": hashlib.sha256(
                index.read_bytes()
            ).hexdigest(),
        }
    )
    package.write_text(json.dumps(value))
    return index, source, body


def test_exposes_changed_earlier_job_version_without_overwriting_current(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    _earlier_job_index(root)

    result = project_customer_source_history(root, source_customer_id="customer-1")

    assert result["jobs"][0]["description"] is None
    assert result["earlier_job_versions"] == [
        {
            "source_id": "job-1",
            "source_customer_id": "customer-1",
            "source_cutoff": "2026-08-03T00:00:00Z",
            "source_manifest_sha256": result["earlier_job_versions"][0][
                "source_manifest_sha256"
            ],
            "original_source_manifest_sha256": "b" * 64,
            "source_body_sha256": result["earlier_job_versions"][0][
                "source_body_sha256"
            ],
            "active_source_manifest_sha256": result["source_manifest_sha256"],
            "authority": "HCP_SOURCE_BACKED_EARLIER_JOB_VERSION_NOT_CURRENT",
            "description": "Earlier leak description",
            "source_location": None,
            "notes": [{"id": "note-1", "content": "Earlier field note"}],
            "work_timestamps": {"on_my_way_at": "2026-08-01T09:30:00Z"},
            "status": "scheduled",
            "schedule": {"scheduled_start": "2026-08-01T10:00:00Z"},
            "assigned_employee_source_ids": ["employee-1"],
            "deleted_at": None,
            "canceled_at": None,
            "version_disposition": "EARLIER_CHANGED_VERSION",
        }
    ]
    assert result["held_earlier_job_versions"] == []


def test_saved_site_missing_prior_address_never_exposes_current_work(tmp_path):
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
    )

    root = _source(tmp_path)
    old = json.loads((root / "raw/jobs/page-0001.json").read_bytes())["jobs"][0]
    old["address"] = {"street": "Previous address"}
    old["description"] = "Earlier work"
    _earlier_job_index(root, snapshot=old)
    scope = {
        "source_customer_id": "customer-1", "attachment_root": None, "scheduling": True,
        "expected_company_id": "company-1", "expected_branch_id": "branch-1", "selected_site": "location-1",
    }
    current = project_service_history(root, **scope)
    assert current["unlinked_job_count"] == 1 and "Earlier work" not in str(current)
    earlier = project_service_history(root, missing_location_id=True, **scope)
    prior, = earlier["jobs"]
    assert prior["earlier_only"] and prior["earlier"]["description"] == "Earlier work"
    assert not prior["attachments"] and not prior["notes"] and "appointments" not in prior
    assert "123 Main" not in str(earlier)
    with pytest.raises(HcpCustomerSourceHistoryError, match="saved_location_source_mismatch"):
        project_service_history(root, missing_location_id=True, **{**scope, "selected_site": "unknown"})


@pytest.mark.parametrize("changed", ["address", "number", "both"])
def test_service_identity_only_revision_preserves_original_site_and_number(tmp_path, changed):
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
        search_historical_jobs,
    )

    root = _source(tmp_path)
    old = json.loads((root / "raw/jobs/page-0001.json").read_bytes())["jobs"][0]
    if changed != "number":
        old["address"] = {"id": "old-site", "street": "81 Bay St", "street_line_2": "Unit 2",
                          "unused": "private provider data"}
    if changed != "address":
        old["job_number"] = "OLD-77"
    _earlier_job_index(root, snapshot=old)
    scope = {"expected_company_id": "company-1", "expected_branch_id": "branch-1"}
    view = project_service_history(
        root, source_customer_id="customer-1", attachment_root=None, scheduling=False, **scope,
    )
    prior = view["jobs"][0]["earlier"]
    assert "private provider data" not in str(prior)
    full = project_customer_source_history(root, source_customer_id="customer-1")["earlier_job_versions"][0]
    assert "private provider data" not in str(full)
    if changed != "number":
        assert full["source_location"]["source_id"] == "old-site"
        for scheduling in (False, True):
            options = dict(scope, source_customer_id="customer-1", attachment_root=None, scheduling=scheduling)
            previous, = project_service_history(root, selected_site="old-site", **options)["jobs"]
            assert previous["earlier"]["address"]["source_id"] == "old-site"
            assert not previous["attachments"] and not previous["notes"] and previous["address"] is None
            assert not {"description", "appointments", "status", "scheduled_start"} & previous.keys()
            latest, = project_service_history(root, selected_site="location-1", **options)["jobs"]
            assert "earlier" not in latest and "earlier_appointments" not in latest
    if changed != "address":
        assert full["number"] == "OLD-77"

    def find(term="", **filters):
        return search_historical_jobs(root, term=term, page=1, **filters, **scope)["items"]

    if changed != "number":
        assert prior["address"]["source_id"] == "old-site"
        (hit,) = find(location_id="old-site", location_query="81 Bay Street Unit 2")
        assert hit["earlier_cutoff"] == prior["cutoff"]
        assert hit["source_location_id"] == "old-site" and hit["service_address"] == "81 Bay St, Unit 2"
        assert not find("job-1", location_id="old-site", location_query="Main")
        assert not find("Bay", location_query="Main")
        assert "earlier_cutoff" not in find("job-1")[0]
    if changed != "address":
        assert prior["number"] == "OLD-77"
        assert find("OLD-77")[0]["earlier_cutoff"] == prior["cutoff"]
    if changed == "both":
        assert not find("OLD-77", location_query="Main")
        assert find("OLD-77", location_id="old-site")[0]["job_number"] == "OLD-77"


def test_service_revision_search_and_scoped_notes(tmp_path: Path) -> None:
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
        search_historical_jobs,
    )

    root = _source(tmp_path)
    _earlier_job_index(root)
    scope = {"expected_company_id": "company-1", "expected_branch_id": "branch-1"}
    result = search_historical_jobs(root, term="leak field note", page=1, **scope)
    (hit,) = result["items"]
    assert hit["earlier_cutoff"] == "2026-08-03T00:00:00Z" and hit["id"] == "job-1"
    assert "Earlier field note" not in str(hit) and "scheduled_date" not in hit
    assert not search_historical_jobs(root, term="leak employee-1", page=1, **scope)["items"]
    for scheduling in (False, True):
        service = project_service_history(
            root, source_customer_id="customer-1", attachment_root=None, scheduling=scheduling, **scope,
        )
        earlier = service["jobs"][0]["earlier"]
        assert earlier["notes"] == ["Earlier field note"] and earlier["cutoff"] == hit["earlier_cutoff"]
        assert ("scheduled_start" in earlier["service_times"]) is scheduling
        assert "employee-1" not in str(earlier)


def test_holds_moved_earlier_job_without_narrative_or_activity(tmp_path: Path) -> None:
    root = _source(tmp_path)
    _earlier_job_index(root)
    page = root / "raw" / "jobs" / "page-0001.json"
    value = json.loads(page.read_text())
    value["jobs"][0]["customer"]["id"] = "customer-other"
    page.write_text(json.dumps(value))
    _seal_collection_pages(root, acquisition_completed_at="2026-10-03T00:00:00Z")

    result = project_customer_source_history(root, source_customer_id="customer-1")

    assert result["earlier_job_versions"] == []
    held = result["held_earlier_job_versions"][0]
    assert held["disposition"] == "HELD_CUSTOMER_PARENT_CHANGED"
    assert held["current_source_customer_id"] == "customer-other"
    assert not ({"description", "notes", "work_timestamps"} & set(held))


@pytest.mark.parametrize("kind", ["missing_owner", "duplicate"])
def test_disputed_current_job_never_revives_earlier_narrative(tmp_path: Path, kind: str) -> None:
    root = _source(tmp_path)
    _earlier_job_index(root)
    page = root / "raw/jobs/page-0001.json"
    data = json.loads(page.read_bytes())
    job = data["jobs"][0]
    if kind == "duplicate":
        data["jobs"].append({**job, "customer": {"id": "other"}})
    else:
        del job["customer"]
    page.write_text(json.dumps(data))
    _seal_collection_pages(root, acquisition_completed_at="2026-10-03T00:00:00Z")
    view = project_customer_source_history(root, source_customer_id="customer-1", isolate_record_conflicts=True)
    assert view["earlier_job_versions"] == []
    (held,) = view["held_earlier_job_versions"]
    assert held["disposition"] == "HELD_DISPUTED_CURRENT_JOB"
    assert held["current_source_customer_id"] is None
    assert not ({"description", "notes", "work_timestamps", "assigned_employee_source_ids"} & set(held))


@pytest.mark.parametrize("earlier", [True, False])
def test_damaged_job_lists_do_not_hide_verified_work(tmp_path: Path, earlier: bool, monkeypatch) -> None:
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
    )

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from hcp_crm_exceptions import directory_conflicts

    root = _source(tmp_path)
    page = root / "raw/jobs/page-0001.json"
    data = json.loads(page.read_bytes())
    current = data["jobs"][0]
    current["description"] = "Current repair"
    old = {"id": current["id"], "customer": current["customer"], "description": "Earlier repair"}
    damaged = old if earlier else current
    damaged.update(notes={"text": "Private note"}, assigned_employees=42)
    page.write_text(json.dumps(data))
    _earlier_job_index(root, snapshot=old)
    scope = {"expected_company_id": "company-1", "source_customer_id": "customer-1"}
    full = project_customer_source_history(root, **scope, isolate_record_conflicts=True)
    view = project_service_history(root, **scope, expected_branch_id="branch-1", scheduling=True, attachment_root=None)
    assert full["incomplete_job_count"] == view["incomplete_job_count"] == 1
    assert view["jobs"][0]["description"] == "Current repair"
    assert view["jobs"][0]["earlier"]["description"] == "Earlier repair"
    packet = directory_conflicts(root, "company-1")
    prefix = "INVALID_EARLIER_JOB_" if earlier else "INVALID_JOB_"
    assert packet["counts"] == {prefix + "NOTES": 1, prefix + "ASSIGNED_EMPLOYEES": 1}
    assert all(not case["blocks_ordinary_crm"] for case in packet["cases"])
    assert "Private note" not in json.dumps([packet, full, view])


def test_rejects_duplicate_or_tampered_earlier_job_evidence(tmp_path: Path) -> None:
    root = _source(tmp_path)
    index_path, source_path, body = _earlier_job_index(root)
    source = json.loads(source_path.read_text())
    source["jobs"].append({**source["jobs"][0], "file": "other.json"})
    (body.parent / "other.json").write_bytes(body.read_bytes())
    source["jobs"][1]["body_sha256"] = hashlib.sha256(body.read_bytes()).hexdigest()
    source_path.write_text(json.dumps(source))
    index = json.loads(index_path.read_text())
    index["entries"] = source["jobs"]
    index["earlier_source_manifest_sha256"] = hashlib.sha256(
        source_path.read_bytes()
    ).hexdigest()
    index_path.write_text(json.dumps(index))
    package = root / "acquisition-package-manifest.json"
    value = json.loads(package.read_text())
    value["earlier_job_snapshot_index_sha256"] = hashlib.sha256(
        index_path.read_bytes()
    ).hexdigest()
    package.write_text(json.dumps(value))

    with pytest.raises(
        HcpCustomerSourceHistoryError,
        match="earlier_job_snapshot_membership_mismatch",
    ):
        project_customer_source_history(root, source_customer_id="customer-1")


def test_exposes_prior_only_and_changed_appointment_versions_separately(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    _earlier_appointment_index(root)

    result = project_customer_source_history(
        root,
        source_customer_id="customer-1",
        expected_company_id="company-1",
    )

    assert [row["source_id"] for row in result["appointments"]] == [
        "appointment-shared"
    ]
    assert {
        row["source_id"]: row["version_disposition"]
        for row in result["earlier_appointment_versions"]
    } == {
        "appointment-prior-only": "EARLIER_PRIOR_ONLY",
        "appointment-shared": "EARLIER_CHANGED_VERSION",
    }
    assert result["held_earlier_appointment_versions"] == []
    assert all(
        row["source_cutoff"] == "2026-08-03T00:00:00Z"
        and row["active_source_manifest_sha256"]
        == result["source_manifest_sha256"]
        and row["original_source_manifest_sha256"] == "a" * 64
        for row in result["earlier_appointment_versions"]
    )


def test_service_earlier_visits_require_schedule_and_match_one_version(tmp_path: Path) -> None:
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
        search_historical_jobs,
    )

    root = _source(tmp_path)
    _earlier_appointment_index(root)
    scope = {"expected_company_id": "company-1", "expected_branch_id": "branch-1"}

    def search(term, scheduling=True):
        return search_historical_jobs(root, term=term, scheduling=scheduling, page=1, **scope)["items"]

    for scheduling in (True, False):
        result = project_service_history(
            root, source_customer_id="customer-1", scheduling=scheduling, attachment_root=None, **scope,
        )
        job = result["jobs"][0]
        if scheduling:
            assert [row["source_id"] for row in job["appointments"]] == ["appointment-shared"]
            visits = {row["source_id"]: row for row in job["earlier_appointments"]}
            assert visits["appointment-prior-only"]["prior_only"]
            assert not visits["appointment-shared"]["prior_only"]
            assert visits["appointment-shared"]["start"] == "2026-08-02T10:00:00Z"
        else:
            assert "earlier_appointments" not in job and "appointments" not in job

    assert not search("appointment-prior-only", False)
    assert not search("appointment-shared 2026-08-02", False)
    assert not search("appointment-prior-only 2026-08-02")
    assert not search("appointment-shared 2026-08-01")
    for term, key in [("appointment-prior-only", "appointment-prior-only"),
                      ("appointment-shared 2026-08-02", "appointment-shared")]:
        (hit,) = search(term)
        assert hit["earlier_visit_id"] == key and hit["earlier_cutoff"] == visits[key]["cutoff"]
        assert hit["scheduled_date"] == visits[key]["start"][:10] and hit["completed_date"] is None
    (current,) = search("appointment-shared")
    assert "earlier_cutoff" not in current and "earlier_visit_id" not in current


def test_earlier_appointment_uses_its_own_job_zone_in_both_histories_and_search(tmp_path):
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
        search_historical_jobs,
    )

    root = _source(tmp_path)
    path = root / "raw/jobs/page-0001.json"
    jobs = json.loads(path.read_bytes())
    job = jobs["jobs"][0]
    job["schedule"] = {"time_zone": "America/New_York", "scheduled_start": "2026-09-02T12:00:00Z"}
    path.write_text(json.dumps(jobs))
    _earlier_appointment_index(root)
    _earlier_job_index(root, snapshot={**job, "schedule": {"time_zone": "Pacific/Pago_Pago"}}, original="a" * 64)
    scope = {"expected_company_id": "company-1", "expected_branch_id": "branch-1"}
    full = project_customer_source_history(root, source_customer_id="customer-1")
    assert full["appointments"][0]["service_start"] == "2026-10-03T12:00:00-04:00"
    earlier = next(row for row in full["earlier_appointment_versions"] if row["source_id"] == "appointment-prior-only")
    assert earlier["scheduled_start"] == "2026-08-01T10:00:00Z"
    assert earlier["service_start"] == "2026-07-31T23:00:00-11:00"
    assert earlier["service_end"] == "2026-08-01T00:00:00-11:00"
    service = project_service_history(root, source_customer_id="customer-1", scheduling=True, attachment_root=None, **scope)
    visits = service["jobs"][0]["earlier_appointments"]
    assert next(v for v in visits if v["source_id"] == "appointment-prior-only")["start"] == earlier["service_start"]
    for day, expected in [("2026-09-02", False), ("2026-10-03", True)]:
        hits = search_historical_jobs(root, term=f"appointment-shared {day}", page=1, scheduling=True, **scope)
        assert bool(hits["items"]) is expected
    term = "appointment-prior-only 2026-07-31"
    (hit,) = search_historical_jobs(root, term=term, page=1, scheduling=True, **scope)["items"]
    assert hit["scheduled_date"] == "2026-07-31" and hit["earlier_visit_id"] == "appointment-prior-only"
    assert not search_historical_jobs(root, term=term, page=1, scheduling=False, **scope)["items"]


def test_holds_earlier_appointment_versions_when_customer_parent_moved(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    _earlier_appointment_index(root)
    jobs = root / "raw" / "jobs" / "page-0001.json"
    value = json.loads(jobs.read_text())
    value["jobs"][0]["customer"]["id"] = "customer-other"
    jobs.write_text(json.dumps(value))
    _seal_collection_pages(
        root, acquisition_completed_at="2026-10-03T00:00:00Z"
    )

    result = project_customer_source_history(
        root,
        source_customer_id="customer-1",
        expected_company_id="company-1",
    )

    assert result["earlier_appointment_versions"] == []
    assert {
        row["source_id"] for row in result["held_earlier_appointment_versions"]
    } == {"appointment-prior-only", "appointment-shared"}
    assert all(
        row["disposition"] == "HELD_CUSTOMER_PARENT_CHANGED"
        and row["current_source_customer_id"] == "customer-other"
        and "scheduled_start" not in row
        for row in result["held_earlier_appointment_versions"]
    )


def test_holds_same_appointment_identity_when_job_parent_changed(
    tmp_path: Path,
) -> None:
    root = _source(tmp_path)
    _earlier_appointment_index(root)
    current_response = root / "raw" / "appointments" / "job-job-other.json"
    current_response.write_text(
        json.dumps(
            {
                "appointments": [
                    {
                        "id": "appointment-shared",
                        "job_id": "job-other",
                        "start_time": "2026-08-02T10:00:00Z",
                        "end_time": "2026-08-02T11:00:00Z",
                    }
                ]
            }
        )
    )
    current_manifest_path = root / "current-source-manifest.json"
    current_manifest = json.loads(current_manifest_path.read_text())
    current_manifest["families"]["appointments"]["results"] = [
        {
            "job_id": "job-other",
            "status": 200,
            "count": 1,
            "file": str(current_response),
            "sha256": hashlib.sha256(current_response.read_bytes()).hexdigest(),
        }
    ]
    current_manifest_path.write_text(json.dumps(current_manifest))
    package_path = root / "acquisition-package-manifest.json"
    package = json.loads(package_path.read_text())
    package["current_source_manifest_sha256"] = hashlib.sha256(
        current_manifest_path.read_bytes()
    ).hexdigest()
    package_path.write_text(json.dumps(package))

    result = project_customer_source_history(
        root,
        source_customer_id="customer-1",
        expected_company_id="company-1",
    )

    changed = next(
        row
        for row in result["held_earlier_appointment_versions"]
        if row["source_id"] == "appointment-shared"
    )
    assert changed["disposition"] == "HELD_JOB_PARENT_CHANGED"
    assert changed["source_job_id"] == "job-1"
    assert changed["current_source_job_id"] == "job-other"


@pytest.mark.parametrize(
    ("mutation", "error"),
    [
        ("response_digest", "earlier_appointment_snapshot_digest_mismatch"),
        ("future_cutoff", "earlier_appointment_snapshot_cutoff_invalid"),
        ("missing_branch", "earlier_appointment_snapshot_index_invalid"),
        ("wrong_customer", "earlier_appointment_snapshot_identity_invalid"),
    ],
)
def test_rejects_unbound_earlier_appointment_evidence(
    tmp_path: Path, mutation: str, error: str
) -> None:
    root = _source(tmp_path)
    index_path, source_manifest_path, response_path = _earlier_appointment_index(root)
    index = json.loads(index_path.read_text())
    if mutation == "response_digest":
        response = json.loads(response_path.read_text())
        response["appointments"][0]["start_time"] = "2020-01-01T00:00:00Z"
        response_path.write_text(json.dumps(response))
    elif mutation == "future_cutoff":
        index["earlier_acquisition_cutoff"] = "2026-11-03T00:00:00Z"
        source = json.loads(source_manifest_path.read_text())
        source["acquisition_cutoff"] = index["earlier_acquisition_cutoff"]
        source_manifest_path.write_text(json.dumps(source))
        index["earlier_source_manifest_sha256"] = hashlib.sha256(
            source_manifest_path.read_bytes()
        ).hexdigest()
    elif mutation == "missing_branch":
        index.pop("branch_id")
    else:
        response = json.loads(response_path.read_text())
        response["appointments"][0]["customer_id"] = "customer-other"
        response_path.write_text(json.dumps(response))
        digest = hashlib.sha256(response_path.read_bytes()).hexdigest()
        index["entries"][0]["response_sha256"] = digest
        source = json.loads(source_manifest_path.read_text())
        source["responses"][0]["response_sha256"] = digest
        source_manifest_path.write_text(json.dumps(source))
        index["earlier_source_manifest_sha256"] = hashlib.sha256(
            source_manifest_path.read_bytes()
        ).hexdigest()
    index_path.write_text(json.dumps(index))
    package = root / "acquisition-package-manifest.json"
    value = json.loads(package.read_text())
    value["earlier_appointment_snapshot_index_sha256"] = hashlib.sha256(
        index_path.read_bytes()
    ).hexdigest()
    package.write_text(json.dumps(value))

    with pytest.raises(HcpCustomerSourceHistoryError, match=error):
        project_customer_source_history(
            root,
            source_customer_id="customer-1",
            expected_company_id="company-1",
        )


def test_custody_reads_only_requested_bodies(tmp_path: Path, monkeypatch) -> None:
    root = _source(tmp_path / "source")
    for family in ("customers", "jobs"):
        page = root / "raw" / family / "page-0001.json"
        data = json.loads(page.read_text())
        other = {"id": "customer-2"}
        data[family].append(other if family == "customers" else {"id": "job-2", "customer": other})
        page.write_text(json.dumps(data))
    _seal_collection_pages(root)
    _bind_company(root)
    custody = tmp_path / "custody"
    custody.mkdir()
    rows = []
    for i, parent in enumerate((1, 1, 2)):
        artifact = f"{i}.bin"
        body = bytes([i])
        (custody / artifact).write_bytes(body)
        rows.append({
            "source_id": f"attachment-{i}", "job_id": f"job-{parent}",
            "customer_id": f"customer-{parent}", "artifact": artifact,
            "status": "RECOVERED", "size_bytes": len(body),
            "content_sha256": hashlib.sha256(body).hexdigest(),
        })
    manifest = _sealed_custody_manifest(rows, company_id="company-1")
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))
    opened = []
    original = Path.open

    def track(path, *args, **kwargs):
        if path.parent == custody and path.suffix == ".bin":
            opened.append(path.name)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    history = project_customer_source_history(
        root, source_customer_id="customer-1", attachment_root=custody,
        expected_company_id="company-1",
    )
    assert len(history["jobs"][0]["attachments"]) == 2
    assert sorted(opened) == ["0.bin", "1.bin"]
    opened.clear()
    assert verified_source_attachment(
        root, custody, attachment_id="attachment-1", expected_company_id="company-1",
    ) is not None
    assert opened == ["1.bin"]
    opened.clear()
    assert verified_source_attachment(
        root, custody, attachment_id="unknown", expected_company_id="company-1",
    ) is None
    assert not opened

    def unreadable(path, *args, **kwargs):
        if path == custody / "0.bin":
            raise PermissionError("quarantined")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", unreadable)
    partial = project_customer_source_history(
        root, source_customer_id="customer-1", attachment_root=custody,
        expected_company_id="company-1", allow_unavailable_media=True,
    )
    visible = {row["source_id"]: row for row in partial["jobs"][0]["attachments"]}
    assert visible["attachment-0"]["view_url"] is None
    assert visible["attachment-0"]["conflict_reason"] == "attachment_custody_unavailable"
    assert visible["attachment-1"]["body_available"] is True
    assert "attachment-2" not in visible
    with pytest.raises(PermissionError):
        verified_source_attachment(
            root, custody, attachment_id="attachment-0", expected_company_id="company-1",
        )


@pytest.mark.parametrize("key", ["branch_id", "provider_company_id"])
@pytest.mark.parametrize("change", ["missing", "different"])
def test_foreign_or_unscoped_custody_fails_before_body_access(
    tmp_path: Path, key: str, change: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.operational_migration import hcp_customer_source_history as history

    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    _bind_company(root)
    path = root / "acquisition-package-manifest.json"
    scope = {"branch_id": "branch-1", "provider_company_id": "provider-1"}
    path.write_text(json.dumps({**json.loads(path.read_bytes()), **scope}))
    custody = tmp_path / "custody"
    custody.mkdir()
    manifest = _sealed_custody_manifest([{
        "source_id": "attachment-1", "job_id": "job-1", "customer_id": "customer-1",
        "artifact": "body.bin", "status": "RECOVERED", "size_bytes": 1,
        "content_sha256": hashlib.sha256(b"x").hexdigest(),
    }], company_id="company-1")
    manifest.pop("digest")
    manifest.update(scope)
    if change == "missing":
        manifest.pop(key)
    else:
        manifest[key] = "other"
    manifest["digest"] = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(history, "verified_attachment_path", lambda *_: pytest.fail("body read"))
    with pytest.raises(HcpCustomerSourceHistoryError, match=key):
        project_customer_source_history(
            root, source_customer_id="customer-1", attachment_root=custody,
            expected_company_id="company-1",
        )
    with pytest.raises(HcpCustomerSourceHistoryError, match=key):
        verified_source_attachment(
            root, custody, attachment_id="attachment-1", expected_company_id="company-1",
        )


@pytest.mark.parametrize("field", ["customer", "address"])
def test_job_detail_cannot_redirect_listed_service_history(tmp_path: Path, field: str) -> None:
    root = _source(tmp_path)
    detail = root / "raw/job-details/job-1.json"
    detail.parent.mkdir()
    detail.write_text(json.dumps({"id": "job-1", field: {"id": "other"}, "description": "unlisted"}))
    result = project_customer_source_history(root, source_customer_id="customer-1")
    assert result["jobs"][0]["source_id"] == "job-1"
    assert result["jobs"][0]["description"] != "unlisted"
    manifest = root / "acquisition-package-manifest.json"
    package = json.loads(manifest.read_bytes())
    package["artifacts"] = [{
        "artifact": detail.relative_to(root).as_posix(),
        "sha256": hashlib.sha256(detail.read_bytes()).hexdigest(),
    }]
    manifest.write_text(json.dumps(package))
    with pytest.raises(HcpCustomerSourceHistoryError, match=f"conflicting_job_{field}_identity"):
        project_customer_source_history(root, source_customer_id="customer-1")
    detail.write_text("{}")
    with pytest.raises(HcpCustomerSourceHistoryError, match="job_detail_custody_mismatch"):
        project_customer_source_history(root, source_customer_id="customer-1")


def test_directory_matches_contact_channels_and_past_job_location(tmp_path: Path) -> None:
    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    data["customers"][0].update(
        company_name="Example Plumbing", customer_number=82716, mobile_number="+1 727-555-0100",
        home_number="(727) 555-0123", work_number="7275550144", internal_field="private",
        first_name="Rick", last_name="Sample", addresses=[{"id": "new", "postal_code": "33123"}],
    )
    path.write_text(json.dumps(data))
    for query in (
        "example plumbing", "82716", "rick sample", "7275550100", "727 555 0123",
        "+1 (727) 555-0144", "123 Main St, Suite 100", "33123", "RICHARD@EXAMPLE.TEST",
    ):
        result = search_customer_source_history(root, query=query, include_job_addresses=True)
        assert [row["source_customer_id"] for row in result["items"]] == ["customer-1"]
        assert result["items"][0]["primary_location"] == "33123"
    for term, fields in (
        ("555 01", ["mobile_number", "home_number", "work_number"]),
        ("+1 (727) 555-0144", ["work_number"]),
        ("RICHARD@", ["email"]),
        ("123 Main", []),
        ("", []),
    ):
        item = search_customer_source_history(root, query=term, include_job_addresses=True)["items"][0]
        assert item.get("matching_channels", []) == fields
        assert "earlier_matching_channels" not in item
        assert "7275550144" not in json.dumps(item)
    assert search_customer_source_history(root, query="0100727")["items"] == []
    contact = project_customer_source_history(root, source_customer_id="customer-1")["historical_contact"]
    assert contact["customer_number"] == "82716"
    assert contact["work_number"] == "7275550144"
    assert "internal_field" not in contact
    assert "notes" not in contact


@pytest.mark.parametrize("mime, disposition", [
    ("text/html", "attachment"), ("image/svg+xml", "attachment"),
    ("image/jpeg", "inline"), ("application/pdf", "inline"),
])
def test_attachment_response_names_exact_body_without_active_inline_content(
    tmp_path: Path, mime: str, disposition: str,
) -> None:
    body = tmp_path / "fixture.bin"
    body.write_bytes(b"file")
    response = _immutable_attachment_response({
        "file_name": "../old/heat pump #2.JPG", "size_bytes": 4, "file_type": mime,
        "content_sha256": hashlib.sha256(b"file").hexdigest(),
    }, body)
    assert response is not None
    assert response.headers["content-disposition"] == (
        f"{disposition}; filename*=UTF-8''heat%20pump%20%232.JPG"
    )
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.media_type == (mime if disposition == "inline" else "application/octet-stream")

    async def consume() -> bytes:
        return b"".join([chunk async for chunk in response.body_iterator])

    assert asyncio.run(consume()) == b"file"


@pytest.mark.parametrize("collection, field", [
    ("payments", "invoice_id"), ("refunds", "customer_id"), ("items", "job_id"),
    ("refunds", "payment_id"),
])
def test_invoice_child_cannot_claim_another_parent(tmp_path: Path, collection: str, field: str) -> None:
    root = _source(tmp_path)
    page = root / "raw/invoices/page-0001.json"
    data = json.loads(page.read_bytes())
    data["invoices"][0][collection][0][field] = "other"
    page.write_text(json.dumps(data))
    with pytest.raises(HcpCustomerSourceHistoryError, match="mismatch"):
        project_customer_source_history(root, source_customer_id="customer-1")


def test_invoice_children_preserve_reference_dates_and_zero_surcharges(tmp_path: Path) -> None:
    root = _source(tmp_path)
    page = root / "raw/invoices/page-0001.json"
    data = json.loads(page.read_bytes())
    invoice = data["invoices"][0]
    invoice["payments"][0].update(
        created_at="2026-01-01", paid_at="2026-01-02", surcharge_fee_amount=0,
    )
    invoice["refunds"][0].update(
        payment_id="payment-1", surcharge_fee_amount=12, tip_amount=0,
    )
    page.write_text(json.dumps(data))
    result = project_customer_source_history(root, source_customer_id="customer-1")
    payment = result["invoices"][0]["payments"][0]
    refund = result["invoices"][0]["refunds"][0]
    assert payment["source_invoice_id"] == refund["source_invoice_id"] == "invoice-1"
    assert payment["source_job_id"] == refund["source_job_id"] == "job-1"
    assert payment["date"] == "2026-01-02"
    assert payment["surcharge_cents"] == refund["tip_cents"] == 0
    assert refund["source_payment_id"] == payment["source_id"]
    assert refund["surcharge_cents"] == 12


def test_attachment_manifest_generation_pin_after_cache(tmp_path, monkeypatch):
    from app.core.config import settings

    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    _bind_company(root)
    custody = tmp_path / "custody"
    custody.mkdir()
    path = custody / "attachment-custody-manifest.json"
    path.write_text(json.dumps(_sealed_custody_manifest([], company_id="company-1")))
    monkeypatch.setattr(
        settings, "hcp_historical_attachment_manifest_sha256",
        hashlib.sha256(path.read_bytes()).hexdigest(),
    )

    def read():
        return verified_source_attachment(
            root, custody, attachment_id="absent", expected_company_id="company-1"
        )

    assert read() is None
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(HcpCustomerSourceHistoryError, match="attachment_generation_mismatch"):
        read()


def test_directory_isolates_conflicts_and_exports_only_hashed_evidence(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from hcp_crm_exceptions import directory_conflicts

    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    data["customers"].extend([
        data["customers"][0],
        {"id": "ambiguous-id", "display_name": "Private One"},
        {"id": "ambiguous-id", "display_name": "Private Two"},
        {"id": "ambiguous-id", "display_name": "Private One"},
    ])
    path.write_text(json.dumps(data))
    _seal_collection_pages(root)
    _bind_company(root)
    result = search_customer_source_history(root, expected_company_id="company-1")
    assert result["held_customer_count"] == 1
    assert "ambiguous-id" not in json.dumps(result)
    assert project_customer_source_history(
        root, source_customer_id="customer-1", expected_company_id="company-1"
    )["counts"]["jobs"] == 1
    with pytest.raises(HcpCustomerSourceHistoryError, match="exact_source_customer_unavailable"):
        project_customer_source_history(root, source_customer_id="ambiguous-id", expected_company_id="company-1")
    packet = directory_conflicts(root, "company-1")
    assert packet["counts"] == {"CONFLICTING_CUSTOMER_PAYLOAD": 1}
    case, = packet["cases"]
    assert not case["blocks_ordinary_crm"] and case["authority"] == "REVIEW_ONLY"
    assert len({item["digest"] for item in case["evidence"]}) == 2
    assert "Private" not in json.dumps(packet) and "ambiguous-id" not in json.dumps(packet)
    with pytest.raises(HcpCustomerSourceHistoryError, match="company_mismatch"):
        directory_conflicts(root, "company-2")


def test_directory_disambiguates_matching_locations_with_permission(tmp_path: Path) -> None:
    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    data["customers"][0].update(
        display_name="José", customer_number=123, addresses=[
            {"street": "Other"}, {"street": "Café Lane", "address": "Café Lane", "zip": 31002},
        ],
    )
    path.write_text(json.dumps(data))
    assert search_customer_source_history(root, query="Jose")["items"][0]["customer_number"] == "123"
    assert search_customer_source_history(root, query="Cafe Lane")["items"][0]["matching_locations"] == [
        {"kind": "customer", "label": "Café Lane, 31002"}
    ]
    assert search_customer_source_history(root, query="123 Main")["items"] == []
    item = search_customer_source_history(root, query="123 Main", include_job_addresses=True)["items"][0]
    assert item["primary_location"] == "Other"
    assert item["matching_locations"] == [
        {"kind": "job", "label": "123 Main St, Suite 100, Clearwater, FL, 33755"}
    ]


def test_conflicted_customer_cannot_open_a_previously_known_attachment(tmp_path: Path) -> None:
    root = _source(tmp_path / "source")
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    data["customers"].append({"id": "customer-1", "display_name": "Conflicting name"})
    path.write_text(json.dumps(data))
    _seal_collection_pages(root)
    _bind_company(root)
    custody = tmp_path / "custody"
    custody.mkdir()
    body = b"verified"
    (custody / "body.bin").write_bytes(body)
    manifest = _sealed_custody_manifest([{
        "source_id": "attachment-1", "job_id": "job-1", "customer_id": "customer-1",
        "artifact": "body.bin", "status": "RECOVERED", "size_bytes": len(body),
        "content_sha256": hashlib.sha256(body).hexdigest(),
    }], company_id="company-1")
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))
    assert verified_source_attachment(
        root, custody, attachment_id="attachment-1", expected_company_id="company-1"
    ) is None


def test_differing_embedded_snapshots_do_not_choose_a_customer_by_file_order(tmp_path: Path) -> None:
    root = _source(tmp_path)
    details = root / "raw/job-details"
    details.mkdir()
    manifest_path = root / "acquisition-package-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["artifacts"] = []
    for job, name in [("job-other", "First"), ("second-job", "Second")]:
        path = details / f"{job}.json"
        path.write_text(json.dumps({"id": job, "customer": {"id": "customer-other", "first_name": name}}))
        manifest["artifacts"].append({
            "artifact": path.relative_to(root).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        })
    manifest_path.write_text(json.dumps(manifest))
    result = search_customer_source_history(root)
    assert result["held_customer_count"] == 1
    assert "customer-other" not in json.dumps(result)
    assert search_customer_source_history(root, query="Richard")["match_count"] == 1


def test_invalid_media_parent_does_not_hide_verified_siblings(tmp_path: Path) -> None:
    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    _bind_company(root)
    custody = tmp_path / "custody"
    custody.mkdir()
    body = b"verified"
    (custody / "body.bin").write_bytes(body)
    record = {
        "job_id": "job-1", "artifact": "body.bin", "customer_id": "customer-1",
        "status": "RECOVERED", "size_bytes": len(body),
        "content_sha256": hashlib.sha256(body).hexdigest(),
    }
    manifest = _sealed_custody_manifest([
        {**record, "source_id": "broken", "job_id": ["job-1"]},
        {**record, "source_id": "unsafe/path"},
        {**record, "source_id": "doc #1?%", "file_name": {"bad": True}, "file_type": [1]},
    ], company_id="company-1", conflicts=[{"attachment_id": "held", "job_id": {}}])
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))
    history = project_customer_source_history(
        root, source_customer_id="customer-1", attachment_root=custody,
        expected_company_id="company-1", allow_unavailable_media=True,
    )
    assert not history.get("attachment_index_unavailable")
    files = {row["source_id"]: row for row in history["jobs"][0]["attachments"]}
    assert set(files) == {None, "doc #1?%"}
    assert "unsafe/path" not in json.dumps(history)
    assert not files[None]["body_available"]
    good = files["doc #1?%"]
    assert good["view_url"].endswith("/doc%20%231%3F%25")
    assert good["file_name"] is None and good["file_type"] is None
    for identity in ("unsafe/path", "broken", "held", "doc #1?%"):
        result = verified_source_attachment(
            root, custody, attachment_id=identity, expected_company_id="company-1",
        )
        if identity == "doc #1?%":
            assert result is not None and result[1].read_bytes() == body
        else:
            assert result is None


def test_private_attachment_conflicts_verify_pins_and_omit_identifiers(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from hcp_crm_exceptions import attachment_conflicts

    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    _bind_company(root)
    custody = tmp_path / "custody"
    custody.mkdir()
    body = b"private attachment"
    (custody / "private.bin").write_bytes(body)
    record = {
        "job_id": "job-1", "artifact": "private.bin", "customer_id": "customer-1",
        "status": "RECOVERED", "size_bytes": len(body), "file_name": "private.pdf",
        "content_sha256": hashlib.sha256(body).hexdigest(),
    }
    manifest = _sealed_custody_manifest([
        {**record, "source_id": "private-good"},
        {**record, "source_id": "private-broken", "job_id": {}},
        {**record, "source_id": "private-missing", "artifact": "missing.bin"},
        {**record, "source_id": "private-held", "status": "UNAVAILABLE", "unavailable_reason": "private"},
        {**record, "source_id": "private-wrong", "customer_id": "other"},
        {**record, "source_id": None},
    ], company_id="company-1")
    path = custody / "attachment-custody-manifest.json"
    path.write_text(json.dumps(manifest))
    pin = hashlib.sha256(path.read_bytes()).hexdigest()
    packet = attachment_conflicts(root, "company-1", custody, pin)
    assert packet == attachment_conflicts(root, "company-1", custody, pin)
    assert packet["counts"] == {
        "ATTACHMENT_SOURCE_RELATIONSHIP_UNAVAILABLE": 1, "ATTACHMENT_BODY_UNVERIFIED": 1,
        "ATTACHMENT_HELD": 1, "ATTACHMENT_CUSTOMER_MISMATCH": 1, "ATTACHMENT_ID_MISSING": 1,
    }
    assert all(
        row["authority"] == "REVIEW_ONLY" and not row["blocks_ordinary_crm"]
        for row in packet["cases"]
    )
    assert "private" not in json.dumps(packet)
    assert hashlib.sha256(b"private-good").hexdigest() not in json.dumps(packet)
    with pytest.raises(HcpCustomerSourceHistoryError, match="attachment_generation_mismatch"):
        attachment_conflicts(root, "company-1", custody, "a" * 64)
    with pytest.raises(HcpCustomerSourceHistoryError, match="company_mismatch"):
        attachment_conflicts(root, "company-2", custody, pin)
    path.unlink()
    with pytest.raises(HcpCustomerSourceHistoryError, match="attachment_custody_manifest_missing"):
        attachment_conflicts(root, "company-1", custody, pin)


def test_file_directory_checks_only_selected_body(tmp_path: Path, monkeypatch) -> None:
    from app.operational_migration import hcp_customer_source_history as source

    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    _bind_company(root)
    path = root / "acquisition-package-manifest.json"
    if not path.exists():
        path = root / "current-source-manifest.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "branch_id":"branch-1"}))
    custody = tmp_path / "custody"
    custody.mkdir()
    body = b"permit"
    (custody / "body.bin").write_bytes(body)
    record = {
        "job_id": "job-1", "artifact": "body.bin", "customer_id": "customer-1",
        "status": "RECOVERED", "size_bytes": len(body), "file_name":"folder/Pérmit.pdf",
        "content_sha256": hashlib.sha256(body).hexdigest(),
    }
    manifest = _sealed_custody_manifest([
        {**record, "source_id": "wrong", "customer_id": "customer-2"},
        *[{**record, "source_id": f"doc-{i:02d}"} for i in range(21)],
    ], company_id="company-1")
    manifest["branch_id"] = "branch-1"
    del manifest["digest"]
    manifest["digest"] = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))
    reads = []
    original = source.verified_attachment_path

    def counted(folder, item):
        reads.append(item["source_id"])
        return original(folder, item)

    monkeypatch.setattr(source, "verified_attachment_path", counted)
    def search(**kwargs):
        return source.search_historical_files(root, custody, filename="permit", expected_company_id="company-1",
                                              expected_branch_id="branch-1", **kwargs)
    first = search()
    assert first["has_more"] and len(first["items"]) == 20
    assert "body.bin" not in str(first) and "folder/" not in str(first) and "view_url" not in str(first)
    assert [item["id"] for item in search(page=2)["items"]] == ["doc-20"]
    assert reads == []
    match = search(verify_id="doc-20")["items"][0]
    assert match["attachment"]["body_available"] and match["customer_id"] == "customer-1"
    assert reads == ["doc-20"]
    (custody / "body.bin").write_bytes(b"tamper")
    assert not search(verify_id="doc-20")["items"]
    assert not search(verify_id="wrong")["items"]


def test_service_projection_is_scoped_to_job_fields_and_optional_scheduling(tmp_path: Path) -> None:
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
        search_historical_jobs,
    )

    root = _source(tmp_path / "source")
    path = root / "raw/jobs/page-0001.json"
    jobs = json.loads(path.read_bytes())
    jobs["jobs"][0]["address"]["id"] = "ExactSite"
    jobs["jobs"][0].update(
        job_number="J-17", invoice_number="private-number", total_amount=12345,
        description="Replace valve", notes=[{"content":"Shut off water", "extra":"private"},
                                            {"content":{"private":"invalid"}}],
        schedule={"scheduled_start":"2026-06-01T10:00:00Z", "extra":"private"},
        outstanding_balance=800, original_estimate_id="private-estimate",
    )
    path.write_text(json.dumps(jobs))
    _seal_collection_pages(root)
    path = root / "acquisition-package-manifest.json"
    path.write_text(json.dumps({**json.loads(path.read_bytes()),"company_id":"company","branch_id":"branch"}))

    def project(scheduling=False, branch="branch"):
        return project_service_history(
            root, source_customer_id="customer-1", expected_company_id="company",
            expected_branch_id=branch, scheduling=scheduling, attachment_root=None,
        )

    def lookup(term, branch="branch", page=1):
        return search_historical_jobs(
            root, expected_company_id="company", expected_branch_id=branch,
            term=term, page=page,
        )

    criteria = {"expected_company_id": "company", "expected_branch_id": "branch", "term": "", "page": 1}
    (exact,) = search_historical_jobs(root, location_id="ExactSite", **criteria)["items"]
    assert exact["id"] == "job-1" and exact["source_location_id"] == "ExactSite"
    for different in ({"location_id": "exactsite"}, {"location_id": "Exact"}, {"missing_location_id": True}):
        assert "job-1" not in {row["id"] for row in search_historical_jobs(root, **different, **criteria)["items"]}
    for address in ("123 Main Clearwater", "Suite 100", "Main 33755"):
        match = search_historical_jobs(
            root, expected_company_id="company", expected_branch_id="branch", term="valve",
            customer_query="Richard", location_query=address, page=1,
        )
        assert match["items"][0]["id"] == "job-1"
    for address in ("Replace valve", "J-17", "Suite 999"):
        assert not search_historical_jobs(
            root, expected_company_id="company", expected_branch_id="branch", term="",
            location_query=address, page=1,
        )["items"]
    for term in ("j-17", "replace VALVE", "shut off water"):
        hits = lookup(term)
        assert hits["source_manifest_sha256"] == project()["source_manifest_sha256"]
        assert hits["items"][0]["customer_id"] == "customer-1"
        assert "Shut off water" not in json.dumps(hits)
        assert set(hits["items"][0]) == {
            "id", "job_number", "customer_id", "display_name", "service_address", "source_location_id", "completed_date",
        }
        assert not lookup(term, page=2)["items"]
    assert not lookup("private")["items"]
    with pytest.raises(HcpCustomerSourceHistoryError, match="scope_mismatch"):
        lookup("water", branch="other")

    result = project()
    (job,) = result["jobs"]
    assert job["number"] == "J-17" and job["description"] == "Replace valve"
    assert job["address"]["unit"] == "Suite 100" and job["notes"] == ["Shut off water"]
    assert job["deleted_at"] and job["canceled_at"]
    assert result["locations"][0]["street"] == "123 Main St"
    for token in ("invoice", "private", "estimate", "12345", "balance", "payment",
                  "richard@", "job-other", "appointment", "scheduled_start"):
        assert token not in json.dumps(result)
    with_visits = project(True)
    assert with_visits["jobs"][0]["scheduled_start"] == "2026-06-01T10:00:00Z"
    assert "private" not in json.dumps(with_visits)
    with pytest.raises(HcpCustomerSourceHistoryError, match="scope_mismatch"):
        project(branch="other")


@pytest.mark.parametrize("kind", ["customer", "address", "listing", "detail", "missing", "unowned", "null_owner"])
def test_job_conflict_isolated_from_other_reads_and_exported(
    tmp_path: Path, monkeypatch, kind: str
) -> None:
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
        search_historical_files,
    )

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from hcp_crm_exceptions import directory_conflicts

    root = _source(tmp_path / "source")
    jobs = root / "raw/jobs/page-0001.json"
    page = json.loads(jobs.read_bytes())
    contested = {
        "id": "contested", "description": "Private field work",
        "customer": {"id": "customer-1"}, "address": {"id": "site", "street": "Private street"},
    }
    page["jobs"].append(contested if kind != "missing" else {**contested, "id": ""})
    artifacts = []

    def seal(name, value):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))
        artifacts.append({"artifact": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})

    if kind == "unowned":
        del contested["customer"]
    elif kind == "null_owner":
        contested["customer"] = None
    elif kind == "listing":
        page["jobs"].append({**contested, "customer": {"id": "other"}})
    elif kind == "detail":
        seal("raw/job-details/first.json", contested)
        seal("raw/job-details/second.json", {**contested, "description": "Private alternative"})
    elif kind != "missing":
        seal("raw/job-details/detail.json", {**contested, kind: {"id": "other", "display_name": "Private"}})
    if kind != "missing":
        seal("raw/appointments/job-contested.json", {"appointments": [{"id": "Private visit"}]})
    seal("raw/appointments/job-job-1.json", {"appointments": [{"id": "visit-good"}]})
    jobs.write_text(json.dumps(page))
    _seal_collection_pages(root)
    package = root / "acquisition-package-manifest.json"
    package.write_text(json.dumps({
        **json.loads(package.read_bytes()), "artifacts": artifacts, "company_id": "company-1",
        "branch_id": "branch",
    }))
    custody = tmp_path / "custody"
    custody.mkdir()
    body = b"permit"
    (custody / "body.bin").write_bytes(body)
    manifest = _sealed_custody_manifest([
        {"source_id": name, "job_id": job, "customer_id": "customer-1", "status": "RECOVERED",
         "size_bytes": len(body), "content_sha256": hashlib.sha256(body).hexdigest(),
         "file_name": name + ".pdf", "artifact": "body.bin"}
        for name, job in (("held", "contested"), ("good", "job-1"))
    ], company_id="company-1")
    manifest["branch_id"] = "branch"
    del manifest["digest"]
    manifest["digest"] = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))
    scope = {"expected_company_id": "company-1"}
    owner = {"source_customer_id": "customer-1", "attachment_root": custody}
    with pytest.raises(HcpCustomerSourceHistoryError, match="missing_job_identity|missing_job_customer_identity|conflicting_job"):
        project_customer_source_history(root, **owner, **scope)
    result = project_customer_source_history(root, **owner, **scope, isolate_record_conflicts=True)
    service = project_service_history(root, **owner, **scope, expected_branch_id="branch", scheduling=True)
    for view in (result, service):
        assert view.get("held_job_count", 0) == (0 if kind in ("unowned", "null_owner") else 1)
        assert [job["source_id"] for job in view["jobs"]] == ["job-1"]
        assert "Private" not in json.dumps(view) and "contested" not in json.dumps(view)
        assert "visit-good" in json.dumps(view)
    assert search_customer_source_history(root, query="Richard", **scope)["match_count"] == 1
    assert not search_customer_source_history(root, query="Private", include_job_addresses=True, **scope)["items"]
    matches = search_historical_files(root, custody, filename=".pdf", expected_branch_id="branch", **scope)
    assert [row["id"] for row in matches["items"]] == ["good"]
    assert verified_source_attachment(root, custody, attachment_id="held", **scope) is None
    assert verified_source_attachment(root, custody, attachment_id="good", **scope) is not None
    packet = directory_conflicts(root, "company-1")
    assert packet == directory_conflicts(root, "company-1")
    (case,) = packet["cases"]
    assert case["reason"] == {
        "listing": "CONFLICTING_JOB_IDENTITY", "detail": "CONFLICTING_JOB_DETAIL_IDENTITY",
        "customer": "CONFLICTING_JOB_CUSTOMER_IDENTITY", "address": "CONFLICTING_JOB_ADDRESS_IDENTITY",
        "missing": "MISSING_JOB_IDENTITY",
        "unowned": "MISSING_JOB_CUSTOMER_IDENTITY", "null_owner": "MISSING_JOB_CUSTOMER_IDENTITY",
    }[kind]
    assert not case["blocks_ordinary_crm"] and case["authority"] == "REVIEW_ONLY"
    assert len(case["evidence"]) == (1 if kind in ("missing", "unowned", "null_owner") else 2)
    assert not any(token in json.dumps(packet) for token in ("Private", "contested", "customer-1"))


def test_conflicting_appointments_hold_only_uncertain_visits(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from hcp_crm_exceptions import directory_conflicts

    root = _source(tmp_path)
    _seal_collection_pages(root)
    package = root / "acquisition-package-manifest.json"
    folder = root / "raw/appointments"
    folder.mkdir()
    artifacts = []
    for job, appointments in (
        ("job-1", [
            {"id": "private-shared", "start_time": "Private date"},
            {"id": "wrong-parent", "job_id": "job-other"},
            {"id": "wrong-customer", "customer_id": "private-owner"},
            {"start_time": "Private date"},
            {"id": "safe", "job_id": "job-1"},
            {"id": "safe", "job_id": "job-1"},
        ]),
        ("job-other", [{"id": "private-shared", "start_time": "Private date"}]),
    ):
        path = folder / f"job-{job}.json"
        path.write_text(json.dumps({"appointments": appointments}))
        artifacts.append({"artifact": path.relative_to(root).as_posix(),
                          "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    package.write_text(json.dumps({
        **json.loads(package.read_bytes()), "company_id":"company", "artifacts":artifacts,
    }))
    with pytest.raises(HcpCustomerSourceHistoryError, match="missing_appointment_identity"):
        project_customer_source_history(root, source_customer_id="customer-1", expected_company_id="company")
    view = project_customer_source_history(
        root, source_customer_id="customer-1", expected_company_id="company", isolate_record_conflicts=True,
    )
    assert [visit["source_id"] for visit in view["appointments"]] == ["safe"]
    assert view["jobs"][0]["appointment_retrieval"]["disposition"] == "HELD_INVALID_EVIDENCE"
    other = project_customer_source_history(
        root, source_customer_id="customer-other", expected_company_id="company", isolate_record_conflicts=True,
    )
    assert other["appointments"] == []
    packet = directory_conflicts(root, "company")
    assert packet["counts"] == {
        "CONFLICTING_APPOINTMENT_IDENTITY": 1, "CONFLICTING_APPOINTMENT_PARENT": 2,
        "MISSING_APPOINTMENT_IDENTITY": 1,
    }
    assert all(not case["blocks_ordinary_crm"] for case in packet["cases"])
    for value in (view, other, packet):
        assert "private" not in json.dumps(value).lower()
    # A damaged artifact is a custody failure, not a row-level discrepancy.
    jobs = root / "raw/jobs/page-0001.json"
    jobs.write_bytes(jobs.read_bytes() + b" ")
    with pytest.raises(HcpCustomerSourceHistoryError, match="source_page_digest_mismatch"):
        directory_conflicts(root, "company")


def test_estimate_conflicts_do_not_block_service_or_job_search(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
        search_historical_jobs,
    )
    from hcp_crm_exceptions import directory_conflicts

    root = _source(tmp_path)
    path = root / "raw/estimates/page-0001.json"
    page = json.loads(path.read_bytes())
    original = page["estimates"][0]
    page["estimates"].extend([
        original, {**original, "id": "disputed", "estimate_number": "Private"},
        {"id": "disputed", "customer": {"id": "customer-other"}},
        {"customer": original["customer"]},
        {"id": "missing-parent", "customer": "Private"},
        {"id": "bad-site", "customer": original["customer"], "address": "Private"},
        {"id": "bad-note", "customer": original["customer"], "options": [{"notes": 42}]},
    ])
    path.write_text(json.dumps(page))
    _seal_collection_pages(root)
    path = root / "acquisition-package-manifest.json"
    path.write_text(json.dumps({
        **json.loads(path.read_bytes()), "company_id": "company", "branch_id": "branch",
    }))
    owner = {"source_customer_id": "customer-1", "expected_company_id": "company"}
    with pytest.raises(HcpCustomerSourceHistoryError, match="conflicting_estimate_identity"):
        project_customer_source_history(root, **owner)
    view = project_customer_source_history(root, **owner, isolate_record_conflicts=True)
    assert view["held_estimate_count"] == 4
    assert [row["source_id"] for row in view["estimates"]] == ["estimate-1"]
    assert "Private" not in json.dumps(view)
    service = project_service_history(
        root, **owner, expected_branch_id="branch", scheduling=False, attachment_root=None,
    )
    assert "held_estimate_count" not in service
    assert [row["source_id"] for row in service["jobs"]] == ["job-1"]
    assert search_historical_jobs(
        root, expected_company_id="company", expected_branch_id="branch", term="job-1", page=1,
    )["items"][0]["customer_id"] == "customer-1"
    packet = directory_conflicts(root, "company")
    assert packet["counts"] == {
        "CONFLICTING_ESTIMATE_IDENTITY": 1, "MISSING_ESTIMATE_IDENTITY": 1,
        "MISSING_ESTIMATE_CUSTOMER_IDENTITY": 1, "INVALID_ESTIMATE_ADDRESS": 1,
        "INVALID_ESTIMATE_OPTION_NOTES": 1,
    }
    assert all(token not in json.dumps(packet) for token in ("Private", "disputed", "customer-1"))


def test_disputed_estimate_never_revives_prior_claim(tmp_path, monkeypatch):
    from app.operational_migration import hcp_customer_source_history as history

    row = {"id": "disputed", "customer": {"id": "owner"}, "company_id": "provider"}
    active = {"provider_company_id": "provider"}
    pin = history._row_digest(row)
    key = hashlib.sha256(b"id:disputed").hexdigest()
    held = {key: ({"digest": pin},)}
    entry = {"row": row, "current_sha256": pin}
    monkeypatch.setattr(history, "_earlier_index", lambda *_: ({"entries": [entry]}, {}))
    assert history._earlier_estimate_versions(tmp_path, active, [], held) == {}
    entry["current_sha256"] = "0" * 64
    with pytest.raises(HcpCustomerSourceHistoryError, match="earlier_estimate_membership_mismatch"):
        history._earlier_estimate_versions(tmp_path, active, [], held)


def test_imported_notes_hold_disputed_customers_and_require_exact_selection(tmp_path):
    from app.operational_migration.hcp_customer_source_history import (
        search_historical_customer_notes,
    )

    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    data["customers"].extend([
        {"id": "ambiguous", "notes": "entry private"},
        {"id": "ambiguous", "notes": "entry disputed"},
        {"id": "invalid", "notes": ["entry malformed"]},
        *({"id": f"person-{i:02}", "notes": f"Entry gate {i}"} for i in range(21)),
    ])
    path.write_text(json.dumps(data))
    _seal_collection_pages(root)
    path = root / "acquisition-package-manifest.json"
    path.write_text(json.dumps({
        **json.loads(path.read_bytes()), "company_id": "company", "branch_id": "branch",
    }))

    def lookup(page, branch="branch", **kwargs):
        return search_historical_customer_notes(
            root, expected_company_id="company", expected_branch_id=branch,
            term="entry", page=page, **kwargs,
        )

    first, last = lookup(1), lookup(2)
    assert first["has_more"] and not last["has_more"]
    assert len(first["items"]) == 20 and len(last["items"]) == 1
    assert "Entry" not in json.dumps([first, last])
    selected = {"selected": "person-20", "expected_pin": last["source_manifest_sha256"]}
    assert lookup(2, **selected)["items"][0]["content"] == "Entry gate 20"
    with pytest.raises(HcpCustomerSourceHistoryError, match="selected_note_unavailable"):
        lookup(1, **selected)
    with pytest.raises(HcpCustomerSourceHistoryError, match="note_search_scope_mismatch"):
        lookup(2, branch="other", **selected)


@pytest.mark.parametrize("location_id", ["location-1", None, " malformed "])
def test_imported_file_discovery_without_names(tmp_path, monkeypatch, location_id):
    from app.operational_migration import hcp_customer_source_history as source

    root = _source(tmp_path / "source")
    path = root / "raw/jobs/page-0001.json"
    jobs = json.loads(path.read_bytes())
    jobs["jobs"][0]["address"]["id"] = location_id
    jobs["jobs"][0].update(job_number=91827, invoice_number="private-number")
    path.write_text(json.dumps(jobs))
    _seal_collection_pages(root)
    path = root / "acquisition-package-manifest.json"
    path.write_text(json.dumps({
        **json.loads(path.read_bytes()), "company_id": "company", "branch_id": "branch",
    }))
    custody = tmp_path / "custody"
    custody.mkdir()
    payload = b"test"
    (custody / "private.bin").write_bytes(payload)
    manifest = _sealed_custody_manifest([
        {
            "source_id": key, "job_id": "job-1", "customer_id": "customer-1",
            "content_sha256": hashlib.sha256(payload).hexdigest(), "artifact": "private.bin",
            "status": "RECOVERED", "size_bytes": len(payload), "file_name": name, "file_type": media,
        }
        for key, name, media in [
            ("scan", None, "APPLICATION/PDF; version=1.5"),
            ("photo", "private/", "image/png"),
            ("letter", "private/plan.PDF", None),
            ("other", "plan.pdf", "text/plain"),
            ("heif", "house.HEIF", "application/octet-stream"),
            ("unknown", None, None),
        ]
    ], company_id="company")
    manifest["branch_id"] = "branch"
    del manifest["digest"]
    manifest["digest"] = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))
    reads = []
    original = source.verified_attachment_path

    def verify(folder, item):
        reads.append(item["source_id"])
        return original(folder, item)

    monkeypatch.setattr(source, "verified_attachment_path", verify)

    def search(term="", category=None, verify_id=None, location="", **scope):
        return source.search_historical_files(
            root, custody, filename=term, category=category, verify_id=verify_id, location=location, **scope,
            expected_company_id="company", expected_branch_id="branch",
        )["items"]

    assert {item["id"] for item in search(category="photos")} == {"photo", "heif"}
    assert {item["id"] for item in search(category="documents")} == {"scan", "letter"}
    assert {item["id"] for item in search(category="other")} == {"unknown", "other"}
    assert search("letter")[0]["filename"] == "plan.PDF"
    assert len(search(location="123 Main Clearwater")) == 6
    assert len(search(location="123 Main Street")) == 6
    assert not search(location="23 Main St")
    for customer in ("Richard", "customer-1", "richard@example.test"):
        assert len(search(customer_query=customer)) == 6
    assert not search("plan", customer_query="123 Main", verify_id="letter")
    assert not reads
    (plan,) = search("plan", category="documents", location="Suite 100")
    assert plan["matching_locations"] == ["123 Main St, Suite 100, Clearwater, FL, 33755"]
    assert plan["job_address"] == plan["matching_locations"][0]
    (job_hit,) = source.search_historical_jobs(
        root, term="job-1", page=1, expected_company_id="company", expected_branch_id="branch",
        location_query="123 Main Street",
    )["items"]
    assert job_hit["source_location_id"] == plan["source_location_id"]
    present = location_id == "location-1"
    assert plan["source_location_id"] == ("location-1" if present else None)
    selected = {"location_id": "location-1"} if present else {"missing_location_id": True}
    excluded = {"missing_location_id": True} if present else {"location_id": "location-1"}
    assert len(search(**selected)) == 6
    assert search("plan", category="documents", location="Suite 100", **selected) == [plan]
    assert not search(**excluded)
    assert not search(location_id="location")
    assert not search(location_id="LOCATION-1")
    for bad in ({"location_id": " "}, {"location_id": "location-1", "missing_location_id": True}):
        with pytest.raises(HcpCustomerSourceHistoryError, match="invalid_file_search"):
            search(**bad)
    assert not search(category="photos", location="Unknown Road")
    with pytest.raises(HcpCustomerSourceHistoryError, match="invalid_file_search"):
        search(location=",,,")
    assert not search("private")
    rows = search("91827")
    assert search("#91827") == rows and not search("#")
    assert len(rows) == 6 and all(item["job_number"] == "91827" for item in rows)
    assert "private" not in json.dumps(rows) and "view_url" not in json.dumps(rows)
    assert reads == []
    assert search(category="photos", verify_id="photo")[0]["attachment"]["file_name"] == "photo"
    assert reads == ["photo"]
    assert not search(verify_id="photo", **excluded)
    assert not search(verify_id="photo", location="Unknown Road")
    assert reads == ["photo"]
    assert search(verify_id="photo", **selected)[0]["source_location_id"] == plan["source_location_id"]
    assert not search(category="documents", verify_id="photo")
    assert not search(location="Unknown Road", verify_id="photo")
    assert search(location="123 Main", verify_id="photo")[0]["matching_locations"] == plan["matching_locations"]


def test_job_lookup_uses_local_service_dates_and_scoped_schedule(tmp_path):
    from app.operational_migration import hcp_customer_source_history as source

    root = _source(tmp_path)
    path = root / "raw/jobs/page-0001.json"
    jobs = json.loads(path.read_bytes())
    jobs["jobs"][0].update(
        invoice_number="not-a-job-number", work_status="finished",
        schedule={"time_zone": "America/New_York", "scheduled_start": "2026-01-06T03:30:00Z"},
        work_timestamps={
            "completed_at": "2026-07-05T02:00:00Z", "started_at": "broken",
            "irrelevant": "hidden",
        },
    )
    path.write_text(json.dumps(jobs))
    _seal_collection_pages(root)
    path = root / "acquisition-package-manifest.json"
    path.write_text(json.dumps({
        **json.loads(path.read_bytes()), "company_id": "company", "branch_id": "branch",
    }))
    scope = {"expected_company_id": "company", "expected_branch_id": "branch"}

    def search(term, scheduling=False):
        return source.search_historical_jobs(
            root, term=term, page=1, scheduling=scheduling, **scope,
        )["items"]

    (item,) = search("Main 33755 2026-07-04 finished")
    assert item["job_number"] is None and item["completed_date"] == "2026-07-04"
    assert "Suite 100" in item["service_address"] and "scheduled_date" not in item
    for term in ("hidden", "2026-07-05", "2026-01-05", "not-a-job-number"):
        assert not search(term)
    assert search("2026-01-05", True)[0]["scheduled_date"] == "2026-01-05"
    assert not search("2026-01-06", True)
    service = source.project_service_history(
        root, source_customer_id="customer-1", scheduling=False, attachment_root=None, **scope,
    )
    assert service["jobs"][0]["service_times"] == {"completed_at": "2026-07-04T22:00:00-04:00"}
    full = project_customer_source_history(root, source_customer_id="customer-1", expected_company_id="company")
    job = full["jobs"][0]
    assert job["number"] is None and job["scheduled_start"] == "2026-01-06T03:30:00Z"
    assert job["service_times"]["scheduled_start"] == "2026-01-05T22:30:00-05:00"
    assert source._service_times({
        "schedule": {"time_zone": "Bad/Zone", "scheduled_start": "2026-03-03"},
        "work_timestamps": ["bad"],
    }, scheduling=True) == {"scheduled_start": "2026-03-03"}


def test_provider_name_does_not_replace_customer_identity_and_job_labels_are_scoped(tmp_path):
    from app.operational_migration import hcp_customer_source_history as source

    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    provider = {"company_name": "Provider Name", "company_id": "provider"}
    data["customers"] = [
        {**provider, "id": "customer-1", "first_name": "Ana", "last_name": "Soto",
         "tags": [" Priority ", "Priority", "Extra", {"private": "secret"}]},
        {**provider, "id": "business", "company": "Sample LLC", "first_name": "Owner"},
        {**provider, "id": "unknown", "first_name": " ", "tags": {"private": "secret"}},
    ]
    path.write_text(json.dumps(data))
    path = root / "raw/jobs/page-0001.json"
    data = json.loads(path.read_bytes())
    data["jobs"][0].update(
        assigned_employees=[{"first_name": "José", "last_name": "Rivera", "email": "secret"},
                            {"first_name": "Jo", "last_name": "Tran"}, {"last_name": ["secret"]}],
        tags=[" Boiler ", "Boiler", "Other", {"internal": "secret"}],
    )
    path.write_text(json.dumps(data))
    _seal_collection_pages(root)
    path = root / "acquisition-package-manifest.json"
    path.write_text(json.dumps({
        **json.loads(path.read_bytes()), "company_id": "company", "branch_id": "branch",
    }))
    scope = {"expected_company_id": "company", "expected_branch_id": "branch"}
    assert not search_customer_source_history(root, query="Provider Name")["items"]
    labels = {r["source_customer_id"]: r["display_name"] for r in search_customer_source_history(root)["items"]}
    assert labels == {"customer-1": "Ana Soto", "business": "Sample LLC", "customer-other": "Name unavailable", "unknown": "Name unavailable"}
    (customer,) = search_customer_source_history(root, query="priority")["items"]
    assert customer["matching_tags"] == ["Priority"]

    def lookup(term, scheduling=False):
        return source.search_historical_jobs(root, page=1, term=term, scheduling=scheduling, **scope)["items"]

    assert not lookup("jose")
    assert not lookup("secret", True)
    assert lookup("boiler")[0]["matching_tags"] == ["Boiler"]
    (hit,) = lookup("jose boiler Main", True)
    assert hit["matching_technicians"] == ["José Rivera"] and hit["matching_tags"] == ["Boiler"]
    assert hit["display_name"] == "Ana Soto"
    for allowed in (True, False):
        history = source.project_service_history(
            root, source_customer_id="customer-1", attachment_root=None, scheduling=allowed, **scope,
        )
        assert history["customer_tags"] == ["Priority", "Extra"]
        job = history["jobs"][0]
        assert job["tags"] == ["Boiler", "Other"]
        assert ("assigned_employee_names" in job) == allowed
        assert "secret" not in json.dumps(history)
        if allowed:
            assert job["assigned_employee_names"] == ["José Rivera", "Jo Tran"]


def test_directory_personal_name_order_and_partial_sites_stay_scoped(tmp_path: Path) -> None:
    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    data["customers"][0].update(
        first_name="José", last_name="De León", company="Garden Co",
        addresses=[
            {"street": "44 Pine Lane", "city": "Tampa"},
            {"street": "89 Bay Drive", "street_line_2": "Unit 4", "city": "Bay City"},
            {"street": "145 Elm Court", "street_line_2": "Unit 2", "city": "Largo", "zip": "33770"},
        ],
    )
    path.write_text(json.dumps(data))
    for query in ("de leon, jose", "jose de leon", "44 Pine Tampa"):
        (row,) = search_customer_source_history(root, query=query)["items"]
        assert row["source_customer_id"] == "customer-1"
    narrowed = search_customer_source_history(root, query="de leon, jose", location_query="Elm 33770")
    assert narrowed["location_query"] == "Elm 33770" and narrowed["match_count"] == 1
    assert narrowed["items"][0]["matching_locations"] == [
        {"kind": "customer", "label": "145 Elm Court, Unit 2, Largo, 33770"}
    ]
    primary = search_customer_source_history(root, location_query="44 Pine Tampa")
    assert primary["items"][0]["matching_locations"] == [{"kind": "customer", "label": "44 Pine Lane, Tampa"}]
    assert not search_customer_source_history(root, query="jose", location_query="44 Pine Largo")["items"]
    assert not search_customer_source_history(root, query="missing", location_query="Elm 33770")["items"]
    with pytest.raises(HcpCustomerSourceHistoryError, match="search_query_too_short"):
        search_customer_source_history(root, location_query="x")
    (bay,) = search_customer_source_history(root, query="89 Bay Drive Bay City")["items"]
    assert bay["matching_locations"][0]["label"] == "89 Bay Drive, Unit 4, Bay City"
    for query in ("145 Elm Largo", "Elm 33770", "Largo, Elm Court"):
        (row,) = search_customer_source_history(root, query=query)["items"]
        assert row["matching_locations"] == [
            {"kind": "customer", "label": "145 Elm Court, Unit 2, Largo, 33770"}
        ]
    for query in ("44 Pine Largo", "45 Elm Largo", "123 Main Clearwater", "Pine 33770", "Elm % Largo"):
        hidden = search_customer_source_history(root, query=query)
        assert hidden["items"] == [] and not hidden["match_count"]
    (job,) = search_customer_source_history(root, query="123 Main Clearwater", include_job_addresses=True)["items"]
    assert job["matching_locations"][0]["kind"] == "job"


def test_directory_withholds_only_disputed_location_claims(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
    )
    from hcp_crm_exceptions import directory_conflicts

    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    safe = {"id": "good", "street": "7 Oak", "zip": 12345}
    data["customers"][0]["addresses"].extend([
        safe, dict(safe),
        {"id": "location-1", "street": "Conflicting Street"},
        {"id": "shared", "street": "Disputed Street"},
        {"id": ["private"], "street": "Broken Street"},
    ])
    data["customers"].extend([
        {"id": "second", "addresses": [{"id": "shared", "street": "Foreign Street"}]},
        {"id": "broken", "addresses": 123},
    ])
    path.write_text(json.dumps(data))
    _seal_collection_pages(root)
    _bind_company(root)
    manifest = root / "acquisition-package-manifest.json"
    manifest.write_text(json.dumps({**json.loads(manifest.read_bytes()), "branch_id": "branch"}))
    scope = {"expected_company_id": "company-1"}
    for term in ("Conflicting Street", "Foreign Street", "Disputed Street", "Broken Street"):
        assert not search_customer_source_history(root, query=term, **scope)["items"]
    hit, = search_customer_source_history(root, query="7 Oak", **scope)["items"]
    assert hit["primary_location"] == "7 Oak, 12345"
    for customer, count in (("second", 1), ("broken", 1), ("customer-1", 3)):
        result = project_customer_source_history(root, source_customer_id=customer, **scope)
        assert result["held_location_count"] == count
    assert [row["source_id"] for row in result["locations"]] == ["good"]
    assert result["jobs"][0]["source_location"]["address"] == "123 Main St"
    service = project_service_history(
        root, source_customer_id="customer-1", expected_branch_id="branch", **scope,
        scheduling=False, attachment_root=None,
    )
    assert service["held_location_count"] == 3
    assert [row["source_id"] for row in service["locations"]] == ["good"]
    assert service["jobs"][0]["address"]["street"] == "123 Main St"
    packet = directory_conflicts(root, "company-1")
    assert packet["counts"] == {
        "INVALID_LOCATION_LIST": 1, "INVALID_LOCATION_IDENTITY": 1,
        "LOCATION_MULTIPLE_CUSTOMERS": 1, "CONFLICTING_LOCATION_ADDRESS": 1,
    }
    assert all(not case["blocks_ordinary_crm"] for case in packet["cases"])
    assert all(token not in json.dumps(packet) for token in ("shared", "Street", "customer-1", "private"))


@pytest.mark.asyncio
@pytest.mark.parametrize("site", ["site-A", None])
async def test_location_scoped_file_http_roundtrip(tmp_path, monkeypatch, site):
    from types import SimpleNamespace
    from uuid import UUID

    from app.operational_migration import hcp_customer_source_history as source
    from app.operational_migration import product_router
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    company = UUID(int=1)
    branch = UUID(int=2)
    root = _source(tmp_path / "source")
    page = root / "raw/jobs/page-0001.json"
    jobs = json.loads(page.read_bytes())
    jobs["jobs"][0]["address"]["id"] = site
    page.write_text(json.dumps(jobs))
    _seal_collection_pages(root)
    path = root / "acquisition-package-manifest.json"
    path.write_text(json.dumps({
        **json.loads(path.read_bytes()), "company_id": str(company), "branch_id": str(branch),
    }))
    custody = tmp_path / "custody"
    custody.mkdir()
    body = b"%PDF-1.4\n%synthetic\n%%EOF\n"
    (custody / "test.bin").write_bytes(body)
    manifest = _sealed_custody_manifest([{
        "source_id": "doc", "job_id": "job-1", "customer_id": "customer-1",
        "content_sha256": hashlib.sha256(body).hexdigest(), "artifact": "test.bin",
        "status": "RECOVERED", "size_bytes": len(body), "file_name": "plan.pdf", "file_type": "application/pdf",
    }, {
        "source_id": "missing", "job_id": "job-1", "customer_id": "customer-1",
        "status": "UNAVAILABLE", "file_name": "private/permit.pdf", "file_type": "application/pdf",
        "unavailable_reason": "private reason",
    }], company_id=str(company))
    manifest["branch_id"] = str(branch)
    del manifest["digest"]
    manifest["digest"] = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(product_router.settings, "hcp_source4_evidence_root", str(root))
    monkeypatch.setattr(product_router.settings, "hcp_historical_attachment_root", str(custody))
    context = SimpleNamespace(company=SimpleNamespace(id=company), active_branch=SimpleNamespace(id=branch),
                              authorized_branch_ids={branch}, has_permission=lambda code: code == "COMPANY_JOB_READ")
    app = FastAPI()
    app.include_router(product_router.router)
    for route in product_router.router.routes:
        if route.endpoint in (
            product_router.hcp_file_search, product_router.hcp_source_history_attachment,
            product_router.hcp_service_history, product_router.hcp_customer_history_by_source,
            product_router.hcp_customer_source_history,
        ):
            for dep in route.dependant.dependencies:
                app.dependency_overrides[dep.call] = lambda: context

    async def no_native_links(result, field, session, auth, source_branch):
        assert auth is context and source_branch == branch and field == "customer_id"

    monkeypatch.setattr(product_router, "_attach_native_links", no_native_links)
    async def native_identity(*args):
        return "customer-1"

    monkeypatch.setattr(product_router, "_native_history_identity", native_identity)
    reads = []
    original = source.verified_attachment_path

    def counted(folder, item):
        reads.append(item["source_id"])
        return original(folder, item)

    monkeypatch.setattr(source, "verified_attachment_path", counted)
    url = "/api/v1/migration/source-history/files/search"
    params = {"location_id": site} if site else {"missing_location_id": "true"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        keys = set()
        for endpoint in (
            "service?source_customer_id=customer-1&", "customers/by-source/customer-1?", f"customers/{UUID(int=4)}?",
        ):
            response = await client.get("/api/v1/migration/source-history/" + endpoint + "defer_files=true")
            assert response.status_code == 200
            file, missing = response.json()["jobs"][0]["attachments"]
            assert missing["file_name"] == "permit.pdf" and "private/" not in response.text
            assert missing["status"] == "UNRESOLVED" and "verification_key" not in missing
            assert file["status"] == "VERIFICATION_PENDING"
            assert not file["body_available"] and file["view_url"] is None
            keys.add(file["verification_key"])
        (key,) = keys
        path_to_file = "/api/v1/migration/source-history/attachments/doc"
        assert (await client.get(path_to_file, params={"verification_key": "b" * 64})).status_code != 200
        assert reads == []
        assert (await client.get(path_to_file, params={"verification_key": key})).content == body
        assert reads == ["doc"]
        params["customer_query"] = "Richard"
        absent = {**params, "unavailable_only": True, "category": "documents"}
        missing_page = (await client.get(url, params=absent)).json()
        assert missing_page["unavailable_only"] is True
        assert "unavailable_count" not in missing_page
        find = {**params, "filename": "permit", "category": "documents"}
        for page in (1, 2):
            discovery = (await client.get(url, params={**find, "page": page})).json()
            assert discovery["items"] == [] and discovery["unavailable_count"] == 1
            assert "permit.pdf" not in json.dumps(discovery)
        for changed in ({"category": "photos"}, {"filename": "plan"}, {"customer_query": "Other"},
                        {"location": "Other Street"}, {"location_id": "site-B", "missing_location_id": False}):
            filtered = (await client.get(url, params={**find, **changed})).json()
            assert "unavailable_count" not in filtered
        (held,) = missing_page["items"]
        assert held["id"] == "missing" and held["filename"] == "permit.pdf" and held["unavailable"]
        assert held["source_location_id"] == site and held["job_id"] == "job-1"
        assert not {"attachment", "sha256", "verification_key", "view_url"} & held.keys()
        assert "private" not in json.dumps(missing_page)
        assert (await client.get(url, params={**absent, "verify_id": "missing"})).status_code == 422
        assert (await client.get(url, params={**absent, "customer_query": "Other"})).json()["items"] == []
        assert (await client.get(url, params={**absent, "category": "photos"})).json()["items"] == []
        assert reads == ["doc"]
        rejected = await client.get(url, params={**params, "customer_query": "Other", "verify_id": "doc"})
        assert rejected.json()["items"] == [] and reads == ["doc"]
        listing = await client.get(url, params=params)
        assert listing.json()["customer_query"] == "Richard"
        assert listing.json()["unavailable_count"] == 1
        assert listing.status_code == 200 and "no-store" in listing.headers["cache-control"]
        (item,) = listing.json()["items"]
        assert item["source_location_id"] == site and "attachment" not in item
        assert item["verification_key"] == key
        assert (await client.get(url, params={**params, "verification_key": key})).status_code == 422
        stale = await client.get(url, params={**params, "verify_id": "doc", "verification_key": "b" * 64})
        assert stale.json()["items"] == [] and reads == ["doc"]
        assert (await client.get(url, params={"location_id": "site-B"})).json()["items"] == []
        assert (await client.get(url, params={"location_id": "site-A", "missing_location_id": "true"})).status_code == 422
        selected = {**params, "verify_id": item["id"], "verification_key": item["verification_key"]}
        verified = await client.get(url, params=selected)
        assert "unavailable_count" not in verified.json()
        (match,) = verified.json()["items"]
        assert match["source_location_id"] == site and match["job_address"] == item["job_address"]
        assert match["verification_key"] == match["attachment"]["verification_key"] == key
        download = match["attachment"]["view_url"]
        assert (await client.get(download)).content == body
        context.active_branch.id = UUID(int=3)
        assert (await client.get(url, params=params)).status_code == 403
        assert (await client.get(download)).status_code == 403
        context.active_branch.id = branch
        # Same ID, digest and bytes under a changed declaration require a fresh listing.
        manifest["attachments"][0]["file_name"] = "changed.pdf"
        del manifest["digest"]
        manifest["digest"] = hashlib.sha256(
            json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))
        before = len(reads)
        assert (await client.get(download, params={"verification_key": key})).status_code != 200
        assert (await client.get(url, params=selected)).json()["items"] == []
        assert len(reads) == before
        (custody / "test.bin").write_bytes(b"changed")
        assert (await client.get(download)).status_code != 200
        assert (await client.get(url, params={**params, "verify_id": item["id"]})).json()["items"] == []

def test_disputed_file_details_never_cross_customer_history(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
        search_historical_files,
    )
    from hcp_crm_exceptions import attachment_conflicts

    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    path = root / "acquisition-package-manifest.json"
    path.write_text(json.dumps({
        **json.loads(path.read_bytes()), "company_id": "company", "branch_id": "branch",
    }))
    custody = tmp_path / "custody"
    custody.mkdir()
    data = b"x"  # True compares equal to this byte count but cannot prove custody.
    (custody / "good.bin").write_bytes(data)
    row = {
        "job_id": "job-1", "customer_id": "customer-1", "file_name": "private.pdf",
        "file_type": "application/pdf", "status": "RECOVERED", "artifact": "good.bin",
        "size_bytes": len(data), "content_sha256": hashlib.sha256(data).hexdigest(),
    }
    manifest = _sealed_custody_manifest([
        {**row, "source_id": None},
        {**row, "source_id": {"private": "identifier"}},
        {**row, "source_id": chr(0xD800)},
        {**row, "source_id": "bad-size", "file_name": "size.pdf", "size_bytes": True},
        {**row, "source_id": "bad-path", "file_name": "path.pdf", "artifact": chr(0xD800)},
        {**row, "source_id": "private-wrong", "customer_id": "different"},
        {**row, "source_id": "private-company", "company_id": "different",
         "status": "UNAVAILABLE", "unavailable_reason": "private reason"},
        {**row, "source_id": "private-duplicate", "job_id": "job-other", "customer_id": "customer-other"},
        {**row, "source_id": "private-duplicate"},
        {**row, "source_id": "missing", "status": "UNAVAILABLE",
         "file_name": "missing.pdf", "unavailable_reason": "private reason"},
        {**row, "source_id": "good", "file_name": "good.pdf"},
    ], company_id="company", conflicts=[
        {"job_id": "job-1", "reason": "private reason"},
        {"attachment_id": "private-conflict", "job_id": "job-1", "reason": "private reason"},
    ])
    manifest["branch_id"] = "branch"
    del manifest["digest"]
    manifest["digest"] = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    path = custody / "attachment-custody-manifest.json"
    path.write_text(json.dumps(manifest))
    scope = {"expected_company_id": "company"}
    owner = {"source_customer_id": "customer-1", "attachment_root": custody}
    for view in (
        project_customer_source_history(root, **owner, **scope),
        project_service_history(root, **owner, **scope, expected_branch_id="branch", scheduling=False),
    ):
        files = view["jobs"][0]["attachments"]
        assert "private" not in json.dumps(files)
        assert [f["source_id"] for f in files if f["body_available"]] == ["good"]
        anonymous = [f for f in files if f["source_id"] is None]
        json.dumps(files, ensure_ascii=False).encode()
        assert len(anonymous) == 8
        for f in anonymous:
            assert not any(f[k] for k in ("file_name", "file_type", "size_bytes", "content_sha256", "view_url"))
        assert any(f["file_name"] == "missing.pdf" and not f["body_available"] for f in files)
    results = search_historical_files(root, custody, filename=".pdf", **scope, expected_branch_id="branch")
    assert [f["id"] for f in results["items"]] == ["good"]
    assert results["unavailable_count"] == 3
    for key in ("private-duplicate", "private-wrong", "private-company", "missing"):
        lookup = search_historical_files(root, custody, filename=key, verify_id=key, **scope,
                                         expected_branch_id="branch")
        assert not lookup["items"] and "unavailable_count" not in lookup
    held = search_historical_files(root, custody, filename="", **scope, expected_branch_id="branch",
                                   unavailable_only=True)
    assert {f["id"] for f in held["items"]} == {"bad-size", "bad-path", "missing"}
    assert "private" not in json.dumps(held)
    packet = attachment_conflicts(root, "company", custody, hashlib.sha256(path.read_bytes()).hexdigest())
    assert len(packet["cases"]) == 11 and "private" not in json.dumps(packet)
    assert packet["counts"]["ATTACHMENT_ID_MISSING"] == 2
    assert packet["counts"]["ATTACHMENT_IDENTITY_INVALID"] == 2
    assert packet["counts"]["ATTACHMENT_CUSTODY_METADATA_INVALID"] == 2
    pending = project_customer_source_history(root, **owner, **scope, defer_files=True)
    files = pending["jobs"][0]["attachments"]
    assert [f["source_id"] for f in files if f.get("verification_key")] == ["good"]
    for identity in ("bad-size", "bad-path"):
        assert verified_source_attachment(root, custody, attachment_id=identity, **scope) is None
    assert packet["counts"]["ATTACHMENT_COMPANY_MISMATCH"] == 1


def test_large_history_defers_bodies_and_keeps_missing_files_independent(tmp_path, monkeypatch):
    from app.operational_migration import hcp_customer_source_history as source

    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    _bind_company(root)
    custody = tmp_path / "custody"
    custody.mkdir()
    package = root / "acquisition-package-manifest.json"
    package.write_text(json.dumps({**json.loads(package.read_text()), "branch_id": "branch"}))
    # Only two tiny bodies exist. The other 619 declarations must not block the job.
    records = []
    for number in range(621):
        body = f"fixture-{number}".encode()
        name = f"{number}.bin"
        if number in (0, 620):
            (custody / name).write_bytes(body)
        records.append({
            "source_id": f"doc-{number}", "job_id": "job-1", "customer_id": "customer-1",
            "status": "RECOVERED", "artifact": name, "file_name": name,
            "size_bytes": len(body), "content_sha256": hashlib.sha256(body).hexdigest(),
        })
    records[6]["file_name"] = "z-last.bin"
    manifest = _sealed_custody_manifest(records, company_id="company-1")
    manifest["branch_id"] = "branch"
    del manifest["digest"]
    manifest["digest"] = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(manifest))
    checked = []
    original = source.verified_attachment_path

    def track(folder, item):
        checked.append(item["source_id"])
        return original(folder, item)

    monkeypatch.setattr(source, "verified_attachment_path", track)
    history = project_customer_source_history(
        root, source_customer_id="customer-1", attachment_root=custody,
        expected_company_id="company-1", allow_unavailable_media=True, defer_files=True,
    )
    files = {f["source_id"]: f for f in history["jobs"][0]["attachments"]}
    assert len(files) == len({f["verification_key"] for f in files.values()}) == 621
    assert all(not f["body_available"] and f["view_url"] is None for f in files.values())
    assert checked == []

    exact = source.search_historical_files(
        root, custody, filename="doc-6", expected_company_id="company-1", expected_branch_id="branch",
    )
    assert exact["has_more"] and exact["items"][0]["id"] == "doc-6"
    with pytest.raises(HcpCustomerSourceHistoryError, match="attachment_generation_mismatch"):
        verified_source_attachment(
            root, custody, attachment_id="doc-620", expected_company_id="company-1", expected_branch_id="other",
        )
    assert checked == []

    def resolve(identity, key):
        return verified_source_attachment(
            root, custody, attachment_id=identity, expected_company_id="company-1", verification_key=key,
        )

    assert resolve("doc-620", files["doc-0"]["verification_key"]) is None
    assert checked == []
    assert resolve("doc-619", files["doc-619"]["verification_key"]) is None
    assert checked == ["doc-619"]
    selected = resolve("doc-620", files["doc-620"]["verification_key"])
    assert selected is not None and selected[1].read_bytes() == b"fixture-620"
    assert checked == ["doc-619", "doc-620"]


def test_directory_site_filters_before_count_and_page(tmp_path: Path) -> None:
    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    for name, city in (("Aaron", "Dallas"), ("Beth", "Largo"), ("Cara", "Largo")):
        data["customers"].append({
            "id": f"customer-{name}",
            "display_name": f"{name} Example",
            "addresses": [{"street": "7 Bay St", "city": city}, {"street": "8 Bay St", "city": city}],
        })
    path.write_text(json.dumps(data))
    for offset, name in enumerate(("Beth", "Cara")):
        page = search_customer_source_history(root, query="Example", location_query="Bay Largo", offset=offset, limit=1)
        assert page["match_count"] == 2 and page["limited"] == (offset == 0)
        (row,) = page["items"]
        assert row["source_customer_id"] == f"customer-{name}"
        assert len(row["matching_locations"]) == 2


def test_job_address_filter_precedes_paging_and_ignores_other_sites(tmp_path):
    from app.operational_migration.hcp_customer_source_history import (
        search_historical_jobs,
    )

    root = _source(tmp_path)
    page = root / "raw/jobs/page-0001.json"
    original = json.loads(page.read_bytes())["jobs"][0]
    rows = [
        {
            **original,
            "id": f"job-{i:03}",
            "description": "Valve at 123 Main St",
            "address": {"street": "99 Oak St", "city": "Largo"} if i < 21 else original["address"],
        }
        for i in range(42)
    ]
    page.write_text(json.dumps({"jobs": rows}))
    _seal_collection_pages(root)
    path = root / "acquisition-package-manifest.json"
    path.write_text(json.dumps({
        **json.loads(path.read_bytes()), "company_id": "company", "branch_id": "branch",
    }))

    def search(location, page=1):
        return search_historical_jobs(
            root, term="Valve", customer_query="Richard", location_query=location, page=page,
            expected_company_id="company", expected_branch_id="branch",
        )

    first = search("123 Main Clearwater")
    last = search("123 Main Clearwater", 2)
    assert first["has_more"] and not last["has_more"]
    assert [row["id"] for row in first["items"] + last["items"]] == [f"job-{i:03}" for i in range(21, 42)]
    assert not search("23 Main")["items"]
    assert not search("9 Oak St")["items"]
    assert search("123 Main Street Clearwater") == first
    assert not search("123 Main Largo")["items"]
    assert not search("99 Oak Clearwater")["items"]


def test_directory_exact_reference_for_unnamed_customer_keeps_job_and_site_scope(tmp_path):
    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    data["customers"][0] = {"id": "customer-1", "addresses": [
        {"id": "loc-A", "street": "9 Bay Lane", "city": "Tampa"},
        {"id": "loc-B", "street": "5 Pine Way", "city": "Tampa"},
        {"id": "loc-blank"},
        {"id": "loc-C", "street": "612 Birch Ct.", "city": "St Petersburg"},
    ]}
    path.write_text(json.dumps(data))

    def search(query, location="", jobs=False):
        return search_customer_source_history(
            root, query=query, location_query=location, include_job_addresses=jobs,
        )["items"]

    for term in ("loc-a", "loc-", "job-1", "location-1"):
        assert not search(term)
    assert not search("loc-C", "612 Birch Street")
    assert not search("loc-C", "612 Birch St")
    assert search("loc-C", "612 Birch Court St Petersburg")
    assert not search("loc-A", "Pine")
    assert search("loc-A", "9 Bay Ln") == search("loc-A", "9 Bay Lane")
    (customer,) = search(" loc-A ", "Bay")
    assert customer["display_name"] == "Name unavailable"
    assert customer["matching_reference"] == {"kind": "location", "id": "loc-A", "address": "9 Bay Lane, Tampa"}
    assert search("loc-blank")[0]["matching_reference"]["address"] is None
    assert not search("job-1", "Tampa", jobs=True)
    (job,) = search("job-1", "Main Clearwater", jobs=True)
    assert job["source_customer_id"] == "customer-1"
    assert job["matching_reference"] == {
        "kind": "job", "id": "job-1", "address": "123 Main St, Suite 100, Clearwater, FL, 33755",
    }
    assert "location-1" not in json.dumps(job)
    assert not search("job-", jobs=True)
    assert search("job-other", jobs=True)[0]["matching_reference"]["address"] is None


def test_directory_narrows_by_exact_location_id_and_keeps_same_address_sites_distinct(tmp_path):
    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    data["customers"][0] = {"id": "customer-1", "email": "service@example.com", "addresses": [
        {"id": "loc-A", "street": "81 Bay St"},
        {"id": "loc-B", "street": "81 Bay St"},
        {"id": "loc-C", "street": "19 Main Rd"},
        {"id": "loc-empty"},
    ]}
    path.write_text(json.dumps(data))

    def search(query="", site="", jobs=False):
        return search_customer_source_history(root, query=query, location_query=site, include_job_addresses=jobs)["items"]

    assert not search("unavailable")
    assert not search("name", "loc-A")
    assert not search("service@", "loc-a")
    assert not search("service@", "loc-")
    assert not search("wrong@", "loc-A")
    assert not search("loc-B", "loc-A")
    assert not search("Main", "loc-A", jobs=True)
    assert not search("job-1", "loc-A", jobs=True)
    for query in ("", "customer-1", "service@", "81 Bay Street"):
        (match,) = search(query, " loc-A ")
        assert match["display_name"] == "Name unavailable"
        assert match["matching_sites"] == [{"id": "loc-A", "address": "81 Bay St"}]
    assert search("service@", "loc-empty")[0]["matching_sites"] == [{"id": "loc-empty", "address": None}]
    assert search("loc-B", "loc-B")[0]["matching_reference"]["id"] == "loc-B"
    for query, site in [("81 Bay St", ""), ("service@", "Bay Street")]:
        (match,) = search(query, site)
        assert match["matching_sites"] == [{"id": key, "address": "81 Bay St"} for key in ("loc-A", "loc-B")]

def test_directory_retains_earlier_site_when_contact_name_is_malformed(tmp_path):
    root = _source(tmp_path)
    _earlier_snapshot_index(root, display_name={"private": "unsupported"})
    (match,) = search_customer_source_history(root, query="44 Earlier Way")["items"]
    assert match["earlier_customer_snapshot"]["display_name"] == "Name unavailable"
    assert "private" not in json.dumps(match)
    assert not search_customer_source_history(root, query="unavailable")["items"]


def test_directory_ranks_exact_site_and_customer_ahead_of_text_before_paging(tmp_path):
    root = _source(tmp_path)
    path = root / "raw/customers/page-0001.json"
    data = json.loads(path.read_bytes())
    data["customers"].extend(
        {"id": f"extra-{n}", "display_name": f"A customer-1 {n}", "addresses": [{"street": "location-1"}]}
        for n in range(22)
    )
    path.write_text(json.dumps(data))
    for filters in ({"query": "customer-1"}, {"query": "location-1"}, {"location_query": "location-1"}):
        page = search_customer_source_history(root, limit=1, **filters)
        assert page["limited"] and page["items"][0]["source_customer_id"] == "customer-1"
        assert search_customer_source_history(root, limit=1, offset=1, **filters)["items"][0]["source_customer_id"] != "customer-1"


def test_isolate_earlier_visit_rows(tmp_path, monkeypatch):
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
        search_historical_jobs,
    )

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from hcp_crm_exceptions import directory_conflicts

    root = _source(tmp_path)
    index_path, source_path, response_path = _earlier_appointment_index(root)
    response = json.loads(response_path.read_text())
    visits = response["appointments"]
    visits.extend([
        {**visits[0], "start_time": "private-date"}, None,
        {"id": "private-owner", "customer_id": "private-customer"},
        {"id": "private-assignment", "dispatched_employees_ids": 7},
    ])
    response_path.write_text(json.dumps(response))
    index = json.loads(index_path.read_text())
    source = json.loads(source_path.read_text())
    for entry in (source["responses"][0], index["entries"][0]):
        entry.update(count=len(visits), response_sha256=hashlib.sha256(response_path.read_bytes()).hexdigest())
    source_path.write_text(json.dumps(source))
    index["earlier_source_manifest_sha256"] = hashlib.sha256(source_path.read_bytes()).hexdigest()
    index_path.write_text(json.dumps(index))
    package = root / "acquisition-package-manifest.json"
    value = json.loads(package.read_text())
    value["earlier_appointment_snapshot_index_sha256"] = hashlib.sha256(index_path.read_bytes()).hexdigest()
    package.write_text(json.dumps(value))

    scope = {"expected_company_id": "company-1", "expected_branch_id": "branch-1"}
    view = project_customer_source_history(
        root, source_customer_id="customer-1", isolate_record_conflicts=True, expected_company_id="company-1",
    )
    held = view["held_earlier_appointment_versions"]
    assert len(held) == 5 and all(item["source_id"] is None for item in held)
    assert "private-" not in json.dumps(view)
    for scheduling in (True, False):
        job = project_service_history(
            root, source_customer_id="customer-1", scheduling=scheduling, attachment_root=None, **scope,
        )["jobs"][0]
        assert ("incomplete_earlier_visits" in job) == scheduling
        if scheduling:
            assert [item["source_id"] for item in job["earlier_appointments"]] == ["appointment-shared"]
            assert job["appointments"][0]["source_id"] == "appointment-shared"
    for term in ("appointment-prior-only", "private-owner", "private-assignment"):
        assert not search_historical_jobs(root, term=term, scheduling=True, page=1, **scope)["items"]
    assert search_historical_jobs(root, term="appointment-shared 2026-08-02", scheduling=True, page=1, **scope)["items"]
    packet = directory_conflicts(root, "company-1")
    assert "private-" not in json.dumps(packet)
    assert packet["counts"]["CONFLICTING_EARLIER_APPOINTMENT_IDENTITY"] == 2
    assert packet["counts"]["MISSING_EARLIER_APPOINTMENT_IDENTITY"] == 1
    assert packet["counts"]["CONFLICTING_EARLIER_APPOINTMENT_PARENT"] == 1
    assert packet["counts"]["INVALID_EARLIER_APPOINTMENT_FIELDS"] == 1


def test_current_visit_positions_preserve_counts_and_hide_bad_assignments(tmp_path, monkeypatch):
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
    )

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from hcp_crm_exceptions import directory_conflicts

    root = _source(tmp_path)
    _earlier_appointment_index(root)
    path = root / "raw/appointments/job-job-1.json"
    doc = json.loads(path.read_bytes())
    doc["appointments"].extend([None, None, {"id": "private-id", "dispatched_employees_ids": 3}])
    path.write_text(json.dumps(doc))
    manifest = root / "current-source-manifest.json"
    data = json.loads(manifest.read_bytes())
    family = data["families"]["appointments"]
    family["results"][0].update(count=4, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    package = root / "acquisition-package-manifest.json"
    value = json.loads(package.read_bytes())

    def seal(total):
        family["object_count"] = total
        manifest.write_text(json.dumps(data))
        value["current_source_manifest_sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
        package.write_text(json.dumps(value))

    scope = {"source_customer_id": "customer-1", "expected_company_id": "company-1"}
    seal(3)
    with pytest.raises(HcpCustomerSourceHistoryError, match="appointment_count_mismatch"):
        project_customer_source_history(root, **scope, isolate_record_conflicts=True)
    seal(4)
    with pytest.raises(HcpCustomerSourceHistoryError, match="invalid_appointments_page"):
        project_customer_source_history(root, **scope)
    view = project_customer_source_history(root, **scope, isolate_record_conflicts=True)
    assert [row["source_id"] for row in view["appointments"]] == ["appointment-shared"]
    assert len(view["earlier_appointment_versions"]) == 2
    job = project_service_history(
        root, **scope, expected_branch_id="branch-1", attachment_root=None, scheduling=True,
    )["jobs"][0]
    assert job["appointment_evidence"] == "HELD_INVALID_EVIDENCE"
    packet = directory_conflicts(root, "company-1")
    assert "private-id" not in json.dumps([packet, job, view])
    assert packet["counts"]["MISSING_APPOINTMENT_IDENTITY"] == 2
    assert packet["counts"]["INVALID_APPOINTMENT_FIELDS"] == 1


def test_document_declaration_scope_and_version_isolation(tmp_path, monkeypatch):
    from app.operational_migration.hcp_customer_source_history import (
        project_service_history,
        search_historical_files,
    )

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from hcp_crm_exceptions import attachment_conflicts

    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    package = root / "acquisition-package-manifest.json"
    scope = {"company_id": "company", "branch_id": "branch", "provider_company_id": "provider",
             "application_sha": "a" * 40}
    package.write_text(json.dumps({**json.loads(package.read_bytes()), **scope}))
    custody = tmp_path / "custody"
    custody.mkdir()
    body = b"test plan"
    (custody / "body.bin").write_bytes(body)
    base = {
        "source_id": "good", "job_id": "job-1", "customer_id": "customer-1",
        "content_sha256": hashlib.sha256(body).hexdigest(), "artifact": "body.bin",
        "status": "RECOVERED", "size_bytes": len(body), "file_name": "plan.pdf",
        "file_type": "application/pdf", "source_updated_at": "2026-05-01T14:00:00Z",
    }
    changes = [
        {"branch_id": "private-branch"}, {"provider_company_id": "private-provider"},
        {"application_sha": "b" * 40}, {"source_updated_at": "2026-05-02T14:00:00Z"},
        {"source_updated_at": ["private-version"]}, {"file_name": "private-name.pdf"},
        {"file_type": "image/png"},
    ]
    rows = [base] + [{**base, "source_id": f"private-{i}"} for i in range(len(changes))]
    source_rows = [{**rows[0], "file_name": "private-folder\\plan.pdf", "file_type": "Application/PDF",
                    "source_updated_at": "2026-05-01T10:00:00-04:00"}, *rows[1:]]
    custody_rows = [base] + [{**row, **change} for row, change in zip(rows[1:], changes, strict=True)]
    for folder, items in ((root, source_rows), (custody, custody_rows)):
        manifest = _sealed_custody_manifest(items)
        manifest.update(scope)
        del manifest["digest"]
        manifest["digest"] = hashlib.sha256(
            json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        path = folder / "attachment-custody-manifest.json"
        path.write_text(json.dumps(manifest))
    auth = {"expected_company_id": "company", "expected_branch_id": "branch"}
    view = project_service_history(root, source_customer_id="customer-1", scheduling=False,
                                   attachment_root=custody, defer_files=True, **auth)
    files = view["jobs"][0]["attachments"]
    assert len(files) == len(rows) and "private" not in json.dumps(files)
    assert sum(item["source_id"] is None for item in files) == len(changes)
    results = search_historical_files(root, custody, filename=".pdf", **auth)
    (match,) = results["items"]
    assert match["id"] == "good" and match["filename"] == "plan.pdf"
    assert not search_historical_files(root, custody, filename="", unavailable_only=True, **auth)["items"]
    assert verified_source_attachment(root, custody, attachment_id="good",
                                      verification_key=match["verification_key"], **auth)[1].read_bytes() == body
    for row in rows[1:]:
        assert verified_source_attachment(root, custody, attachment_id=row["source_id"], **auth) is None
    packet = attachment_conflicts(root, "company", custody, hashlib.sha256(path.read_bytes()).hexdigest())
    assert "private" not in json.dumps(packet)
    assert packet["counts"] == {
        "ATTACHMENT_SCOPE_MISMATCH": 3, "ATTACHMENT_VERSION_MISMATCH": 2,
        "ATTACHMENT_METADATA_MISMATCH": 2,
    }

    # A different branch's manifest cannot supply labels or authority, even
    # when the selected custody row and bytes still match the previous listing.
    source_path = root / "attachment-custody-manifest.json"
    foreign = json.loads(source_path.read_bytes())
    foreign["branch_id"] = "other"
    del foreign["digest"]
    foreign["digest"] = hashlib.sha256(
        json.dumps(foreign, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    source_path.write_text(json.dumps(foreign))
    with pytest.raises(HcpCustomerSourceHistoryError, match="attachment_branch_id_mismatch"):
        verified_source_attachment(root, custody, attachment_id="good", **auth)
    with pytest.raises(HcpCustomerSourceHistoryError, match="attachment_branch_id_mismatch"):
        search_historical_files(root, custody, filename=".pdf", **auth)
    view = project_service_history(root, source_customer_id="customer-1", scheduling=False,
                                   attachment_root=custody, defer_files=True, **auth)
    assert view["attachment_index_unavailable"] and view["jobs"][0]["source_id"] == "job-1"
    assert not view["jobs"][0]["attachments"]


def test_unavailable_file_count_tracks_filtered_pages_without_opening_bodies(tmp_path, monkeypatch):
    from app.operational_migration import hcp_customer_source_history as source

    root = _source(tmp_path / "source")
    _seal_collection_pages(root)
    manifest = root / "acquisition-package-manifest.json"
    manifest.write_text(json.dumps({
        **json.loads(manifest.read_bytes()), "company_id": "company", "branch_id": "branch",
    }))
    custody = tmp_path / "custody"
    custody.mkdir()
    base = {"job_id": "job-1", "customer_id": "customer-1", "status": "UNAVAILABLE"}
    rows = [
        {**base, "source_id": f"permit-{i:02}", "file_name": f"permit-{i:02}.pdf"}
        for i in range(21)
    ]
    value = _sealed_custody_manifest(rows + [
        {**base, "source_id": "picture", "file_name": "permit-photo.jpg"},
        {**base, "source_id": "other", "file_name": "other.pdf"},
        {**base, "source_id": "disputed", "customer_id": "other", "file_name": "permit-other.pdf"},
        {**base, "source_id": "ready", "file_name": "permit-active.pdf", "status": "RECOVERED",
         "artifact": "private.bin", "size_bytes": 10, "content_sha256": "a" * 64},
    ], company_id="company")
    value["branch_id"] = "branch"
    del value["digest"]
    value["digest"] = hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    (custody / "attachment-custody-manifest.json").write_text(json.dumps(value))
    monkeypatch.setattr(source, "verified_attachment_path", lambda *_: pytest.fail("unexpected body read"))

    def find(page, unavailable=False):
        return source.search_historical_files(
            root, custody, filename="permit", category="documents", location="Main",
            customer_query="Richard", expected_company_id="company", expected_branch_id="branch",
            page=page, unavailable_only=unavailable,
        )

    regular = find(1)
    assert [item["id"] for item in regular["items"]] == ["ready"]
    assert regular["unavailable_count"] == find(2)["unavailable_count"] == 21
    assert not regular["has_more"]
    first, second = find(1, True), find(2, True)
    assert first["has_more"] and not second["has_more"] and len(second["items"]) == 1
    assert [item["id"] for item in first["items"] + second["items"]] == [row["source_id"] for row in rows]


@pytest.mark.asyncio
async def test_exact_saved_job_service_link(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    from app.database.session import get_database_session
    from app.operational_migration import product_router
    from app.platform.permissions.codes import (
        CustomerPermission,
        EstimatePermission,
        JobPermission,
        SchedulingPermission,
    )
    from app.platform.permissions.dependencies import get_authorization_context
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import create_engine

    company, branch, owner, site, job, contact, place, other = [uuid4() for _ in range(8)]
    root = _source(tmp_path)
    page = root / "raw/jobs/page-0001.json"
    jobs = json.loads(page.read_bytes())
    jobs["jobs"][0]["description"] = "Original repair"
    jobs["jobs"].append({**jobs["jobs"][0], "id": "job-sibling", "description": "Private sibling",
                         "address": {**jobs["jobs"][0]["address"], "id": "location-2"}})
    jobs["jobs"].append({**jobs["jobs"][0], "id": "job-no-site", "description": "Unassigned repair",
                         "address": {**jobs["jobs"][0]["address"], "id": None}})
    page.write_text(json.dumps(jobs))
    page = root / "raw/estimates/page-0001.json"
    estimates = json.loads(page.read_bytes())
    first = estimates["estimates"][0]
    for key in ("location-2", None):
        estimates["estimates"].append({
            **first, "id": f"excluded-{key}", "address": {**first["address"], "id": key},
            "options": [{"id": f"option-{key}", "name": "Sibling option", "notes": []}],
        })
    page.write_text(json.dumps(estimates))
    _seal_collection_pages(root)
    package = root / "acquisition-package-manifest.json"
    package.write_text(json.dumps({
        **json.loads(package.read_bytes()), "company_id": str(company), "branch_id": str(branch),
    }))
    monkeypatch.setattr(product_router.settings, "hcp_source4_evidence_root", str(root))
    monkeypatch.setattr(product_router.settings, "hcp_historical_attachment_root", None)
    grants = {CustomerPermission.READ}
    principal = SimpleNamespace(
        company=SimpleNamespace(id=company), user=SimpleNamespace(id=uuid4()),
        active_branch=SimpleNamespace(id=branch, company_id=company),
        authorized_branch_ids={branch}, has_permission=grants.__contains__,
    )

    async def context():
        return principal

    app = FastAPI()
    app.include_router(product_router.router)
    app.dependency_overrides[get_authorization_context] = context
    url = f"/api/v1/migration/source-history/service/jobs/{job}"
    params = {"job_number": "JOB-001234", "customer_id": str(owner), "location_id": str(site)}
    with create_engine("sqlite://").connect() as db:
        source = "housecall_pro_source4"
        bindings = "operational_migration_job_source_identities"
        db.exec_driver_sql("CREATE TABLE customers (id, company_id, archived_at)")
        db.exec_driver_sql("INSERT INTO customers VALUES (?,?,NULL)", (owner.hex, company.hex))
        db.exec_driver_sql("CREATE TABLE service_locations (id, customer_id, archived_at)")
        db.exec_driver_sql("INSERT INTO service_locations VALUES (?,?,NULL)", (site.hex, owner.hex))
        db.exec_driver_sql("CREATE TABLE jobs (id,company_id,branch_id,customer_id,service_location_id,job_number)")
        db.exec_driver_sql("INSERT INTO jobs VALUES (?,?,?,?,?,?)",
                           (job.hex, company.hex, branch.hex, owner.hex, site.hex, params["job_number"]))
        db.exec_driver_sql("CREATE TABLE customer_source_identities "
                           "(id,company_id,branch_id,customer_id,source_system,source_customer_id)")
        db.exec_driver_sql("INSERT INTO customer_source_identities VALUES (?,?,?,?,?,?)",
                           (contact.hex, company.hex, branch.hex, owner.hex, source, "customer-1"))
        db.exec_driver_sql("CREATE TABLE service_location_source_identities "
                           "(id,company_id,branch_id,customer_id,source_system,source_location_id,"
                           "customer_source_identity_id,service_location_id)")
        db.exec_driver_sql("INSERT INTO service_location_source_identities VALUES (?,?,?,?,?,?,?,?)",
                           (place.hex, company.hex, branch.hex, owner.hex, source, "location-1", contact.hex, site.hex))
        db.exec_driver_sql(f"CREATE TABLE {bindings} "
                           "(job_id,company_id,branch_id,customer_id,source_system,source_job_id,"
                           "customer_source_identity_id,service_location_id,service_location_source_identity_id)")
        db.exec_driver_sql(f"INSERT INTO {bindings} VALUES (?,?,?,?,?,?,?,?,?)",
                           (job.hex, company.hex, branch.hex, owner.hex, source, "job-1", contact.hex, site.hex, place.hex))

        appointment = uuid4()
        db.exec_driver_sql("CREATE TABLE appointments (id,company_id,branch_id,customer_id,service_location_id)")
        db.exec_driver_sql("INSERT INTO appointments VALUES (?,?,?,?,?)",
                           (appointment.hex, company.hex, branch.hex, owner.hex, site.hex))
        db.exec_driver_sql("CREATE TABLE job_appointment_links (company_id,branch_id,job_id,appointment_id)")
        db.exec_driver_sql("INSERT INTO job_appointment_links VALUES (?,?,?,?)",
                           (company.hex, branch.hex, job.hex, appointment.hex))

        class Session:
            async def execute(self, query):
                return db.execute(query)

        async def database():
            return Session()

        app.dependency_overrides[get_database_session] = database
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://fixture") as client:
            assert (await client.get(url, params=params)).status_code == 403
            site_url = f"/api/v1/migration/source-history/service/locations/{site}"
            site_query = {"customer_id": str(owner)}
            assert (await client.get(site_url, params=site_query)).status_code == 403
            estimate_url = "/api/v1/migration/source-history/estimates"
            query = {**site_query, "native_location_id": str(site)}
            assert (await client.get(estimate_url, params=query)).status_code == 403
            grants.add(EstimatePermission.READ)
            estimate_view = await client.get(estimate_url, params=query)
            assert estimate_view.status_code == 200 and estimate_view.headers["cache-control"] == "private, no-store"
            assert estimate_view.json()["native_location_id"] == str(site)
            assert estimate_view.json()["location_id"] == "location-1"
            assert estimate_view.json()["native_customer_id"] == str(owner)
            assert [item["id"] for item in estimate_view.json()["items"]] == ["estimate-1"]
            assert "Repair access note" in estimate_view.text
            assert "Sibling option" not in estimate_view.text and "total_amount" not in estimate_view.text
            assert estimate_view.json()["unlinked_estimate_count"] == 1 and not estimate_view.json()["missing_location_id"]
            pin = estimate_view.json()["source_manifest_sha256"]
            unassigned = {**query, "expected_pin": pin, "missing_location_id": "true"}
            for lookup in (
                unassigned,
                {"source_customer_id": "customer-1", "location_id": "location-1",
                 "expected_pin": pin, "missing_location_id": "true"},
            ):
                separate = await client.get(estimate_url, params=lookup)
                assert separate.status_code == 200 and separate.json()["missing_location_id"]
                assert separate.json()["location_id"] == "location-1"
                assert [item["id"] for item in separate.json()["items"]] == ["excluded-None"]
                assert "Repair access note" not in separate.text and "excluded-location-2" not in separate.text
            assert (await client.get(estimate_url, params={**query, "missing_location_id": "true"})).status_code == 422
            stale = await client.get(estimate_url, params={**unassigned, "expected_pin": "0" * 64})
            assert stale.status_code == 503 and "Sibling option" not in stale.text
            assert (await client.get(site_url, params=site_query)).status_code == 403
            for change in ({"native_location_id": str(other)}, {"customer_id": str(other)}):
                assert (await client.get(estimate_url, params={**query, **change})).status_code == 404
            for change in ({"location_id": "location-2"}, {"source_customer_id": "customer-1"}):
                assert (await client.get(estimate_url, params={**query, **change})).status_code == 422
            unlinked_query = {**site_query, "missing_location_id": "true"}
            assert (await client.get(site_url, params=unlinked_query)).status_code == 403
            grants.add(JobPermission.READ)
            exact = await client.get(site_url, params=site_query)
            assert exact.status_code == 200 and exact.headers["cache-control"] == "private, no-store"
            assert exact.json()["native_location_id"] == str(site)
            assert exact.json()["source_location_id"] == "location-1"
            assert not exact.json()["locations"] and "Private sibling" not in exact.text
            assert exact.json()["unlinked_job_count"] == 1 and not exact.json()["missing_location_id"]
            assert "Unassigned repair" not in exact.text
            separate = await client.get(site_url, params=unlinked_query)
            assert separate.status_code == 200 and separate.json()["missing_location_id"]
            assert separate.json()["native_location_id"] == str(site)
            assert separate.json()["source_location_id"] == "location-1"
            assert "Original repair" not in separate.text and "Private sibling" not in separate.text
            unlinked, = separate.json()["jobs"]
            assert unlinked["description"] == "Unassigned repair" and unlinked["address"]["source_id"] is None
            record, = exact.json()["jobs"]
            assert record["description"] == "Original repair" and "appointments" not in record
            assert (await client.get(site_url, params={"customer_id": str(other)})).status_code == 404
            for sql in (
                "UPDATE service_locations SET archived_at=1",
                "UPDATE service_location_source_identities SET branch_id='wrong'",
                "UPDATE service_location_source_identities SET source_location_id='unknown'",
                ("INSERT INTO service_location_source_identities SELECT 'other',company_id,branch_id,customer_id,"
                 "'housecall_pro',source_location_id,customer_source_identity_id,'other' "
                 "FROM service_location_source_identities"),
            ):
                with db.begin_nested() as transaction:
                    db.exec_driver_sql(sql)
                    missing = await client.get(site_url, params=unlinked_query)
                    assert missing.status_code in (404, 503) and "Unassigned repair" not in missing.text
                    rejected = await client.get(estimate_url, params=unassigned)
                    assert rejected.status_code in (404, 503) and "Sibling option" not in rejected.text
                    restricted = await client.get(estimate_url, params=query)
                    assert restricted.status_code in (404, 503) and "Repair access note" not in restricted.text
                    denied = await client.get(site_url, params=site_query)
                    assert denied.status_code in (404, 503) and "Original repair" not in denied.text
                    transaction.rollback()
            result = await client.get(url, params=params)
            assert result.status_code == 200 and result.headers["cache-control"] == "private, no-store"
            view = result.json()
            assert view["native_job_id"] == str(job) and view["native_job_number"] == params["job_number"]
            assert view["native_customer_id"] == str(owner) and view["native_location_id"] == str(site)
            assert view["source_job_id"] == "job-1" and view["source_location_id"] == "location-1"
            assert view["attachment_index_unavailable"] and not view["locations"]
            (selected,) = view["jobs"]
            assert selected["description"] == "Original repair" and "appointments" not in selected
            assert "Private sibling" not in result.text
            from_visit = {**params, "appointment_id": str(appointment)}
            assert (await client.get(url, params=from_visit)).status_code == 403
            assert "native_appointment_id" not in view
            grants.add(SchedulingPermission.READ)
            linked = (await client.get(url, params=from_visit)).json()
            assert linked["native_appointment_id"] == str(appointment)
            assert linked["jobs"][0]["source_id"] == "job-1"
            for sql in (
                "UPDATE appointments SET customer_id='other'",
                "UPDATE appointments SET service_location_id='other'",
                "UPDATE appointments SET branch_id='other'",
                "UPDATE appointments SET company_id='other'",
                "UPDATE job_appointment_links SET job_id='other'",
                "DELETE FROM job_appointment_links",
                ("INSERT INTO job_appointment_links SELECT company_id,branch_id,'other',appointment_id "
                 "FROM job_appointment_links"),
            ):
                with db.begin_nested() as transaction:
                    db.exec_driver_sql(sql)
                    denied = await client.get(url, params=from_visit)
                    assert denied.status_code == 404 and "job-1" not in denied.text
                    assert (await client.get(url, params=params)).status_code == 200
                    transaction.rollback()
            assert "appointments" in (await client.get(url, params=params)).json()["jobs"][0]
            for change in ({"job_number": "JOB-001235"}, {"customer_id": str(other)}, {"location_id": str(other)}):
                assert (await client.get(url, params={**params, **change})).status_code == 404
            principal.active_branch.id = other
            assert (await client.get(estimate_url, params=query)).status_code == 403
            assert (await client.get(site_url, params=site_query)).status_code == 403
            assert (await client.get(url, params=params)).status_code == 403
            principal.active_branch.id = branch
            for sql in (
                "UPDATE service_locations SET archived_at=1",
                "UPDATE customers SET archived_at=1",
                "UPDATE service_location_source_identities SET source_location_id='moved'",
                "UPDATE customer_source_identities SET source_customer_id='customer-other'",
                f"UPDATE {bindings} SET branch_id='wrong'",
                (f"INSERT INTO {bindings} SELECT 'other', company_id,branch_id,customer_id,'housecall_pro',"
                f"source_job_id,customer_source_identity_id,service_location_id,service_location_source_identity_id FROM {bindings}"),
            ):
                with db.begin_nested() as transaction:
                    db.exec_driver_sql(sql)
                    denied = await client.get(url, params=params)
                    assert denied.status_code in (404, 503) and "job-1" not in denied.text
                    transaction.rollback()
            assert (await client.get(url, params=params)).status_code == 200
