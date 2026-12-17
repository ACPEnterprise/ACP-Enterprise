"""Exercise the actual offline conversion and application reader without a database."""

import importlib.util
import json
from pathlib import Path
from uuid import uuid4

import pytest
from app.operational_migration.hcp_customer_source_history import (
    HcpCustomerSourceHistoryError,
    project_customer_source_history,
    search_customer_source_history,
)

script = Path(__file__).resolve().parents[3] / "scripts/hcp_customer_history_stage.py"
spec = importlib.util.spec_from_file_location("history_stage", script)
assert spec and spec.loader
stage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage)


def put(path: Path, value: object) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(value).encode()
    path.write_bytes(body)
    return stage.sha(body)


@pytest.fixture
def inputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request):
    old, current = tmp_path / "earlier", tmp_path / "current"
    jobs = [
        {"id": name, "company_id": "provider", "customer": {"id": owner}}
        for name, owner in (("one", "known"), ("two", "absent"), ("three", "known"))
    ]
    listed = {"id": "known", "company_id": "provider", "display_name": "Listed"}
    detail = {"id": "absent", "company_id": "provider", "display_name": "Earlier Only"}
    key = stage.sha(b"absent")
    pin = put(old / f"raw/customer-details-referenced-not-listed/{key}.json", detail)
    closure = put(
        old / "reconciliation/referenced-customer-closure-safe.json",
        {
            "results": [
                {
                    "customer_native_id_sha256": key,
                    "response_sha256": pin,
                    "http_status": 200,
                }
            ]
        },
    )
    prior_owner = {**listed, "id": "previous", "display_name": "Previous owner"}
    prior_jobs = [*jobs[:2], {**jobs[2], "customer": prior_owner}]
    job_page = put(old / "raw/jobs/page-0001.json", {"jobs": prior_jobs})
    customer_page = put(
        old / "raw/customers/page-0001.json",
        {
            "customers": [
                {
                    **listed,
                    "first_name": "Earlier",
                    "last_name": "Surname",
                    "home_number": "7275550199",
                },
                prior_owner,
            ]
        },
    )
    estimate_page = put(
        old / "raw/estimates/page-0001.json",
        {
            "estimates": [
                {
                    "id": "est",
                    "address": {"id": "Bay-A", "street": "81 Bay St"},
                    "customer": listed,
                    "company_id": "provider",
                    "options": [
                        {
                            "id": "o",
                            "status": "pending",
                            "notes": getattr(request, "param", [{"id": "n", "content": "Original terms"}]),
                        }
                    ],
                },
                {
                    "id": "other",
                    "customer": prior_owner,
                    "company_id": "provider",
                    "options": [{"id": "old", "name": "Previous private scope"}],
                },
            ]
        },
    )
    invoice_page = put(
        old / "raw/invoices/page-0001.json",
        {
            "invoices": [
                {
                    "id": "invoice",
                    "job_id": "one",
                    "amount": 300,
                    "due_amount": 0,
                    "payments": [
                        {"id": "receipt", "status": "succeeded", "amount": 300}
                    ],
                    "items": [{"id": "line", "amount": 300}],
                }
            ]
        },
    )
    collection = put(
        old / "collection-manifest.json",
        {
            "acquisition_completed_at": "2026-01-01T00:00:00Z",
            "collections": {
                "customers": {"page_sha256s": [customer_page]},
                "estimates": {"page_sha256s": [estimate_page]},
                "invoices": {"page_sha256s": [invoice_page]},
                "jobs": {"page_sha256s": [job_page]},
            },
        },
    )
    artifacts = []
    for name in ("one", "two", "three"):
        digest = stage.sha(name.encode())
        error = {"native_job_id": name, "http_status": 400, "response": None}
        response = {"appointments": [{"id": "prior"}]} if name == "one" else error
        if name == "two":
            response = {**error, "http_status": "retry_exhausted"}
        original = put(old / f"raw/job-appointments-2023-plus/{digest}.json", response)
        retry = (
            put(old / f"raw/job-appointments-retry/{digest}.json", error)
            if name == "two"
            else None
        )
        artifacts.append(
            {
                "job_identity_sha256": digest,
                "http_status": 200 if name == "one" else 400,
                "response_sha256": original,
                "effective_retry_sha256": retry,
            }
        )
    appointments = put(
        old / "relationship-appointments-manifest.json", {"artifacts": artifacts}
    )
    earlier = put(
        old / "acquisition-package-manifest.json",
        {
            "request_methods": ["GET"],
            "collection_manifest_sha256": collection,
            "referenced_customer_closure_sha256": closure,
            "appointments_manifest_sha256": appointments,
        },
    )
    families = {}
    for family, rows in (
        ("customers", [{**listed, "notes": "Café stairwell", "addresses": [
            {"id": "Bay-A", "street": "81 Bay St", "city": "Largo"},
            {"id": "Bay-B", "street": "81 Bay St", "city": "Largo"},
        ]}]),
        ("jobs", jobs),
        (
            "estimates",
            [
                {"id": key, "customer": listed, "company_id": "provider",
                 **({"address": {"id": "Bay-B", "street": "81 Bay St"}} if key == "est" else {})}
                for key in ("est", "other")
            ],
        ),
        ("invoices", [{"id": "invoice", "job_id": "one"}]),
    ):
        digest = put(current / f"raw/{family}/page-0001.json", {family: rows})
        families[family] = {
            "method": "GET",
            "complete_pagination": True,
            "page_count": 1,
            "object_count": len(rows),
            "pages": [
                {
                    "file": "page-0001.json",
                    "sha256": digest,
                    "count": len(rows),
                    "status": 200,
                }
            ],
        }
    visit = put(
        current / "raw/appointments/job-one.json", {"appointments": [{"id": "current"}]}
    )
    families["appointments"] = {
        "parent_job_count": 1,
        "object_count": 1,
        "results": [
            {
                "file": "job-one.json",
                "job_id": "one",
                "status": 200,
                "count": 1,
                "sha256": visit,
            }
        ],
    }
    latest = put(
        current / "current-source-manifest.json",
        {
            "policy": "GET_ONLY",
            "completed_at": "2026-02-01T00:00:00Z",
            "contract": "hcp-current-provider-acquisition/v1",
            "families": families,
        },
    )
    monkeypatch.setattr(stage, "CURRENT", latest)
    monkeypatch.setattr(stage, "EARLIER", earlier)
    monkeypatch.setattr(
        stage,
        "EXPECTED",
        {
            "customers": 1,
            "estimates": 2,
            "earlier_estimates": 2,
            "changed_estimates": 1,
            "held_estimate_parents": 1,
            "invoices": 1,
            "jobs": 3,
            "earlier_jobs": 3,
            "earlier_invoices": 1,
            "changed_invoices": 1,
            "earlier_customers": 2,
            "earlier_listed": 2,
            "changed_contacts": 1,
            "earlier_unlisted_details": 1,
            "current_visit_parents": 1,
            "earlier_visit_parents": 1,
            "current_visits": 1,
            "earlier_visits": 1,
            "failed_direct": 1,
            "failed_retry": 1,
        },
    )
    return (
        old,
        current,
        {
            "provider_company_id": "provider",
            "company_id": str(uuid4()),
            "branch_id": str(uuid4()),
            "application_sha": "a" * 40,
        },
    )


def test_stage_replays_earlier_records_and_keeps_failure_separate(
    tmp_path: Path, inputs
) -> None:
    old, current, authority = inputs
    out = tmp_path / "projection"
    check = stage.stage(old, current)
    assert not out.exists() and "derived_sha256" not in check
    receipt = stage.stage(old, current, out, authority)
    company = authority["company_id"]
    found = search_customer_source_history(
        out, query="Earlier Only", expected_company_id=company
    )
    assert found["source_manifest_sha256"] == receipt["derived_sha256"]
    assert found["items"][0]["source_customer_id"] == "absent"
    history = project_customer_source_history(
        out, source_customer_id="absent", expected_company_id=company
    )
    assert history["historical_contact"] is None and history["appointments"] == []
    (held,) = history["held_appointment_attempts"]
    assert held["source_job_id"] == "two" and held["retry_response_sha256"]
    assert held["request_timestamp"] is None
    known = project_customer_source_history(
        out, source_customer_id="known", expected_company_id=company
    )
    for query in ("Earlier Surname", "(727) 555-0199"):
        (hit,) = search_customer_source_history(
            out, query=query, expected_company_id=company
        )["items"]
        assert hit["source_customer_id"] == "known" and hit["display_name"] == "Listed"
        assert "7275550199" not in json.dumps(hit)
        assert "matching_channels" not in hit
        assert hit.get("earlier_matching_channels", []) == (["home_number"] if query.startswith("(") else [])
    assert known["earlier_contact"]["home_number"] == "7275550199"
    assert "home_number" not in known["historical_contact"]
    (version,) = known["earlier_invoice_versions"]
    assert version["disposition"] == "EARLIER_CHANGED_VERSION"
    assert version["invoice"]["amount_cents"] == 300
    assert version["invoice"]["payments"][0]["source_id"] == "receipt"
    assert len(known["invoices"]) == 1 and not known["invoices"][0]["payments"]
    assert known["appointments"][0]["source_id"] == "current"
    assert known["earlier_appointment_versions"][0]["source_id"] == "prior"
    (version,) = known["earlier_estimate_versions"]
    assert version["estimate"]["options"][0]["notes"][0]["content"] == "Original terms"
    assert "Previous private scope" not in json.dumps(known)
    previous = project_customer_source_history(
        out, source_customer_id="previous", expected_company_id=company
    )
    assert previous["historical_contact"] is None
    assert previous["held_appointment_attempts"][0]["source_job_id"] == "three"
    (held_version,) = previous["earlier_estimate_versions"]
    assert (
        held_version["disposition"] == "HELD_PARENT_CHANGED"
        and "estimate" not in held_version
    )
    assert (
        search_customer_source_history(
            out, query="Previous owner", expected_company_id=company
        )["match_count"]
        == 1
    )
    assert all(
        path.stat().st_mode & 0o077 == 0 for path in out.rglob("*") if path.is_file()
    )
    assert stage.stage(old, current) == check


