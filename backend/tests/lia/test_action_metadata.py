from datetime import datetime, timezone
from uuid import uuid4

from app.lia.contracts import EvidenceReference, NavigationSuggestion
from app.lia.service import (
    LiaService,
    _authorize_navigation,
    _authorized_next_action,
    _evidence_navigation,
)


class _Context:
    def __init__(self, *permissions: str) -> None:
        self._permissions = set(permissions)
        self.user = type("User", (), {"id": uuid4()})()
        self.company = type("Company", (), {"id": uuid4()})()
        self.active_branch = None
        self.authorized_branch_ids = frozenset()
        self.authorization_version = 1

    def has_permission(self, permission: str) -> bool:
        return permission in self._permissions


def test_navigation_suggestion_carries_server_owned_action_metadata() -> None:
    entity_id = uuid4()
    action = NavigationSuggestion(
        label="Open assigned Job",
        internal_path=f"/jobs/{entity_id}",
        required_permission="COMPANY_JOB_READ",
        available=True,
        entity_type="job",
        entity_id=entity_id,
        action_category="EMPLOYEE_WORKFLOW",
        source_identity="FIELD.ASSIGNED_JOB.v1",
    )

    assert action.internal_path == f"/jobs/{entity_id}"
    assert action.available is True
    assert action.required_permission == "COMPANY_JOB_READ"
    assert action.entity_id == entity_id


def test_navigation_suggestion_can_explain_unavailable_action_without_destination_use() -> (
    None
):
    action = NavigationSuggestion(
        label="Open Payroll readiness",
        internal_path="/payroll",
        required_permission="COMPANY_PAYROLL_READ",
        available=False,
        unavailable_reason="Payroll readiness is not available to this employee.",
        action_category="EVIDENCE_COMPLETION",
    )

    assert action.available is False
    assert action.unavailable_reason


def test_server_binds_route_permission_and_removes_unauthorized_destination() -> None:
    navigation = (
        NavigationSuggestion(label="Open Payroll", internal_path="/payroll"),
        NavigationSuggestion(label="Open Jobs", internal_path="/jobs/123"),
    )

    authorized = _authorize_navigation(
        _Context("COMPANY_JOB_READ"), navigation
    )

    assert authorized[0].available is False
    assert authorized[0].internal_path == ""
    assert authorized[0].required_permission == "COMPANY_PAYROLL_READ"
    assert authorized[1].available is True
    assert authorized[1].internal_path == "/jobs/123"
    assert authorized[1].required_permission == "COMPANY_JOB_READ"


def test_server_rejects_unknown_destination_without_explicit_permission() -> None:
    authorized = _authorize_navigation(
        _Context(),
        (NavigationSuggestion(label="Unknown", internal_path="/future-route"),),
    )

    assert authorized[0].available is False
    assert authorized[0].internal_path == ""
    assert authorized[0].unavailable_reason


def test_server_drops_explicit_next_action_when_all_destinations_are_denied() -> None:
    context = _Context()
    request = type("Request", (), {"question": "What should I do next?", "context": None})()
    response = LiaService()._response(
        context=context,
        request=request,
        request_id=uuid4(),
        conversation_id=uuid4(),
        classification="KNOWN",
        answer="The answer is evidence-bound.",
        navigation=(
            NavigationSuggestion(label="Open Payroll", internal_path="/payroll"),
        ),
        safe_next_action="Open Payroll readiness",
    )

    assert response.navigation[0].available is False
    assert response.safe_next_action is None


def test_readiness_and_audit_destinations_use_canonical_audit_permission() -> None:
    observed_at = datetime.now(timezone.utc)
    navigation = (
        _evidence_navigation(
            EvidenceReference(
                domain="launch-readiness",
                label="launch readiness",
                authority="ACP_READINESS_POLICY_AND_EVIDENCE",
                observed_at=observed_at,
                freshness="CURRENT_QUERY",
                evidence_digest="a" * 64,
            )
        ),
        _evidence_navigation(
            EvidenceReference(
                domain="audit",
                label="audit history",
                authority="ACP_AUDIT",
                observed_at=observed_at,
                freshness="CURRENT_QUERY",
                evidence_digest="b" * 64,
            )
        ),
    )

    authorized = _authorize_navigation(_Context("COMPANY_AUDIT_READ"), navigation)

    assert all(item.available for item in authorized)
    assert all(item.required_permission == "COMPANY_AUDIT_READ" for item in authorized)

    denied = _authorize_navigation(_Context(), navigation)
    assert all(not item.available and item.internal_path == "" for item in denied)


def test_route_like_next_action_cannot_name_a_denied_destination() -> None:
    navigation = _authorize_navigation(
        _Context("COMPANY_JOB_READ"),
        (
            NavigationSuggestion(label="Open Payroll", internal_path="/payroll"),
            NavigationSuggestion(label="Open Jobs", internal_path="/jobs"),
        ),
    )

    available = tuple(item for item in navigation if item.available)

    assert _authorized_next_action(
        "Open Payroll readiness",
        navigation=navigation,
        available_navigation=available,
    ) == "Open Jobs"
    assert _authorized_next_action(
        "Review the evidence before deciding.",
        navigation=navigation,
        available_navigation=available,
    ) == "Review the evidence before deciding."


def test_known_route_cannot_downgrade_to_a_supplied_permission() -> None:
    authorized = _authorize_navigation(
        _Context("COMPANY_JOB_READ"),
        (
            NavigationSuggestion(
                label="Open Payroll",
                internal_path="/payroll",
                required_permission="COMPANY_JOB_READ",
            ),
        ),
    )

    assert authorized[0].available is False
    assert authorized[0].internal_path == ""
    assert authorized[0].required_permission == "COMPANY_PAYROLL_READ"


def test_colliding_employee_route_preserves_timekeeping_permission() -> None:
    authorized = _authorize_navigation(
        _Context("COMPANY_TIMEKEEPING_ADMIN_READ"),
        (
            NavigationSuggestion(
                label="Open Time & Attendance",
                internal_path="/employees",
                required_permission="COMPANY_TIMEKEEPING_ADMIN_READ",
            ),
        ),
    )

    assert authorized[0].available is True
    assert authorized[0].required_permission == "COMPANY_TIMEKEEPING_ADMIN_READ"


def test_empty_destination_cannot_be_available_even_with_permission() -> None:
    authorized = _authorize_navigation(
        _Context("COMPANY_JOB_READ"),
        (
            NavigationSuggestion(
                label="Open Job",
                internal_path="",
                required_permission="COMPANY_JOB_READ",
                available=True,
            ),
        ),
    )

    assert authorized[0].available is False
    assert authorized[0].internal_path == ""
