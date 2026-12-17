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
def inputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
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
                    "customer": listed,
                    "company_id": "provider",
                    "options": [
                        {
                            "id": "o",
                            "status": "pending",
                            "notes": [{"id": "n", "content": "Original terms"}],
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
        ("customers", [listed]),
        ("jobs", jobs),
        (
            "estimates",
            [
                {"id": key, "customer": listed, "company_id": "provider"}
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
        row["reason"]: row for row in locations.finish()
        if row["reason"].startswith("LOCATION_")
    }
    assert set(changes) == {"LOCATION_PARENT_CHANGED", "LOCATION_NOT_OBSERVED_LATER"}
    moved = changes["LOCATION_PARENT_CHANGED"]
    assert moved["facts"]["location_sha256"] == stage.sha(b"transferred")
    assert {ref["acquisition_sha256"] for ref in moved["evidence"]} == {
        stage.CURRENT, stage.EARLIER,
    }
    missing = changes["LOCATION_NOT_OBSERVED_LATER"]
    assert missing["facts"]["compared_acquisition_sha256"] == stage.CURRENT
    assert "transferred" not in json.dumps(changes)
    assert all(not row["blocks_ordinary_crm"] for row in changes.values())