def test_stage_rejects_wrong_provider_and_tampered_retry(
    tmp_path: Path, inputs
) -> None:
    old, current, authority = inputs
    with pytest.raises(ValueError, match="provider binding"):
        stage.stage(
            old,
            current,
            tmp_path / "private",
            {**authority, "provider_company_id": "other"},
        )
    next((old / "raw/job-appointments-retry").glob("*.json")).write_text("{}")
    with pytest.raises(ValueError, match="digest"):
        stage.stage(old, current)


def test_reader_rejects_changed_failure_index(tmp_path: Path, inputs) -> None:
    old, current, authority = inputs
    out = tmp_path / "fresh"
    stage.stage(old, current, out, authority)
    (out / "reconciliation/held-earlier-appointment-failures.json").write_text("[]")
    with pytest.raises(HcpCustomerSourceHistoryError, match="hold_index_mismatch"):
        search_customer_source_history(out, expected_company_id=authority["company_id"])


def test_cli_requires_scoped_fresh_output_and_matching_application(
    tmp_path: Path,
    inputs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    old, current, authority = inputs
    out = tmp_path / "bundle"
    token = tmp_path / "authority.json"
    authority.update(
        contract="hcp-customer-history-stage-authority/v1",
        earlier_sha256=stage.EARLIER,
        current_sha256=stage.CURRENT,
    )
    digest = put(token, authority)
    token.chmod(0o600)
    tmp_path.chmod(0o700)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "stage",
            "--current",
            str(current),
            "--earlier",
            str(old),
            "--output",
            str(out),
            "--authority",
            str(token),
            "--authority-sha256",
            digest,
        ],
    )
    monkeypatch.setattr(stage.subprocess, "check_output", lambda *a, **kw: "b" * 40)
    with pytest.raises(ValueError, match="revision mismatch"):
        stage.main()
    assert not out.exists()
    monkeypatch.setattr(
        stage.subprocess,
        "check_output",
        lambda cmd, **kw: "a" * 40 if cmd[1] == "rev-parse" else b"",
    )
    assert stage.main() == 0
    with pytest.raises(ValueError, match="fresh output"):
        stage.main()
    assert out.stat().st_mode & 0o777 == 0o700


def test_reassigned_invoice_withholds_earlier_payment(tmp_path, inputs, monkeypatch):
    old, current, authority = inputs
    page = current / "raw/jobs/page-0001.json"
    data = json.loads(page.read_bytes())
    data["jobs"][0]["customer"] = {"id": "absent"}
    manifest = current / "current-source-manifest.json"
    latest = json.loads(manifest.read_bytes())
    latest["families"]["jobs"]["pages"][0]["sha256"] = put(page, data)
    monkeypatch.setattr(stage, "CURRENT", put(manifest, latest))
    stage.EXPECTED["held_invoice_parents"] = stage.EXPECTED.pop("changed_invoices")
    out = tmp_path / "projection"
    stage.stage(old, current, out, authority)

    def read(owner):
        return project_customer_source_history(
            out, source_customer_id=owner, expected_company_id=authority["company_id"]
        )

    (held,) = read("known")["earlier_invoice_versions"]
    assert held["disposition"] == "HELD_PARENT_CHANGED" and "invoice" not in held
    assert not read("absent")["earlier_invoice_versions"]
    assert "receipt" not in json.dumps(read("absent")["invoices"])


def test_earlier_invoice_tamper(tmp_path, inputs):
    old, current, authority = inputs
    out = tmp_path / "projection"
    stage.stage(old, current, out, authority)
    next((out / "raw/earlier-invoices").glob("*.json")).write_text("{}")
    with pytest.raises(
        HcpCustomerSourceHistoryError, match="earlier_invoice_evidence_mismatch"
    ):
        project_customer_source_history(
            out, source_customer_id="known", expected_company_id=authority["company_id"]
        )


@pytest.mark.parametrize("case", ["pin", "manifest", "holds", "overlay"])
def test_recheck_history_generation_after_cache(tmp_path, inputs, monkeypatch, case):
    from app.core.config import settings

    old, current, authority = inputs
    out = tmp_path / "projection"
    receipt = stage.stage(old, current, out, authority)

    def lookup():
        return project_customer_source_history(
            out, source_customer_id="known", expected_company_id=authority["company_id"]
        )

    assert lookup()["source_manifest_sha256"] == receipt["derived_sha256"]
    if case == "pin":
        monkeypatch.setattr(settings, "hcp_source4_manifest_sha256", "a" * 64)
        reason = "history_generation_mismatch"
    elif case == "manifest":
        p = out / "current-source-manifest.json"
        put(p, {**json.loads(p.read_bytes()), "application_sha": "b" * 40})
        reason = "derived_manifest_mismatch"
    elif case == "holds":
        (out / "reconciliation/unlinked-invoices.json").write_text("[{}]")
        reason = "unlinked_invoice_index_mismatch"
    else:
        put(out / "operational-acquisition-manifest.json", {"artifacts": []})
        reason = "unexpected_history_overlay"
    with pytest.raises(HcpCustomerSourceHistoryError, match=reason):
        lookup()


def test_intelligence_exception_export_is_stable_private_and_separate(
    inputs, tmp_path, monkeypatch
):
    old, current, _ = inputs
    source = script.with_name("hcp_crm_exceptions.py")
    monkeypatch.syspath_prepend(str(script.parent))
    monkeypatch.setitem(__import__("sys").modules, "hcp_customer_history_stage", stage)
    loader = importlib.util.spec_from_file_location("exceptions_cli", source)
    export = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(export)
    packet = export.build(old, current)
    assert packet == export.build(old, current)
    assert packet["counts"]["APPOINTMENT_LOOKUP_FAILED"] == 2
    assert packet["counts"]["MISSING_CURRENT_CUSTOMER"] == 2
    assert packet["counts"]["CUSTOMER_PARENT_CHANGED"] == 2
    assert packet["counts"]["CONTACT_CHANGED"] == 1
    assert all(
        row["authority"] == "REVIEW_ONLY" and not row["blocks_ordinary_crm"]
        for row in packet["cases"]
    )
    assert len({case["case_id"] for case in packet["cases"]}) == len(packet["cases"])
    tmp_path.chmod(0o700)
    out = tmp_path / "intelligence.json"
    pin = export.publish(packet, out)
    assert stage.sha(out.read_bytes()) == pin and out.stat().st_mode & 0o777 == 0o400
    for private in (
        "7275550199",
        "Earlier Surname",
        "Original terms",
        '"known"',
        '"previous"',
    ):
        assert private not in out.read_text()
    with pytest.raises(ValueError):
        export.publish(packet, out)
    queue = export.Exceptions()
    for key in ("one", "two"):
        queue.observe(
            stage.CURRENT,
            "customers",
            "a" * 64,
            {"id": key, "email": "shared@example.org", "work_number": "7275550189"},
        )
    cases = queue.finish()
    assert len(cases) == 2 and {row["facts"]["channel"] for row in cases} == {
        "email",
        "phone",
    }
    assert "shared@example.org" not in json.dumps(cases)

    names = export.Exceptions()
    for key, label in (("unknown", " "), ("business", "Acme")):
        names.observe(stage.CURRENT, "customers", "b" * 64, {
            "id": key, "company_id": "provider", "company_name": "Provider Name", "company": label,
        })
    (missing,) = names.finish()
    assert missing["reason"] == "CUSTOMER_NAME_MISSING" and not missing["blocks_ordinary_crm"]
    assert "Provider Name" not in json.dumps(missing) and "unknown" not in json.dumps(missing)

    gaps = export.Exceptions()
    for acq in (stage.EARLIER, stage.CURRENT):
        gaps.observe(acq, "jobs", "b" * 64, {
            "id": "private-job", "customer": {"id": "private-owner"}, "address": {"type": "service"},
        })
        gaps.observe(acq, "customers", "a" * 64, {
            "id": "private-owner", "addresses": [
                {"id": "private-site", "street": "private-street", "city": " "},
                {"id": "complete", "address": "private-street", "city": "Largo"},
            ],
        })
    cases = {case["reason"]: case for case in gaps.finish()}
    assert set(cases) == {"JOB_ADDRESS_INCOMPLETE", "CUSTOMER_ADDRESS_INCOMPLETE", "JOB_LOCATION_ID_MISSING"}
    assert len(cases["JOB_LOCATION_ID_MISSING"]["evidence"]) == 2
    assert cases["JOB_LOCATION_ID_MISSING"]["facts"] == {}
    assert cases["JOB_ADDRESS_INCOMPLETE"]["facts"] == {"missing": ["street", "city"]}
    assert cases["CUSTOMER_ADDRESS_INCOMPLETE"]["facts"] == {
        "missing": ["city"], "location_sha256": stage.sha(b"private-site"),
    }
    assert "private-" not in json.dumps(cases)
    assert all(not case["blocks_ordinary_crm"] for case in cases.values())

    locations = export.Exceptions()
    for acq, owner, ids in (
        (stage.EARLIER, "before", ["transferred", "absent"]),
        (stage.CURRENT, "after", ["transferred"]),
        (stage.EARLIER, "unchanged", ["same"]),
        (stage.CURRENT, "unchanged", ["same", "new"]),
    ):
        locations.observe(
            acq,
            "customers",
            "a" * 64 if acq == stage.EARLIER else "b" * 64,
            {"id": owner, "addresses": [{"id": key} for key in ids]},
        )
    changes = {
        row["reason"]: row
        for row in locations.finish()
        if row["reason"].startswith("LOCATION_")
    }
    assert set(changes) == {"LOCATION_PARENT_CHANGED", "LOCATION_NOT_OBSERVED_LATER"}
    moved = changes["LOCATION_PARENT_CHANGED"]
    assert moved["facts"]["location_sha256"] == stage.sha(b"transferred")
    assert {ref["acquisition_sha256"] for ref in moved["evidence"]} == {
        stage.CURRENT,
        stage.EARLIER,
    }
    missing = changes["LOCATION_NOT_OBSERVED_LATER"]
    assert missing["facts"]["compared_acquisition_sha256"] == stage.CURRENT
    assert "transferred" not in json.dumps(changes)
    assert all(not row["blocks_ordinary_crm"] for row in changes.values())


@pytest.mark.asyncio
async def test_history_http_journey_with_scoped_permissions(
    inputs, tmp_path, monkeypatch
):
    """Run the source converter, binding SQL and CRM reads with synthetic identities."""
    from types import SimpleNamespace
    from uuid import UUID

    import httpx
    from app.core.config import settings
    from app.customers.files import archives, captions, files, links
    from app.customers.files import router as files_router
    from app.database.session import get_database_session
    from app.operational_migration.product_router import router
    from app.platform.permissions.codes import (
        CustomerPermission,
        EstimatePermission,
        InvoicePermission,
        JobPermission,
        PaymentPermission,
        SchedulingPermission,
    )
    from app.platform.permissions.dependencies import get_authorization_context
    from fastapi import FastAPI
    from sqlalchemy import create_engine

    old, current, authority = inputs
    root = tmp_path / "staged"
    receipt = stage.stage(old, current, root, authority)
    monkeypatch.setattr(settings, "hcp_source4_evidence_root", str(root))
    monkeypatch.setattr(
        settings, "hcp_source4_manifest_sha256", receipt["derived_sha256"]
    )
    monkeypatch.setattr(settings, "hcp_historical_attachment_root", None)
    company = UUID(authority["company_id"])
    branch = UUID(authority["branch_id"])
    native = uuid4()
    grants = {CustomerPermission.READ}
    principal = SimpleNamespace(
        company=SimpleNamespace(id=company),
        user=SimpleNamespace(id=uuid4()),
        active_branch=SimpleNamespace(id=branch, company_id=company),
        authorized_branch_ids={branch},
        has_permission=grants.__contains__,
    )

    async def context():
        return principal

    app = FastAPI()
    app.include_router(router)
    app.include_router(files_router, prefix="/api/v1/customers")
    app.dependency_overrides[get_authorization_context] = context
    base = "/api/v1/migration/source-history/customers"
    with create_engine("sqlite://").connect() as conn:
        conn.exec_driver_sql("CREATE TABLE customers (id,company_id,archived_at)")
        files.create(conn)
        links.create(conn)
        captions.create(conn)
        archives.create(conn)
        conn.exec_driver_sql(
            "CREATE TABLE customer_source_identities "
            "(customer_id,company_id,branch_id,source_system,source_customer_id)"
        )
        conn.exec_driver_sql(
            "INSERT INTO customers VALUES (?,?,NULL)", (native.hex, company.hex)
        )
        conn.exec_driver_sql(
            "INSERT INTO customer_source_identities VALUES (?,?,?,?,?)",
            (native.hex, company.hex, branch.hex, "housecall_pro_source4", "known"),
        )

        class OfflineSession:
            async def execute(self, statement):
                return conn.execute(statement)

            async def scalar(self, statement):
                return conn.scalar(statement)

            async def scalars(self, statement):
                return conn.scalars(statement)

        async def database():
            return OfflineSession()

        app.dependency_overrides[get_database_session] = database
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://fixture"
        ) as client:
            directory = await client.get(base, params={"query": "(727) 555-0199"})
            assert directory.status_code == 200
            assert directory.headers["cache-control"] == "private, no-store"
            (match,) = directory.json()["items"]
            assert match["native_customer_id"] == str(native)
            assert "7275550199" not in directory.text
            for location, ids in (("Bay-A", ["Bay-A"]), ("81 Bay Street", ["Bay-A", "Bay-B"])):
                response = await client.get(base, params={"query": "(727) 555-0199", "location_query": location})
                assert response.status_code == 200 and "7275550199" not in response.text
                (match,) = response.json()["items"]
                assert match["native_customer_id"] == str(native)
                assert match["matching_sites"] == [{"id": key, "address": "81 Bay St, Largo"} for key in ids]
                assert match["earlier_matching_channels"] == ["home_number"]
            linked = f"{base}/{native}"
            prior = f"{base}/by-source/absent"
            assert (await client.get(linked)).status_code == 403
            service = "/api/v1/migration/source-history/service"
            work = f"{service}?customer_id={native}"
            assert (await client.get(work)).status_code == 403
            notes = "/api/v1/migration/source-history/notes/search"
            assert (await client.post(notes, json={"term": "cafe"})).status_code == 403
            lookup = f"{service}/search"
            assert (await client.post(lookup, json={"term": "one"})).status_code == 403
            estimates = "/api/v1/migration/source-history/estimates/search"
            assert (await client.post(estimates, json={"term": "est"})).status_code == 403
            customer_estimates = "/api/v1/migration/source-history/estimates"
            native_params = {"customer_id": str(native)}
            assert (await client.get(customer_estimates, params=native_params)).status_code == 403
            grants.add(EstimatePermission.READ)
            details = await client.get(customer_estimates, params=native_params)
            assert details.status_code == 200 and details.headers["cache-control"] == "private, no-store"
            record = details.json()
            assert record["native_customer_id"] == str(native) and record["source_customer_id"] == "known"
            assert record["withheld"] == 0 and len(record["items"]) == 2
            est = next(row for row in record["items"] if row["id"] == "est")
            assert est["options"] == [] and est["earlier"]["options"][0]["notes"] == ["Original terms"]
            assert "Previous private scope" not in details.text and "amount_cents" not in details.text
            by_source = {"source_customer_id": "known", "expected_pin": record["source_manifest_sha256"]}
            for identity in (by_source, native_params):
                old_site = await client.get(customer_estimates, params={**identity, "location_id": "Bay-A"})
                assert old_site.json()["location_id"] == "Bay-A" and "Bay-B" not in old_site.text
                (prior_version,) = old_site.json()["items"]
                assert prior_version["earlier_cutoff"] == est["earlier"]["cutoff"]
                assert prior_version["location_id"] == "Bay-A" and "Original terms" in old_site.text
                new_site = await client.get(customer_estimates, params={**identity, "location_id": "Bay-B"})
                (current_version,) = new_site.json()["items"]
                assert current_version["location_id"] == "Bay-B" and "earlier" not in current_version
                assert "Original terms" not in new_site.text and "Bay-A" not in new_site.text
                other = await client.get(customer_estimates, params={**identity, "location_id": "bay-a"})
                assert other.json()["items"] == []
                assert (await client.get(customer_estimates, params={**identity, "location_id": ""})).status_code == 422
            previous = {"source_customer_id": "previous", "expected_pin": record["source_manifest_sha256"]}
            held = await client.get(customer_estimates, params=previous)
            assert held.json()["items"] == [] and held.json()["withheld"] == 1
            assert "Previous private scope" not in held.text and "native_customer_id" not in held.json()
            for params in ({**previous, **native_params}, {"source_customer_id": "previous"}, {}):
                assert (await client.get(customer_estimates, params=params)).status_code == 422
            stale = await client.get(customer_estimates, params={**previous, "expected_pin": "0" * 64})
            assert stale.status_code == 503 and "Original terms" not in stale.text
            matches = await client.post(estimates, json={"term": "est"})
            assert matches.headers["cache-control"] == "private, no-store"
            (hit,) = matches.json()["items"]
            assert hit["id"] == "est" and hit["native_customer_id"] == str(native)
            assert "options" not in hit and "Original terms" not in matches.text
            pick = {
                "term": "est", "selected": "est", "selected_customer": "known",
                "expected_pin": matches.json()["source_manifest_sha256"],
            }
            assert (await client.post(estimates, json=pick)).json()["items"][0]["options"] == []
            for wrong in ({"page": 2}, {"selected_customer": "absent"}, {"expected_pin": "0" * 64},
                          {"selected": "other"}, {"location_query": "Main"}, {"customer_query": "absent"}):
                rejected = await client.post(estimates, json={**pick, **wrong})
                assert rejected.status_code == 503 and "options" not in rejected.text
            past = {**pick, "term": "Original terms"}
            lookup_body = {"term": "Original terms"}
            prior_result = await client.post(estimates, json=lookup_body)
            (summary,) = prior_result.json()["items"]
            assert "Original terms" not in prior_result.text and summary["id"] == "est"
            cutoff = summary["earlier_cutoff"]
            assert cutoff == est["earlier"]["cutoff"]
            assert (await client.post(estimates, json=past)).status_code == 503
            past["expected_cutoff"] = cutoff
            detail = await client.post(estimates, json=past)
            assert detail.json()["items"][0]["options"][0]["notes"] == ["Original terms"]
            for change in ({"term": "est"}, {"expected_cutoff": "other"}, {"selected_customer": "previous"}):
                mismatch = await client.post(estimates, json={**past, **change})
                assert mismatch.status_code == 503 and "Original terms" not in mismatch.text
            by_id = await client.post(estimates, json={**past, "term": "est", "earlier_only": True})
            assert by_id.json()["items"] == detail.json()["items"]
            disputed = await client.post(estimates, json={"term": "Previous private scope"})
            assert disputed.json()["items"] == []

            async def check_site_lookup(endpoint):
                invalid = {"location_id": "site", "missing_location_id": True}
                assert (await client.post(endpoint, json=invalid)).status_code == 422
                assert (await client.post(endpoint, json={"location_id": "absent"})).json()["items"] == []
                missing = await client.post(endpoint, json={"missing_location_id": True})
                rows = missing.json()["items"]
                assert rows and all(row["source_location_id"] is None for row in rows)

            await check_site_lookup(estimates)
            grants.remove(EstimatePermission.READ)
            assert (await client.post(estimates, json=pick)).status_code == 403
            grants.add(JobPermission.READ)
            by_phone = {"customer_query": "(727) 555-0199"}
            assert not (await client.post(lookup, json={**by_phone, "location_query": "unrelated"})).json()["items"]
            filtered = await client.post(lookup, json=by_phone)
            assert {row["id"] for row in filtered.json()["items"]} == {"one", "three"}
            assert not (await client.post(lookup, json={**by_phone, "term": "two"})).json()["items"]
            await check_site_lookup(lookup)
            result = await client.post(lookup, json={"term": "one", **by_phone})
            assert result.headers["cache-control"] == "private, no-store"
            assert next(row for row in result.json()["items"] if row["id"] == "one")["native_customer_id"] == str(native)
            unlinked = await client.post(lookup, json={"term": "two"})
            other = next(row for row in unlinked.json()["items"] if row["id"] == "two")
            assert other["native_customer_id"] is None and other["native_link_status"] == "unlinked"
            assert other["customer_evidence_disposition"] == "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"
            assert ("one", "known") in {
                (row["id"], row["customer_id"]) for row in result.json()["items"]
            }
            assert (await client.get(service)).status_code == 422
            assert (await client.get(work + "&source_customer_id=known")).status_code == 422
            response = await client.get(work)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "private, no-store"
            view = response.json()
            assert view["native_customer_id"] == str(native)
            assert view["source_customer_id"] == "known"
            assert {row["source_id"] for row in view["jobs"]} == {"one", "three"}
            assert all("appointments" not in row for row in view["jobs"])
            assert "Original terms" not in response.text and "invoice" not in response.text
            assert view["attachment_index_unavailable"]
            assert "scheduled_date" not in result.text
            visits = await client.post(lookup, json={"term": "current"})
            assert visits.json()["items"] == []
            restricted = await client.get(service, params={"source_customer_id": "absent"})
            assert restricted.status_code == 200 and "earlier_lookup" not in restricted.text
            grants.add(SchedulingPermission.READ)
            scoped = await client.get(work)
            assert "earlier_lookup" not in scoped.text
            previous = await client.get(service, params={"source_customer_id": "previous"})
            assert previous.json()["unlinked_earlier_lookup_count"] == 1
            assert "three" not in previous.text and "retry_failed" not in previous.text
            visits = await client.post(lookup, json={"term": "current"})
            (hit,) = visits.json()["items"]
            assert hit["id"] == "one" and hit["native_customer_id"] == str(native)
            other = await client.get(service, params={"source_customer_id": "absent"})
            assert other.status_code == 200
            assert "native_customer_id" not in other.json()
            assert other.json()["customer_evidence_disposition"] == "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"
            assert "Earlier Only" not in other.text
            (job,) = other.json()["jobs"]
            assert job["source_id"] == "two" and job["appointments"] == []
            failure = job["earlier_lookup_failure"]
            assert set(failure) == {"cutoff", "retry_failed"}
            assert failure["retry_failed"] and failure["cutoff"]
            assert "response_sha256" not in other.text and "request_timestamp" not in other.text
            assert (await client.get(linked)).status_code == 403
            grants.difference_update({JobPermission.READ, SchedulingPermission.READ})
            grants.update(
                {
                    EstimatePermission.READ,
                    InvoicePermission.READ,
                    PaymentPermission.READ,
                }
            )
            assert (await client.post(notes, json={**by_phone, "location_query": "Main"})).status_code == 422
            result = await client.post(notes, json=by_phone)
            assert result.headers["cache-control"] == "private, no-store"
            assert "stairwell" not in result.text
            (hit,) = result.json()["items"]
            assert hit["id"] == "known" and hit["native_customer_id"] == str(native)
            pick = {**by_phone, "selected": "known", "expected_pin": result.json()["source_manifest_sha256"],
                    "term": "cafe"}
            for override in ({"customer_query": "absent"}, {"expected_pin": "f" * 64}, {"page": 2}, {"selected": "absent"}):
                denied = await client.post(notes, json={**pick, **override})
                assert denied.status_code == 503 and "stairwell" not in denied.text
            note = await client.post(notes, json=pick)
            assert note.json()["items"][0]["content"] == "Café stairwell"
            detail = await client.get(linked)
            assert detail.status_code == 200
            assert detail.json()["source_customer_id"] == "known"
            assert detail.json()["earlier_contact"]["home_number"] == "7275550199"
            earlier = await client.get(base, params={"query": "Earlier Only"})
            assert earlier.json()["items"][0]["native_customer_id"] is None
            historical = await client.get(prior)
            assert historical.status_code == 200
            assert historical.json()["historical_contact"] is None
            assert (
                historical.json()["held_appointment_attempts"][0]["request_timestamp"]
                is None
            )
            assert (await client.get(f"{base}/{uuid4()}")).status_code == 409
            assert detail.json()["attachment_index_unavailable"] is True
            custody = tmp_path / "media"
            custody.mkdir()
            document = b"%PDF-1.4\nimported\n%%EOF"
            (custody / "body.bin").write_bytes(document)
            media = {
                "contract": "hcp-attachment-custody-manifest/v1",
                "company_id": str(company),
                "branch_id": str(branch),
                "provider_company_id": authority["provider_company_id"],
                "application_sha": authority["application_sha"],
                "count": 1,
                "total_bytes": len(document),
                "conflicts": [],
                "attachments": [
                    {
                        "source_id": "permit",
                        "job_id": "one",
                        "customer_id": "known",
                        "artifact": "body.bin",
                        "file_name": "fixture.pdf",
                        "file_type": "application/pdf",
                        "status": "RECOVERED",
                        "size_bytes": len(document),
                        "content_sha256": stage.sha(document),
                    }
                ],
            }
            media["digest"] = stage.sha(stage.encode(media))
            manifest = custody / "attachment-custody-manifest.json"
            pin = put(manifest, media)
            monkeypatch.setattr(
                settings, "hcp_historical_attachment_root", str(custody)
            )
            monkeypatch.setattr(
                settings, "hcp_historical_attachment_manifest_sha256", pin
            )
            download_path = "/api/v1/migration/source-history/attachments/permit"
            original = manifest.read_bytes()
            manifest.write_bytes(original + b" ")
            for path in (linked, prior):
                partial = await client.get(path)
                assert partial.status_code == 200
                assert partial.json()["attachment_index_unavailable"] is True
                assert partial.json()["jobs"]
                assert all(not job["attachments"] for job in partial.json()["jobs"])
                assert "fixture.pdf" not in partial.text
            assert (await client.get(download_path)).status_code == 503
            manifest.write_bytes(original)
            recovered = (await client.get(linked)).json()
            assert not recovered.get("attachment_index_unavailable")
            (file,) = [file for job in recovered["jobs"] for file in job["attachments"]]
            assert file["view_url"] == download_path and file["body_available"]
            assert (await client.get(download_path)).content == document
            deferred = (await client.get(linked, params={"defer_files": True})).json()
            (key,) = [item["verification_key"] for job in deferred["jobs"] for item in job["attachments"]]
            for grant in (PaymentPermission.READ, InvoicePermission.READ, EstimatePermission.READ):
                grants.remove(grant)
                for query in ({}, {"verification_key": key}):
                    denied = await client.get(download_path, params=query)
                    assert denied.status_code == 403 and "fixture.pdf" not in denied.text
                    assert denied.headers["cache-control"] == "private, no-store"
                grants.add(grant)
            grants.remove(PaymentPermission.READ)
            assert (await client.get(prior)).status_code == 403
            assert (await client.get(base)).status_code == 200
            file_search = "/api/v1/migration/source-history/files/search?filename=fixture"
            assert (await client.get(file_search)).status_code == 403
            grants.add(JobPermission.READ)
            assert (await client.get(download_path, params={"verification_key": key})).content == document
            # A warm directory cache cannot authorize a file after the job page changes.
            page = next((root / "raw/jobs").glob("*.json"))
            sealed = page.read_bytes()
            page.write_bytes(sealed + b" ")
            for params in ({}, {"verification_key": key}):
                stale = await client.get(download_path, params=params)
                assert stale.status_code == 503 and document not in stale.content
                assert stale.headers["cache-control"] == "private, no-store"
            page.write_bytes(sealed)
            assert (await client.get(download_path, params={"verification_key": key})).content == document
            service_view = (await client.get(work)).json()
            assert not service_view["attachment_index_unavailable"]
            assert [item["view_url"] for job in service_view["jobs"] for item in job["attachments"]] == [download_path]
            files_url = file_search.partition("?")[0]
            assert (await client.get(files_url)).status_code == 422
            assert (await client.get(files_url, params={"category": "bad"})).status_code == 422
            photos = await client.get(files_url, params={"category": "photos"})
            assert photos.json()["items"] == []
            docs = await client.get(files_url, params={"category": "documents"})
            assert docs.json()["items"][0]["category"] == "documents"
            assert docs.json()["items"][0]["native_customer_id"] == str(native)
            assert "view_url" not in docs.text
            lookup_by_job = await client.get(files_url, params={"filename": "one"})
            assert lookup_by_job.json()["items"] == docs.json()["items"]
            result = await client.get(file_search)
            assert result.status_code == 200
            assert result.headers["cache-control"] == "private, no-store"
            (candidate,) = result.json()["items"]
            assert candidate["native_customer_id"] == str(native)
            assert candidate["id"] == "permit" and candidate["customer_id"] == "known"
            assert "view_url" not in result.text and "body.bin" not in result.text
            with monkeypatch.context() as local:
                from sqlalchemy.exc import OperationalError

                async def unavailable(self, statement):
                    raise OperationalError("private statement", {}, RuntimeError("internal error"))

                local.setattr(OfflineSession, "execute", unavailable)
                for fallback in (
                    await client.get(file_search), await client.post(lookup, json={"term": "one"}),
                ):
                    assert fallback.status_code == 200 and "private statement" not in fallback.text
                    first = fallback.json()["items"][0]
                    assert first["native_customer_id"] is None and first["native_link_status"] == "unavailable"
                independent = await client.get(file_search + "&verify_id=permit")
                assert independent.json()["items"][0]["attachment"]["view_url"] == download_path
            verified = await client.get(file_search + "&verify_id=permit")
            assert verified.json()["items"][0]["attachment"]["view_url"] == download_path
            grants.add(PaymentPermission.READ)
            principal.active_branch.id = uuid4()
            for path in (base, linked, prior, file_search, work, download_path):
                assert (await client.get(path)).status_code == 403
            principal.active_branch.id = branch
            principal.company.id = uuid4()
            assert (await client.get(linked)).status_code == 403
            principal.company.id = company
            monkeypatch.setattr(settings, "hcp_source4_manifest_sha256", "f" * 64)
            for path in (base, linked, prior, file_search, work, download_path):
                failed = await client.get(path)
                assert failed.status_code == 503
                assert "7275550199" not in failed.text
            # Bad source evidence must not interrupt the native attachment path.
            document = b"%PDF-1.4\nfixture\n%%EOF"
            file_id = uuid4()
            conn.execute(
                files.insert().values(
                    id=file_id,
                    customer_id=native,
                    company_id=company,
                    branch_id=branch,
                    author_user_id=principal.user.id,
                    filename="permit.pdf",
                    media_type="application/pdf",
                    sha256=stage.sha(document),
                    content=document,
                    size_bytes=len(document),
                )
            )
            from app.customers.models import utc_now

            conn.execute(
                captions.insert().values(
                    file_id=file_id, customer_id=native, company_id=company,
                    branch_id=branch, author_user_id=principal.user.id,
                    caption="West fence", version=1, updated_at=utc_now(),
                )
            )
            path = f"/api/v1/customers/{native}/files"
            scope = {"branch_id": str(branch)}
            listing = await client.get(path, params={**scope, "filename": "fence"})
            assert listing.json()["items"][0]["caption"] == "West fence"
            assert listing.status_code == 200
            assert listing.json()["items"][0]["id"] == str(file_id)
            assert listing.json()["items"][0]["location_ids"] == []
            download = await client.get(f"{path}/{file_id}", params=scope)
            assert download.status_code == 200
            assert download.content == document
            assert download.headers["x-content-sha256"] == stage.sha(document)


@pytest.fixture
def case_index_source(inputs, tmp_path, monkeypatch):
    import sys

    old, current, _ = inputs
    monkeypatch.syspath_prepend(str(script.parent))
    monkeypatch.setitem(sys.modules, "hcp_customer_history_stage", stage)
    monkeypatch.delitem(sys.modules, "hcp_crm_exceptions", raising=False)
    loader = importlib.util.spec_from_file_location(
        "case_index", script.with_name("hcp_crm_case_index.py")
    )
    index = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(index)
    packet = index.export.build(old, current)
    tmp_path.chmod(0o700)
    path = tmp_path / "packet.json"
    pin = index.export.publish(packet, path)
    return index, old, current, path, pin


def test_case_index_positions(case_index_source, tmp_path):
    index, old, current, path, pin = case_index_source
    result = index.build(old, current, path, pin)
    assert result == index.build(old, current, path, pin)
    assert result["mutation_authority"] == "none" and not result["blocks_ordinary_crm"]
    assert result["packet_sha256"] == pin and result["selection"] == "all_crm"
    assert len(result["failed_lookups"]) == 2
    assert all(row["request_timestamp"] is None for row in result["failed_lookups"].values())
    assert sorted(entry["manifest_entry"] for entry in result["failed_lookups"].values()) == [1, 2]
    assert sum(bool(row["retry_sha256"]) for row in result["failed_lookups"].values()) == 1
    for case in json.loads(path.read_bytes())["cases"]:
        link = result["cases"][case["case_id"]]
        assert link["reason"] == case["reason"]
        for ref, key in zip(case["evidence"], link["references"], strict=True):
            position = result["references"][key]
            assert position.items() >= ref.items()
            if ref["record_type"] == "unlisted":
                assert position["row"] == position["manifest_entry"] == 0
            elif ref["record_type"] in ("jobs", "customers", "estimates"):
                root = current if ref["acquisition_sha256"] == stage.CURRENT else old
                family = ref["record_type"]
                page = root / f"raw/{family}/page-{position['manifest_entry']+1:04d}.json"
                document, _ = stage.read(page, ref["artifact_sha256"])
                row = document[family][position["row"]]
                assert index.export.digest(row) == ref["digest"]
                assert stage.sha(row["id"].encode()) == ref["record_id"]
    output = tmp_path / "index.json"
    index.export.publish(result, output)
    assert output.stat().st_mode & 0o777 == 0o400
    for value in ("Earlier Surname", "7275550199", "known", "Original terms", str(old)):
        assert value not in output.read_text()
    with pytest.raises(ValueError):
        index.export.publish(result, output)


def test_case_index_isolates_unrelated_failure(case_index_source):
    index, old, current, path, pin = case_index_source
    case = next(row for row in json.loads(path.read_bytes())["cases"] if row["reason"] == "CONTACT_CHANGED")
    retry = old / "raw/job-appointments-retry" / (stage.sha(b"two") + ".json")
    retry.write_bytes(b"{}")
    with pytest.raises(ValueError, match="digest mismatch"):
        index.build(old, current, path, pin)
    result = index.build(old, current, path, pin, selected_case=case["case_id"])
    assert list(result["cases"]) == [case["case_id"]]
    assert result["selection"] == "single" and not result["failed_lookups"]
    assert len(result["references"]) == 2
    with pytest.raises(ValueError, match="unknown CRM case"):
        index.build(old, current, path, pin, selected_case="0" * 64)


@pytest.mark.parametrize("fault", ["permissions", "packet", "duplicate", "authority", "row", "source"])
def test_case_index_rejects_mismatch(case_index_source, fault, tmp_path):
    index, old, current, path, pin = case_index_source
    if fault == "permissions":
        path.chmod(0o644)
    elif fault == "packet":
        pin = "0" * 64
    elif fault == "source":
        (old / "raw/jobs/page-0001.json").write_bytes(b"{}")
    else:
        packet = json.loads(path.read_bytes())
        case = next(c for c in packet["cases"] if c["reason"] == "CONTACT_CHANGED")
        if fault == "duplicate":
            packet["cases"].append(case)
            packet["counts"][case["reason"]] += 1
        elif fault == "authority":
            case["blocks_ordinary_crm"] = True
        else:
            case["evidence"][0]["digest"] = "f" * 64
            case["case_id"] = index.export.digest([case["reason"], case["evidence"], case["facts"]])
        path = tmp_path / "invalid.json"
        pin = index.export.publish(packet, path)
    with pytest.raises(ValueError):
        index.build(old, current, path, pin)

def test_contact_gap_cases_require_current_evidence_and_keep_channel_values_private(case_index_source):
    index, *_ = case_index_source
    export = index.export
    queue = export.Exceptions()
    empty = {"mobile_number": None, "home_number": " ", "work_number": None, "email": ""}
    for i, fields in enumerate([
        empty, {**empty, "phone": "7275550199"}, {**empty, "work_number": "7275550199"},
        {**empty, "email": "name@example.org"}, {"email": None},
        {**empty, "mobile_number": "(000) 000-0000", "home_number": "1111111"},
    ]):
        queue.observe(export.source.CURRENT, "customers", "a" * 64, {"id": f"private-{i}", **fields})
    queue.observe(export.source.EARLIER, "customers", "b" * 64, {"id": "private-old", **empty})
    cases = [row for row in queue.finish() if row["reason"].startswith("CUSTOMER_")]
    assert len(cases) == 2
    assert {row["reason"] for row in cases} <= index.REASONS
    assert {row["reason"]: row["facts"] for row in cases} == {
        "CUSTOMER_CHANNELS_ABSENT": {},
        "CUSTOMER_PHONE_REPEATED_DIGIT": {"fields": ["home_number", "mobile_number"]},
    }
    for case in cases:
        assert case["authority"] == "REVIEW_ONLY" and not case["blocks_ordinary_crm"]
        assert case["evidence"][0]["acquisition_sha256"] == export.source.CURRENT
    assert all(value not in json.dumps(cases) for value in ("private-", "(000)", "1111111", "name@example.org"))


def test_missing_profile_work_positions(case_index_source):
    index, old, current, path, pin = case_index_source
    original = index.build(old, current, path, pin)
    expanded = index.build(old, current, path, pin, include_current_work=True)
    links = expanded.pop("current_work_by_case")
    assert expanded == original
    assert len(links) == 2
    key = next(key for key in links if links[key])
    (job,) = links[key]
    assert job["customer_id_sha256"] == stage.sha(b"absent")
    assert job["record_type"] == "jobs" and job["record_id"] == stage.sha(b"two")
    assert job["manifest_entry"] == 0 and job["row"] == 1
    assert "absent" not in json.dumps(links)
    single = index.build(old, current, path, pin, selected_case=key, include_current_work=True)
    assert single["current_work_by_case"] == {key: [job]}
    assert [] in links.values()  # A changed parent cannot transfer current work.
    (current / "raw/estimates/page-0001.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="digest mismatch"):
        index.build(old, current, path, pin, selected_case=key, include_current_work=True)
    assert key in index.build(old, current, path, pin, selected_case=key)["cases"]


@pytest.mark.parametrize("fault", ["provider", "duplicate", "listed", "unknown", "pagination"])
def test_current_work_rejects_ambiguous_parent_or_inventory(case_index_source, fault):
    index, _, current, path, _ = case_index_source
    cases = json.loads(path.read_bytes())["cases"]
    manifest = json.loads((current / "current-source-manifest.json").read_bytes())
    family = "customers" if fault == "listed" else "jobs"
    info = manifest["families"][family]
    page = current / f"raw/{family}/page-0001.json"
    rows = json.loads(page.read_bytes())[family]
    if fault == "provider":
        rows[1]["company_id"] = "foreign"
    elif fault == "duplicate":
        rows[1]["id"] = rows[0]["id"]
    elif fault == "listed":
        rows[0]["id"] = "absent"
    elif fault == "unknown":
        rows[1]["customer"]["id"] = "unknown"
    else:
        info["complete_pagination"] = False
    info["pages"][0]["sha256"] = put(page, {family: rows})
    with pytest.raises(ValueError, match={
        "provider": "provider mismatch",
        "duplicate": "ambiguous current work identity",
        "listed": "missing customer is listed",
        "unknown": "unlisted work parent missing",
        "pagination": "incomplete current work inventory",
    }[fault]):
        index.current_work(current, manifest, cases, {"provider"}, single=fault == "listed")


def test_estimate_search_exact_first_paging_and_unlisted_owner(tmp_path, monkeypatch):
    from app.operational_migration import hcp_customer_source_history as history

    pin = stage.sha(b"manifest")
    held = "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE"
    rows = [{
        "id": f"row-{i:02}", "estimate_number": "221" if i == 20 else f"221{i}",
        "address": {"street": "10 Oak", "city": "Largo", "id": "site"},
        "customer": {"id": "missing"},
        "options": [{"id": "option", "name": "Valve", "total_amount": 12345,
                     "notes": [{"content": "Café gate"}]}],
    } for i in range(22)]
    indexes = {
        "customers": {"missing": ({"id": "missing", "_history_disposition": held},)},
        "estimates": {"missing": rows + [{**rows[0], "id": "wrong", "customer": {"id": "other"}}]},
    }
    monkeypatch.setattr(history, "_directory_indexes", lambda *_: (pin, indexes))
    monkeypatch.setattr(history, "read_history_manifest", lambda *_: (b"manifest", {"branch_id": "branch"}))

    def find(term, page=1, **kwargs):
        return history.search_historical_estimates(
            tmp_path, term=term, page=page, expected_company_id="company",
            expected_branch_id="branch", **kwargs,
        )

    first = find("#221")
    assert first["items"][0]["id"] == "row-20" and first["has_more"]
    assert len(first["items"]) == 20 and "Café" not in json.dumps(first, ensure_ascii=False)
    filters = {"customer_query": "missing", "location_query": "Oak Largo"}
    last = find("cafe valve", 2, **filters)
    assert [item["id"] for item in last["items"]] == ["row-20", "row-21"] and not last["has_more"]
    (item,) = find("cafe valve", 2, selected="row-21", selected_customer="missing",
                   expected_pin=pin, **filters)["items"]
    assert item["customer_evidence_disposition"] == held
    assert item["options"] == [{"id": "option", "name": "Valve", "notes": ["Café gate"]}]
    assert item["source_location_id"] == "site" and item["display_name"] == "Name unavailable"


def test_estimate_search_separates_versions_and_locations(tmp_path, monkeypatch):
    from app.operational_migration import hcp_customer_source_history as history

    pin = stage.sha(b"manifest")
    current = {
        "id": "est", "customer": {"id": "owner"}, "estimate_number": "302",
        "address": {"street": "12 Oak", "city": "Largo", "id": "site"},
        "options": [{"name": "Replacement", "notes": [{"content": "Valve 301"}]}],
    }
    prior = history._project_estimates(({
        **current, "estimate_number": "301",
        "address": {"street": "10 Bay", "street_line_2": "Unit 3", "city": "Tampa", "id": "old"},
        "options": [{"name": "Repair", "notes": [{"content": "Café gate"}]}],
    },))[0]
    earlier = {
        "source_customer_id": "owner", "source_id": "est", "disposition": "EARLIER_CHANGED_VERSION",
        "source_cutoff": "2025-12-01", "estimate": prior,
    }
    indexes = {
        "customers": {"owner": ({"id": "owner"},)}, "estimates": {"owner": [current]},
        "earlier_estimate_versions": {"owner": [earlier]},
    }
    monkeypatch.setattr(history, "_directory_indexes", lambda *_: (pin, indexes))
    monkeypatch.setattr(history, "read_history_manifest", lambda *_: (b"manifest", {"branch_id": "branch"}))

    def find(term, **kwargs):
        return history.search_historical_estimates(
            tmp_path, term=term, page=1, expected_company_id="company",
            expected_branch_id="branch", **kwargs,
        )["items"]

    assert find("", location_id="old")[0]["estimate_number"] == "301"
    assert not find("repair", location_id="site")
    assert not find("", location_id="old", location_query="Oak")
    assert not find("", missing_location_id=True)
    assert not find("repair replacement")
    assert not find("cafe", location_query="12 Oak")
    assert not find("valve", location_query="Bay")
    assert not find("replacement", earlier_only=True)
    assert find("est")[0]["estimate_number"] == "302"
    assert find("#301")[0]["estimate_number"] == "301"
    (hit,) = find("repair cafe", location_query="10 Bay Tampa")
    assert hit["source_location_id"] == "old" and hit["earlier_cutoff"] == "2025-12-01"
    assert hit["service_address"] == "10 Bay, Unit 3, Tampa"
    assert "options" not in hit

    def at_property(location, missing=False):
        return history.project_estimate_history(
            tmp_path, source_customer_id="owner", expected_company_id="company",
            expected_branch_id="branch", location_id=location, saved_location=True, missing_location_id=missing,
        )["items"]

    indexes["held_estimate_counts"] = {}
    previous, = at_property("old")
    assert previous["earlier_cutoff"] == "2025-12-01" and previous["number"] == "301"
    assert "Café gate" in str(previous) and "Valve" not in str(previous)
    latest, = at_property("site")
    assert latest["number"] == "302" and "earlier" not in latest
    assert "Valve" in str(latest) and "Café gate" not in str(latest)
    prior["source_location_id"] = None
    unassigned, = at_property("site", missing=True)
    assert unassigned["earlier_cutoff"] == "2025-12-01" and "Valve" not in str(unassigned)
    assert "Café gate" in str(unassigned) and "Café gate" not in str(at_property("site"))
    with pytest.raises(history.HcpCustomerSourceHistoryError, match="saved_location_source_mismatch"):
        at_property("absent", missing=True)
    prior["source_location_id"] = "old"
    current["address"]["id"] = None
    latest_only, = at_property("old", missing=True)
    assert "Valve" in str(latest_only) and "Café gate" not in str(latest_only)
    current["address"]["id"] = "site"
    indexes["customers"]["owner"][0]["addresses"] = [{"id": "empty"}]
    assert not at_property("empty")
    indexes["customers"]["other"] = ({"id": "other", "addresses": [{"id": "old"}]},)
    with pytest.raises(history.HcpCustomerSourceHistoryError, match="saved_location_owner_mismatch"):
        at_property("old")
    indexes["location_conflicts"] = {stage.sha(b"site"): ({"reason": "CONFLICTING_LOCATION_ADDRESS"},)}
    with pytest.raises(history.HcpCustomerSourceHistoryError, match="saved_location_source_mismatch"):
        at_property("site")
    assert not at_property("empty")
    earlier["source_customer_id"] = "other"
    assert not find("cafe")
    assert find("replacement")[0]["estimate_number"] == "302"

@pytest.mark.parametrize("change", [
    {"estimate_number": "91"},
    {"address": {"id": "Bay-B", "street": "81 Bay St"}},
    {"address": {"id": "Bay-A", "street": "81 Bay St", "street_line_2": "Unit 2"}},
])
def test_estimate_comparison_retains_number_and_service_property_changes(change):
    row = {"estimate_number": "90", "address": {"id": "Bay-A", "street": "81 Bay St"}}
    assert stage.estimate_signature(row) != stage.estimate_signature({**row, **change})
    assert stage.estimate_signature(row) == stage.estimate_signature({
        **row, "address": {**row["address"], "private_notes": "ignored"},
    })


@pytest.mark.parametrize("inputs", [
    42, {"content": "Private"}, ["Private"], [{"content": "Private"}],
    [{"id": "n", "content": "Private"}, {"id": "n", "content": "Other"}],
], indirect=True)
def test_malformed_prior_option_notes_hold_only_the_revision(tmp_path, inputs):
    from app.operational_migration.hcp_customer_source_history import (
        directory_conflict_evidence,
        project_estimate_history,
    )

    old, current, authority = inputs
    root = tmp_path / "projection"
    stage.stage(old, current, root, authority)
    company = authority["company_id"]
    view = project_estimate_history(
        root, expected_company_id=company, expected_branch_id=authority["branch_id"],
        source_customer_id="known",
    )
    assert view["withheld"] == 1
    assert len(view["items"]) == 2 and all("earlier" not in item for item in view["items"])
    assert search_customer_source_history(
        root, query="Earlier Only", expected_company_id=company,
    )["match_count"] == 1
    (claims,) = directory_conflict_evidence(root, expected_company_id=company)[4].values()
    assert claims[0]["reason"] == "INVALID_EARLIER_ESTIMATE_OPTION_NOTES"
    assert "Private" not in json.dumps([claims, view])


@pytest.mark.parametrize("broken", [None, {}, {"id": "  "}, {"id": " known "}, {"id": ["private"]}, "private"])
def test_unassigned_current_work_keeps_verified_history_and_exact_case_positions(
    inputs, case_index_source, tmp_path, monkeypatch, broken,
):
    old, current, authority = inputs
    index = case_index_source[0]
    manifest = current / "current-source-manifest.json"
    data = json.loads(manifest.read_bytes())
    positions = {"jobs": 2, "estimates": 1}
    for family, offset in positions.items():
        page = current / f"raw/{family}/page-0001.json"
        rows = json.loads(page.read_bytes())
        rows[family][offset]["customer"] = broken
        data["families"][family]["pages"][0]["sha256"] = put(page, rows)
    monkeypatch.setattr(stage, "CURRENT", put(manifest, data))
    root = tmp_path / "projection"
    receipt = stage.stage(old, current, root, authority)
    assert receipt["counts"] == stage.EXPECTED
    scope = {"expected_company_id": authority["company_id"], "isolate_record_conflicts": True}
    view = project_customer_source_history(root, source_customer_id="known", **scope)
    assert [job["source_id"] for job in view["jobs"]] == ["one"]
    assert [row["source_id"] for row in view["estimates"]] == ["est"]
    prior = project_customer_source_history(root, source_customer_id="previous", **scope)
    assert not prior["earlier_job_versions"] and not prior["earlier_estimate_versions"]
    packet = index.export.build(old, current)
    assert not packet["counts"].get("CUSTOMER_PARENT_CHANGED")
    path = tmp_path / "unassigned.json"
    pin = index.export.publish(packet, path)
    locator = index.build(old, current, path, pin, include_current_work=True)
    cases = [case for case in packet["cases"] if case["reason"] == "MISSING_WORK_CUSTOMER_IDENTITY"]
    assert len(cases) == 2 and "private" not in json.dumps([packet, locator])
    for case in cases:
        assert case["authority"] == "REVIEW_ONLY" and not case["blocks_ordinary_crm"]
        (ref,) = case["evidence"]
        (key,) = locator["cases"][case["case_id"]]["references"]
        position = locator["references"][key]
        assert position["row"] == positions[ref["record_type"]]
        assert position["acquisition_sha256"] == stage.CURRENT and position["manifest_entry"] == 0
        assert all(link["digest"] != ref["digest"] for links in locator["current_work_by_case"].values() for link in links)
    assert sum(map(len, locator["current_work_by_case"].values())) == 1
    without = [case for case in packet["cases"] if case not in cases]
    with pytest.raises(ValueError, match="unassigned work evidence"):
        index.current_work(current, data, without, {"provider"}, single=False)


@pytest.mark.parametrize("same_job", [True, False])
def test_unassigned_current_job_requires_a_proven_earlier_link_for_unlisted_detail(
    inputs, case_index_source, tmp_path, monkeypatch, same_job,
):
    old, current, authority = inputs
    index = case_index_source[0]
    manifest = current / "current-source-manifest.json"
    data = json.loads(manifest.read_bytes())
    page = current / "raw/jobs/page-0001.json"
    rows = json.loads(page.read_bytes())
    missing = rows["jobs"][1]
    del missing["customer"]
    if not same_job:
        missing["id"] = "unrelated"
    data["families"]["jobs"]["pages"][0]["sha256"] = put(page, rows)
    monkeypatch.setattr(stage, "CURRENT", put(manifest, data))
    if not same_job:
        with pytest.raises(ValueError, match="customer parent"):
            stage.stage(old, current)
        return
    root = tmp_path / "projection"
    stage.stage(old, current, root, authority)
    company = authority["company_id"]
    assert search_customer_source_history(root, query="", expected_company_id=company)["match_count"] == 3
    prior = project_customer_source_history(
        root, expected_company_id=company, source_customer_id="absent", isolate_record_conflicts=True,
    )
    assert not prior["jobs"] and not prior["earlier_job_versions"]
    assert prior["held_earlier_job_versions"][0]["disposition"] == "HELD_DISPUTED_CURRENT_JOB"
    assert prior["historical_contact"] is None
    packet = index.export.build(old, current)
    path = tmp_path / "detached.json"
    pin = index.export.publish(packet, path)
    locator = index.build(old, current, path, pin, include_current_work=True)
    assert packet["counts"]["MISSING_WORK_CUSTOMER_IDENTITY"] == 1
    assert all(not links for links in locator["current_work_by_case"].values())


def test_unassigned_current_estimate_does_not_transfer_work_to_an_unlisted_earlier_owner(
    inputs, tmp_path, monkeypatch,
):
    old, current, authority = inputs
    old_manifest = old / "acquisition-package-manifest.json"
    earlier = json.loads(old_manifest.read_bytes())
    collection = old / "collection-manifest.json"
    inventory = json.loads(collection.read_bytes())
    new_manifest = current / "current-source-manifest.json"
    latest = json.loads(new_manifest.read_bytes())
    for root in (old, current):
        for family in ("jobs", "estimates"):
            page = root / f"raw/{family}/page-0001.json"
            data = json.loads(page.read_bytes())
            # The only evidence for this earlier customer is now the earlier estimate.
            row = data[family][1]
            if family == "jobs":
                row["customer"] = {"id": "known"}
            elif root == old:
                row["customer"] = {"id": "absent"}
            else:
                del row["customer"]
            pin = put(page, data)
            if root == old:
                inventory["collections"][family]["page_sha256s"] = [pin]
            else:
                latest["families"][family]["pages"][0]["sha256"] = pin
    earlier["collection_manifest_sha256"] = put(collection, inventory)
    monkeypatch.setattr(stage, "EARLIER", put(old_manifest, earlier))
    monkeypatch.setattr(stage, "CURRENT", put(new_manifest, latest))
    root = tmp_path / "projection"
    stage.stage(old, current, root, authority)
    company = authority["company_id"]
    assert search_customer_source_history(root, query="", expected_company_id=company)["match_count"] == 3
    view = project_customer_source_history(
        root, source_customer_id="absent", expected_company_id=company, isolate_record_conflicts=True,
    )
    assert view["historical_contact"] is None and not view["jobs"] and not view["estimates"]
    assert not view["earlier_estimate_versions"] and "Previous private scope" not in json.dumps(view)
    assert view["held_estimate_count"] == 1


@pytest.mark.parametrize("lookup", ["failed", "success", "retry_success"])
def test_unassigned_earlier_work_is_locatable_without_inheriting_current_links(
    inputs, case_index_source, tmp_path, monkeypatch, lookup,
):
    old, current, authority = inputs
    index = case_index_source[0]
    manifest = old / "acquisition-package-manifest.json"
    data = json.loads(manifest.read_bytes())
    collection = old / "collection-manifest.json"
    inventory = json.loads(collection.read_bytes())
    for family, offset in (("jobs", 2), ("estimates", 1)):
        page = old / f"raw/{family}/page-0001.json"
        content = json.loads(page.read_bytes())
        row = content[family][offset]
        row["customer"] = None if family == "jobs" else {"id": "  "}
        row["description"] = "Unassigned sensitive details"
        inventory["collections"][family]["page_sha256s"] = [put(page, content)]
    data["collection_manifest_sha256"] = put(collection, inventory)
    if lookup != "failed":
        visits = old / "relationship-appointments-manifest.json"
        doc = json.loads(visits.read_bytes())
        first, _, last = doc["artifacts"]
        folder = old / "raw/job-appointments-2023-plus"
        first["http_status"] = 400
        first["response_sha256"] = put(folder / (first["job_identity_sha256"] + ".json"), {
            "native_job_id": "one", "http_status": 400, "response": None,
        })
        last["http_status"] = 200
        name = last["job_identity_sha256"] + ".json"
        field = "response_sha256"
        if lookup == "retry_success":
            last[field] = put(folder / name, {
                "native_job_id": "three", "http_status": "retry_exhausted", "response": None,
            })
            field = "effective_retry_sha256"
            folder = old / "raw/job-appointments-retry"
        last[field] = put(folder / name, {"appointments": [{"id": "unassigned-visit"}]})
        data["appointments_manifest_sha256"] = put(visits, doc)
    monkeypatch.setattr(stage, "EARLIER", put(manifest, data))
    root = tmp_path / "projection"
    receipt = stage.stage(old, current, root, authority)
    assert receipt["counts"] == stage.EXPECTED
    assert receipt["unassigned_earlier_work"] == {
        "jobs": 1, "estimates": 1,
        **({"failed_lookups": 1} if lookup == "failed" else {"visit_parents": 1, "visits": 1}),
    }
    assert not (root / "raw/earlier-job-snapshots" / (stage.sha(b"three") + ".json")).exists()
    assert not (root / "raw/earlier-appointment-snapshots" / (stage.sha(b"three") + ".json")).exists()
    company = authority["company_id"]
    assert search_customer_source_history(root, query="", expected_company_id=company)["match_count"] == 3
    views = [project_customer_source_history(
        root, source_customer_id=owner, expected_company_id=company, isolate_record_conflicts=True,
    ) for owner in ("known", "previous", "absent")]
    known, previous, _ = views
    assert {job["source_id"] for job in known["jobs"]} == {"one", "three"}
    assert {item["source_id"] for item in known["estimates"]} == {"est", "other"}
    assert known["appointments"][0]["source_id"] == "current"
    assert previous["historical_contact"] is None and not previous["jobs"]
    assert not previous["held_appointment_attempts"] and not previous["earlier_estimate_versions"]
    assert "Unassigned sensitive details" not in json.dumps(views)
    assert "unassigned-visit" not in json.dumps(views)
    packet = index.export.build(old, current)
    assert packet["counts"]["MISSING_WORK_CUSTOMER_IDENTITY"] == 2
    assert packet["counts"]["APPOINTMENT_LOOKUP_FAILED"] == 2
    path = tmp_path / "unassigned-earlier.json"
    pin = index.export.publish(packet, path)
    positions = index.build(old, current, path, pin, include_current_work=True)
    assert "Unassigned sensitive details" not in json.dumps([packet, positions])
    assert "unassigned-visit" not in json.dumps([packet, positions])
    if lookup != "failed":
        (visit,) = [ref for ref in positions["references"].values() if ref["record_type"] == "appointment"]
        assert visit["record_id"] == stage.sha(b"unassigned-visit")
        assert visit["artifact_sha256"] == last[field] and visit["manifest_entry"] == 2
        case = next(case for case in packet["cases"] if case["reason"] == "APPOINTMENT_CUSTOMER_UNVERIFIED")
        single = index.build(old, current, path, pin, selected_case=case["case_id"])
        assert visit in single["references"].values()
        if lookup == "retry_success":
            original = old / "raw/job-appointments-2023-plus" / name
            original.write_bytes(b"{}")
            with pytest.raises(ValueError, match="digest mismatch"):
                index.build(old, current, path, pin, selected_case=case["case_id"])
            other = next(case for case in packet["cases"] if case["reason"] == "CONTACT_CHANGED")
            assert other["case_id"] in index.build(old, current, path, pin, selected_case=other["case_id"])["cases"]


def test_visit_case_positions_preserve_duplicate_and_missing_ids(case_index_source, tmp_path, monkeypatch):
    index, old, current, _, _ = case_index_source
    manifest = old / "acquisition-package-manifest.json"
    data = json.loads(manifest.read_bytes())
    visits = old / "relationship-appointments-manifest.json"
    doc = json.loads(visits.read_bytes())
    first = doc["artifacts"][0]
    path = old / "raw/job-appointments-2023-plus" / (first["job_identity_sha256"] + ".json")
    first["response_sha256"] = put(path, {"appointments": [
        None, {"id": "sensitive-id"}, {"id": "sensitive-id"}, {"id": []},
    ]})
    data["appointments_manifest_sha256"] = put(visits, doc)
    monkeypatch.setattr(stage, "EARLIER", put(manifest, data))
    monkeypatch.setitem(stage.EXPECTED, "earlier_visits", 4)
    packet = index.export.build(old, current)
    target = tmp_path / "visit-cases.json"
    pin = index.export.publish(packet, target)
    positions = index.build(old, current, target, pin)
    assert "sensitive-id" not in json.dumps([packet, positions])
    rows = [ref["row"] for ref in positions["references"].values() if ref["record_type"] == "appointment"]
    assert sorted(rows) == [0, 1, 2, 3]
    reasons = [case["reason"] for case in packet["cases"]]
    assert reasons.count("MISSING_APPOINTMENT_IDENTITY") == 2
    assert reasons.count("CONFLICTING_APPOINTMENT_IDENTITY") == 1
