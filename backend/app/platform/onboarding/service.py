import base64
import hashlib
import json
import os
import stat
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, settings
from app.database.session import apply_database_tenant_context
from app.database.tenant_context import set_database_tenant_context
from app.events.schemas import BusinessEventCreate
from app.events.service import BusinessEventService
from app.events.types import EventType
from app.platform.audit.service import AuditEntry, audit_service
from app.platform.auth.services import (
    AuthenticationService,
    credential_service,
    normalize_email,
)
from app.platform.auth.tokens import SecurityTokenService
from app.platform.branch.models import Branch
from app.platform.company.membership_models import Membership, MembershipBranchAccess
from app.platform.employees.models import Employee
from app.platform.notifications.models import NotificationOutbox
from app.platform.notifications.repository import NotificationOutboxRepository
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.permissions.codes import AdministrationPermission
from app.platform.permissions.models import (
    MembershipRole,
    Permission,
    Role,
    RolePermission,
)
from app.platform.users.models import User, UserCredential

from .models import (
    EmployeeNumberPolicy,
    IdentityOnboardingInvitation,
    IdentityOnboardingRequest,
    ProtectedInvitationDeliveryEnvelope,
)
from .schemas import OnboardingPlanResponse


class OnboardingError(Exception):
    pass


class OnboardingConflictError(OnboardingError):
    pass


class OnboardingAuthorizationError(OnboardingError):
    pass


@dataclass(frozen=True)
class OnboardingCommand:
    request_key: str
    branch_id: UUID
    first_name: str
    last_name: str
    display_name: str
    employee_type: str
    employee_number_prefix: str
    employee_number_width: int
    role_ids: tuple[UUID, ...] = ()
    additional_permission_ids: tuple[UUID, ...] = ()
    login_email: str | None = field(default=None, repr=False)
    existing_user_id: UUID | None = None
    existing_employee_id: UUID | None = None
    phone: str | None = None
    admin_password: str | None = field(default=None, repr=False)
    require_password_change: bool = False


@dataclass(frozen=True)
class ProtectedInvitationDelivery:
    invitation_id: UUID
    recipient: str = field(repr=False)
    secret: str = field(repr=False)


@dataclass(frozen=True)
class DeliveryRuntimeReadiness:
    envelope_runtime: str
    external_provider: str


def _digest(value: dict[str, object]) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _masked(email: str) -> str:
    local, domain = email.split("@", 1)
    return f"{local[:1]}***@{domain}"


class IdentityOnboardingService:
    def __init__(self, configuration: Settings = settings) -> None:
        self.configuration = configuration
        self.tokens = SecurityTokenService(configuration)

    def _require_admin(self, context: AuthorizationContext) -> None:
        if not context.has_permission(
            AdministrationPermission.IDENTITY_ONBOARDING_MANAGE
        ):
            raise OnboardingAuthorizationError("Onboarding authority is required.")

    async def plan(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        branch_id: UUID,
        login_email: str,
        role_ids: tuple[UUID, ...],
        additional_permission_ids: tuple[UUID, ...],
        existing_employee_id: UUID | None = None,
    ) -> OnboardingPlanResponse:
        """Build a read-only, tenant-scoped onboarding plan before mutation."""
        self._require_admin(context)
        email = normalize_email(login_email)
        branch = await session.scalar(
            select(Branch).where(
                Branch.id == branch_id,
                Branch.company_id == context.company.id,
                Branch.status == "active",
                Branch.archived_at.is_(None),
            )
        )
        blockers: list[str] = []
        if branch is None or not context.can_access_branch(branch_id):
            blockers.append("branch_not_authorized")

        roles = tuple(
            await session.scalars(
                select(Role).where(
                    Role.id.in_(tuple(set(role_ids))),
                    Role.company_id == context.company.id,
                    Role.status == "active",
                    Role.archived_at.is_(None),
                )
            )
        )
        if {role.id for role in roles} != set(role_ids):
            blockers.append("role_not_authorized")
        if not roles:
            blockers.append("baseline_role_required")
        permissions = tuple(
            await session.scalars(
                select(Permission).where(
                    Permission.id.in_(tuple(set(additional_permission_ids))),
                    Permission.status == "active",
                    Permission.retired_at.is_(None),
                )
            )
        )
        if {permission.id for permission in permissions} != set(
            additional_permission_ids
        ):
            blockers.append("permission_not_assignable")

        user = await session.scalar(select(User).where(User.normalized_email == email))
        membership = None
        employee = None
        employee_number_policy = await session.scalar(
            select(EmployeeNumberPolicy).where(
                EmployeeNumberPolicy.company_id == context.company.id
            )
        )
        classification = "NEW_EMPLOYEE_CANDIDATE"
        user_action = "CREATE_USER"
        membership_action = "CREATE_MEMBERSHIP"
        employee_action = "CREATE_EMPLOYEE"
        if existing_employee_id is not None:
            source_employee = await session.scalar(
                select(Employee).where(
                    Employee.id == existing_employee_id,
                    Employee.company_id == context.company.id,
                )
            )
            if (
                source_employee is None
                or source_employee.membership_id is not None
                or source_employee.status != "inactive"
                or source_employee.archived_at is not None
                or source_employee.home_branch_id != branch_id
            ):
                blockers.append("source_employee_not_linkable")
            else:
                classification = "SOURCE_EMPLOYEE_CANDIDATE"
                employee_action = "ACTIVATE_SOURCE_EMPLOYEE"
        if user is not None:
            user_action = "REUSE_REVIEW_REQUIRED"
            membership = await session.scalar(
                select(Membership).where(
                    Membership.user_id == user.id,
                    Membership.company_id == context.company.id,
                )
            )
            if membership is None:
                classification = "EXISTING_USER_NEEDS_MEMBERSHIP"
                membership_action = "REVIEW_AND_CREATE_MEMBERSHIP"
                blockers.append("existing_user_linkage_review_required")
            else:
                membership_action = "REUSE_MEMBERSHIP"
                employee = await session.scalar(
                    select(Employee).where(
                        Employee.company_id == context.company.id,
                        Employee.membership_id == membership.id,
                    )
                )
                if employee is None:
                    classification = "MEMBERSHIP_NEEDS_EMPLOYEE_LINK"
                    employee_action = "LINK_NEW_EMPLOYEE"
                    if (
                        user.status != "active"
                        or user.archived_at is not None
                        or user.email_verified_at is None
                        or membership.status != "active"
                    ):
                        blockers.append("existing_identity_not_linkable")
                else:
                    classification = "DUPLICATE_CONFLICT"
                    employee_action = "NO_CHANGE"
                    blockers.append("employee_identity_already_exists")

        safe_to_apply = not blockers
        return OnboardingPlanResponse(
            classification=classification,
            safe_to_apply=safe_to_apply,
            masked_login=_masked(email),
            user_action=user_action,
            membership_action=membership_action,
            employee_action=employee_action,
            branch_action="GRANT_EXPLICIT_BRANCH" if branch is not None else "BLOCKED",
            employee_number_prefix=(
                employee_number_policy.prefix if employee_number_policy else "EMP-"
            ),
            employee_number_width=(
                employee_number_policy.width if employee_number_policy else 4
            ),
            role_codes=tuple(sorted(role.code for role in roles)),
            additional_permission_codes=tuple(
                sorted(permission.code for permission in permissions)
            ),
            readiness_stages={
                "IDENTITY": "READY"
                if classification == "NEW_EMPLOYEE_CANDIDATE"
                else "REVIEW_REQUIRED",
                "BRANCH": "READY"
                if branch is not None and context.can_access_branch(branch_id)
                else "BLOCKED",
                "ROLE": "READY"
                if roles and "role_not_authorized" not in blockers
                else "BLOCKED",
                "PERMISSIONS": "READY"
                if "permission_not_assignable" not in blockers
                else "BLOCKED",
                "INVITATION": "PROVIDER_REQUIRED",
                "ACTIVATION": "PENDING_INVITATION",
                "MOBILE": "PENDING_ACTIVATION",
            },
            blockers=tuple(blockers),
            existing_user_id=user.id if user is not None and employee is None else None,
        )

    def _delivery_cipher(self) -> tuple[str, AESGCM]:
        key_id = self.configuration.identity_onboarding_active_delivery_kid
        keyring = self._delivery_keyring()
        encoded = keyring.get(key_id) if key_id else None
        if not key_id or not encoded:
            raise OnboardingConflictError(
                "Protected invitation delivery is not configured."
            )
        try:
            key = base64.urlsafe_b64decode(encoded)
            return key_id, AESGCM(key)
        except (ValueError, TypeError) as error:
            raise OnboardingConflictError(
                "Protected invitation delivery is not configured."
            ) from error

    def _delivery_keyring(self) -> dict[str, str]:
        if self.configuration.identity_onboarding_delivery_keys:
            return self.configuration.identity_onboarding_delivery_keys
        configured_path = self.configuration.identity_onboarding_delivery_key_file
        if not configured_path:
            return {}
        path = Path(configured_path)
        try:
            metadata = path.stat()
            parent_metadata = path.parent.stat()
            if (
                not stat.S_ISREG(metadata.st_mode)
                or stat.S_IMODE(metadata.st_mode) & 0o077
                or stat.S_IMODE(parent_metadata.st_mode) & 0o077
                or metadata.st_uid != os.geteuid()
            ):
                raise OnboardingConflictError(
                    "Protected invitation delivery is not configured."
                )
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in raw.items()
            ):
                raise ValueError("invalid protected keyring")
            return raw
        except (OSError, ValueError, json.JSONDecodeError) as error:
            raise OnboardingConflictError(
                "Protected invitation delivery is not configured."
            ) from error

    def delivery_runtime_readiness(self) -> DeliveryRuntimeReadiness:
        self._delivery_cipher()
        provider = self.configuration.identity_onboarding_delivery_provider
        return DeliveryRuntimeReadiness(
            envelope_runtime="delivery_runtime_ready",
            external_provider=(
                "configured"
                if provider == "postmark"
                and self.configuration.identity_email_postmark_token_file
                and self.configuration.identity_email_sender
                else "external_delivery_provider_configuration_required"
            ),
        )

    async def initiate(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        command: OnboardingCommand,
    ) -> IdentityOnboardingRequest:
        self._require_admin(context)
        key_id = cipher = None
        if command.admin_password is None and command.existing_user_id is None:
            key_id, cipher = self._delivery_cipher()
        request_key = command.request_key.strip()
        if (
            not request_key
            or not command.first_name.strip()
            or not command.last_name.strip()
        ):
            raise OnboardingConflictError("Required onboarding identity is missing.")
        if (command.login_email is None) == (command.existing_user_id is None):
            raise OnboardingConflictError(
                "Exactly one login identity source is required."
            )
        if not context.can_access_branch(command.branch_id):
            raise OnboardingConflictError("Active Company Branch was not found.")
        email = normalize_email(command.login_email) if command.login_email else None
        facts: dict[str, object] = {
            "version": 1,
            "company_id": str(context.company.id),
            "branch_id": str(command.branch_id),
            "first_name": command.first_name.strip(),
            "last_name": command.last_name.strip(),
            "display_name": command.display_name.strip(),
            "employee_type": command.employee_type,
            "prefix": command.employee_number_prefix,
            "width": command.employee_number_width,
            "role_ids": tuple(sorted(str(value) for value in command.role_ids)),
            "additional_permission_ids": tuple(
                sorted(str(value) for value in command.additional_permission_ids)
            ),
            "login_digest": hashlib.sha256(email.encode()).hexdigest()
            if email
            else None,
            "existing_user_id": str(command.existing_user_id)
            if command.existing_user_id
            else None,
            "existing_employee_id": str(command.existing_employee_id)
            if command.existing_employee_id
            else None,
            "phone": command.phone,
            "admin_managed_credential": command.admin_password is not None,
            "require_password_change": command.require_password_change,
        }
        request_digest = _digest(facts)
        now = datetime.now(timezone.utc)
        # Authorization/context reads may have opened an implicit read
        # transaction on the shared session.  The onboarding mutation owns its
        # own atomic transaction and must begin from a clean boundary.
        await session.rollback()
        try:
            async with session.begin():
                company_lock = int.from_bytes(
                    context.company.id.bytes[:8], "big", signed=True
                )
                await session.execute(select(func.pg_advisory_xact_lock(company_lock)))
                existing = await session.scalar(
                    select(IdentityOnboardingRequest)
                    .where(
                        IdentityOnboardingRequest.company_id == context.company.id,
                        IdentityOnboardingRequest.request_key == request_key,
                    )
                    .with_for_update()
                )
                if existing is not None:
                    if existing.request_digest != request_digest:
                        raise OnboardingConflictError(
                            "Onboarding request identity is already bound."
                        )
                    return existing
                branch = await session.scalar(
                    select(Branch)
                    .where(
                        Branch.id == command.branch_id,
                        Branch.company_id == context.company.id,
                        Branch.status == "active",
                        Branch.archived_at.is_(None),
                    )
                    .with_for_update()
                )
                if branch is None:
                    raise OnboardingConflictError(
                        "Active Company Branch was not found."
                    )
                source_employee = None
                credential_repair_receipt: IdentityOnboardingRequest | None = None
                if command.existing_employee_id is not None:
                    source_employee = await session.scalar(
                        select(Employee)
                        .where(
                            Employee.id == command.existing_employee_id,
                            Employee.company_id == context.company.id,
                        )
                        .with_for_update()
                    )
                    same_requested_employee_membership = False
                    if (
                        source_employee is not None
                        and source_employee.membership_id is not None
                        and command.existing_user_id is not None
                    ):
                        same_requested_employee_membership = bool(
                            await session.scalar(
                                select(Membership.id).where(
                                    Membership.id == source_employee.membership_id,
                                    Membership.company_id == context.company.id,
                                    Membership.user_id == command.existing_user_id,
                                    Membership.status == "active",
                                )
                            )
                        )
                    if (
                        source_employee is None
                        or (
                            source_employee.membership_id is not None
                            and not same_requested_employee_membership
                        )
                        or source_employee.status not in {"active", "inactive"}
                        or source_employee.archived_at is not None
                        or source_employee.home_branch_id != branch.id
                        or source_employee.employee_type != command.employee_type
                        or source_employee.first_name != command.first_name.strip()
                        or source_employee.last_name != command.last_name.strip()
                        or source_employee.display_name != command.display_name.strip()
                    ):
                        if (
                            source_employee is not None
                            and source_employee.status
                            not in {
                                "active",
                                "inactive",
                            }
                        ):
                            raise OnboardingConflictError(
                                "Eligible existing Employee is not available for onboarding."
                            )
                        raise OnboardingConflictError(
                            "Source Employee candidate conflicts with current authority."
                        )
                if command.existing_user_id is not None and source_employee is None:
                    linked_employee = await session.scalar(
                        select(Employee)
                        .join(Membership, Membership.id == Employee.membership_id)
                        .where(
                            Membership.user_id == command.existing_user_id,
                            Membership.company_id == context.company.id,
                            Membership.status == "active",
                            Employee.company_id == context.company.id,
                        )
                        .with_for_update()
                    )
                    if linked_employee is not None:
                        if (
                            command.admin_password is None
                            or linked_employee.status != "active"
                            or linked_employee.archived_at is not None
                            or linked_employee.home_branch_id != branch.id
                            or linked_employee.employee_type != command.employee_type
                            or linked_employee.first_name != command.first_name.strip()
                            or linked_employee.last_name != command.last_name.strip()
                            or linked_employee.display_name
                            != command.display_name.strip()
                        ):
                            raise OnboardingConflictError(
                                "Existing Employee identity conflicts with current authority."
                            )
                        source_employee = linked_employee
                        credential_repair_receipt = await session.scalar(
                            select(IdentityOnboardingRequest)
                            .where(
                                IdentityOnboardingRequest.company_id
                                == context.company.id,
                                IdentityOnboardingRequest.user_id
                                == command.existing_user_id,
                                IdentityOnboardingRequest.employee_id
                                == linked_employee.id,
                                IdentityOnboardingRequest.status == "activated",
                            )
                            .order_by(IdentityOnboardingRequest.created_at.desc())
                            .limit(1)
                            .with_for_update()
                        )
                        if credential_repair_receipt is None:
                            raise OnboardingConflictError(
                                "Existing onboarding authority was not found."
                            )
                employee_number = None
                if source_employee is None:
                    policy = await session.scalar(
                        select(EmployeeNumberPolicy)
                        .where(EmployeeNumberPolicy.company_id == context.company.id)
                        .with_for_update()
                    )
                    if policy is None:
                        policy = EmployeeNumberPolicy(
                            company_id=context.company.id,
                            prefix=command.employee_number_prefix,
                            width=command.employee_number_width,
                            next_value=1,
                        )
                        session.add(policy)
                        await session.flush()
                    if (
                        policy.prefix != command.employee_number_prefix
                        or policy.width != command.employee_number_width
                    ):
                        raise OnboardingConflictError(
                            "Employee-number policy conflicts."
                        )
                    employee_number = (
                        f"{policy.prefix}{policy.next_value:0{policy.width}d}"
                    )
                    policy.next_value += 1
                    policy.updated_at = now
                if command.existing_user_id:
                    user = await session.scalar(
                        select(User)
                        .where(User.id == command.existing_user_id)
                        .with_for_update()
                    )
                    if (
                        user is None
                        or user.archived_at is not None
                        or user.email_verified_at is None
                        or (
                            user.status != "active"
                            and not (
                                user.status == "disabled"
                                and command.existing_employee_id is not None
                            )
                        )
                    ):
                        raise OnboardingConflictError(
                            "Eligible existing User was not found."
                        )
                    membership = await session.scalar(
                        select(Membership)
                        .where(
                            Membership.user_id == user.id,
                            Membership.company_id == context.company.id,
                        )
                        .with_for_update()
                    )
                    if membership is None:
                        raise OnboardingConflictError(
                            "Eligible existing Membership was not found."
                        )
                    if user.status != "active" or membership.status != "active":
                        if (
                            source_employee is None
                            or user.status != "disabled"
                            or membership.status != "revoked"
                        ):
                            raise OnboardingConflictError(
                                "Eligible existing User and Membership were not found."
                            )
                        user.status = "active"
                        user.disabled_at = None
                        user.authorization_version += 1
                        membership.status = "active"
                        membership.revoked_at = None
                        membership.revoked_by_user_id = None
                        membership.accepted_at = membership.accepted_at or now
                    credential = await session.scalar(
                        select(UserCredential)
                        .where(UserCredential.user_id == user.id)
                        .with_for_update()
                    )
                    if credential is None:
                        raise OnboardingConflictError(
                            "Eligible existing credential was not found."
                        )
                    if command.admin_password is not None:
                        replacement = credential_service.build_initial_credential(
                            user_id=user.id,
                            password=command.admin_password,
                            now=now,
                        )
                        credential.password_hash = replacement.password_hash
                        credential.password_changed_at = replacement.password_changed_at
                        credential.failed_login_count = 0
                        credential.last_failed_login_at = None
                        credential.locked_until = None
                        credential.credential_version += 1
                        if command.require_password_change:
                            credential.password_change_required = True
                            credential.password_change_required_at = now
                            credential.password_change_required_reason_code = (
                                "administrator_required"
                            )
                            credential.password_change_required_by_user_id = (
                                context.user.id
                            )
                            credential.password_change_required_company_id = (
                                context.company.id
                            )
                        else:
                            credential.password_change_required = False
                            credential.password_change_required_at = None
                            credential.password_change_required_reason_code = None
                            credential.password_change_required_by_user_id = None
                            credential.password_change_required_company_id = None
                            credential.password_change_required_cleared_at = None
                        await AuthenticationService.revoke_user_sessions(
                            session,
                            user_id=user.id,
                            reason="administrator_password_reset",
                            now=now,
                        )
                        BusinessEventService.stage(
                            session,
                            BusinessEventCreate(
                                event_type=EventType.IDENTITY_PASSWORD_RESET_COMPLETED,
                                entity_type="user_identity",
                                entity_id=user.id,
                                company_id=context.company.id,
                                branch_id=branch.id,
                                user_id=context.user.id,
                                payload={
                                    "require_password_change": (
                                        command.require_password_change
                                    )
                                },
                            ),
                        )
                        audit_service.stage(
                            session,
                            AuditEntry(
                                action="identity.password_reset_completed",
                                resource_type="user_identity",
                                resource_id=user.id,
                                actor_user_id=context.user.id,
                                company_id=context.company.id,
                                branch_id=branch.id,
                                details={
                                    "require_password_change": (
                                        command.require_password_change
                                    )
                                },
                            ),
                        )
                    linked_employee = await session.scalar(
                        select(Employee.id).where(
                            Employee.membership_id == membership.id
                        )
                    )
                    if linked_employee is not None:
                        linked_record = await session.scalar(
                            select(Employee)
                            .where(Employee.id == linked_employee)
                            .with_for_update()
                        )
                        same_canonical_employee = (
                            source_employee is not None
                            and linked_record is not None
                            and linked_record.id == source_employee.id
                        )
                        inactive_duplicate_is_compatible = (
                            source_employee is not None
                            and linked_record is not None
                            and linked_record.status == "inactive"
                            and linked_record.company_id == source_employee.company_id
                            and linked_record.home_branch_id
                            == source_employee.home_branch_id
                            and linked_record.display_name
                            == source_employee.display_name
                        )
                        if not (
                            same_canonical_employee or inactive_duplicate_is_compatible
                        ):
                            raise OnboardingConflictError(
                                "Membership is already linked to an Employee."
                            )
                        # Preserve the inactive historical/diagnostic row while
                        # atomically reusing the explicitly matched canonical
                        # Employee identity for this login.
                        if not same_canonical_employee:
                            assert linked_record is not None
                            linked_record.membership_id = None
                            await session.flush()
                    if credential_repair_receipt is not None:
                        return credential_repair_receipt
                    issue_invitation = False
                else:
                    assert email is not None
                    if await session.scalar(
                        select(User.id).where(User.normalized_email == email)
                    ):
                        raise OnboardingConflictError("Login identity already exists.")
                    user = User(
                        normalized_email=email,
                        first_name=command.first_name.strip(),
                        last_name=command.last_name.strip(),
                        display_name=command.display_name.strip(),
                        status="active"
                        if command.admin_password is not None
                        else "invited",
                        email_verified_at=now
                        if command.admin_password is not None
                        else None,
                    )
                    session.add(user)
                    await session.flush()
                    membership = Membership(
                        user_id=user.id,
                        company_id=context.company.id,
                        status="active"
                        if command.admin_password is not None
                        else "invited",
                        default_branch_id=branch.id,
                        has_all_branch_access=False,
                        invited_at=now,
                        accepted_at=now if command.admin_password is not None else None,
                    )
                    session.add(membership)
                    await session.flush()
                    session.add(
                        MembershipBranchAccess(
                            membership_id=membership.id,
                            branch_id=branch.id,
                            assigned_by_user_id=context.user.id,
                        )
                    )
                    issue_invitation = command.admin_password is None
                    if command.admin_password is not None:
                        credential = credential_service.build_initial_credential(
                            user_id=user.id,
                            password=command.admin_password,
                            now=now,
                        )
                        if command.require_password_change:
                            credential.password_change_required = True
                            credential.password_change_required_at = now
                            credential.password_change_required_reason_code = (
                                "administrator_required"
                            )
                            credential.password_change_required_by_user_id = (
                                context.user.id
                            )
                            credential.password_change_required_company_id = (
                                context.company.id
                            )
                        session.add(credential)
                if source_employee is None:
                    assert employee_number is not None
                    employee = Employee(
                        company_id=context.company.id,
                        membership_id=membership.id,
                        home_branch_id=branch.id,
                        employee_number=employee_number,
                        first_name=command.first_name.strip(),
                        last_name=command.last_name.strip(),
                        display_name=command.display_name.strip(),
                        phone=command.phone,
                        employee_type=command.employee_type,
                        status="active",
                        created_by_user_id=context.user.id,
                        updated_by_user_id=context.user.id,
                    )
                    session.add(employee)
                else:
                    employee = source_employee
                    employee.membership_id = membership.id
                    employee.phone = command.phone
                    employee.status = "active"
                    employee.updated_by_user_id = context.user.id
                await session.flush()
                for role_id in sorted(set(command.role_ids), key=str):
                    role = await session.scalar(
                        select(Role).where(
                            Role.id == role_id,
                            Role.company_id == context.company.id,
                            Role.status == "active",
                            Role.archived_at.is_(None),
                        )
                    )
                    if role is None:
                        raise OnboardingConflictError(
                            "Approved Company role was not found."
                        )
                    existing_assignment = await session.scalar(
                        select(MembershipRole.id).where(
                            MembershipRole.membership_id == membership.id,
                            MembershipRole.role_id == role.id,
                            MembershipRole.revoked_at.is_(None),
                        )
                    )
                    if existing_assignment is None:
                        session.add(
                            MembershipRole(
                                company_id=context.company.id,
                                membership_id=membership.id,
                                role_id=role.id,
                                assigned_by_user_id=context.user.id,
                            )
                        )
                if command.additional_permission_ids:
                    permission_ids = tuple(
                        sorted(set(command.additional_permission_ids), key=str)
                    )
                    permissions = tuple(
                        await session.scalars(
                            select(Permission).where(
                                Permission.id.in_(permission_ids),
                                Permission.status == "active",
                                Permission.retired_at.is_(None),
                            )
                        )
                    )
                    if {item.id for item in permissions} != set(permission_ids):
                        raise OnboardingConflictError(
                            "Approved Company permission was not found."
                        )
                    profile_role = Role(
                        company_id=context.company.id,
                        code=f"EMPLOYEE_PROFILE_{request_digest[:20].upper()}",
                        name=f"Employee permission profile {employee.employee_number}",
                        description="Explicit additive Employee permission profile.",
                        status="active",
                        is_system=False,
                        created_by_user_id=context.user.id,
                        updated_by_user_id=context.user.id,
                    )
                    session.add(profile_role)
                    await session.flush()
                    session.add_all(
                        RolePermission(
                            role_id=profile_role.id,
                            permission_id=permission.id,
                            assigned_by_user_id=context.user.id,
                        )
                        for permission in permissions
                    )
                    session.add(
                        MembershipRole(
                            company_id=context.company.id,
                            membership_id=membership.id,
                            role_id=profile_role.id,
                            assigned_by_user_id=context.user.id,
                        )
                    )
                    user.authorization_version += 1
                existing_employee_request = None
                if (
                    command.existing_user_id is not None
                    and command.existing_employee_id is not None
                ):
                    existing_employee_request = await session.scalar(
                        select(IdentityOnboardingRequest)
                        .where(
                            IdentityOnboardingRequest.company_id == context.company.id,
                            IdentityOnboardingRequest.employee_id == employee.id,
                        )
                        .order_by(IdentityOnboardingRequest.created_at.desc())
                        .limit(1)
                    )
                if existing_employee_request is not None:
                    return existing_employee_request
                record = IdentityOnboardingRequest(
                    company_id=context.company.id,
                    branch_id=branch.id,
                    employee_id=employee.id,
                    user_id=user.id,
                    membership_id=membership.id,
                    request_key=request_key,
                    request_digest=request_digest,
                    masked_login=_masked(user.normalized_email),
                    status="activated" if not issue_invitation else "invited",
                    initiated_by_user_id=context.user.id,
                    activated_at=now if not issue_invitation else None,
                )
                session.add(record)
                await session.flush()
                if issue_invitation:
                    assert key_id is not None and cipher is not None
                    secret = self.tokens.generate_token()
                    token_hash = self.tokens.hash_token(secret)
                    invitation = IdentityOnboardingInvitation(
                        onboarding_request_id=record.id,
                        token_hash=token_hash,
                        status="pending",
                        issued_by_user_id=context.user.id,
                        issued_at=now,
                        expires_at=now
                        + timedelta(
                            seconds=self.configuration.identity_onboarding_invitation_lifetime_seconds
                        ),
                        safe_digest=_digest(
                            {"request": str(record.id), "token_hash": token_hash}
                        ),
                    )
                    session.add(invitation)
                    await session.flush()
                    nonce = os.urandom(12)
                    ciphertext = cipher.encrypt(
                        nonce, secret.encode(), str(invitation.id).encode()
                    )
                    session.add(
                        ProtectedInvitationDeliveryEnvelope(
                            invitation_id=invitation.id,
                            key_id=key_id,
                            nonce=nonce,
                            ciphertext=ciphertext,
                            status="pending",
                        )
                    )
                    await self._enqueue_delivery(
                        session,
                        company_id=context.company.id,
                        branch_id=branch.id,
                        invitation_id=invitation.id,
                        recipient=user.normalized_email,
                        request_key=f"identity-onboarding:{invitation.id}",
                        now=now,
                    )
                    self._evidence(
                        session,
                        context,
                        record,
                        EventType.IDENTITY_INVITATION_ISSUED,
                    )
                self._evidence(
                    session, context, record, EventType.IDENTITY_ONBOARDING_INITIATED
                )
            return record
        except IntegrityError as error:
            await session.rollback()
            raise OnboardingConflictError(
                "Onboarding identity conflicts with current authority."
            ) from error

    async def activate(
        self, session: AsyncSession, *, token: str, password: str
    ) -> IdentityOnboardingRequest:
        token_hash = self.tokens.hash_token(token)
        now = datetime.now(timezone.utc)
        if await self._mark_expired(session, token_hash=token_hash, now=now):
            raise OnboardingConflictError("Invitation is invalid.")
        async with session.begin():
            invitation = await session.scalar(
                select(IdentityOnboardingInvitation)
                .where(IdentityOnboardingInvitation.token_hash == token_hash)
                .with_for_update()
            )
            if invitation is None or invitation.status != "pending":
                raise OnboardingConflictError("Invitation is invalid.")
            if invitation.expires_at <= now:
                raise OnboardingConflictError("Invitation is invalid.")
            record = await session.scalar(
                select(IdentityOnboardingRequest)
                .where(IdentityOnboardingRequest.id == invitation.onboarding_request_id)
                .with_for_update()
            )
            if record is None or record.status != "invited":
                raise OnboardingConflictError("Invitation is invalid.")
            # Public activation starts with a bearer token, so there is no
            # authenticated tenant context yet. The invitation lookup has
            # already bound the request to this exact onboarding record;
            # project that verified company/branch into the current
            # transaction before reading or mutating tenant-scoped rows.
            set_database_tenant_context(record.company_id, (record.branch_id,))
            await apply_database_tenant_context(session)
            user = await session.scalar(
                select(User).where(User.id == record.user_id).with_for_update()
            )
            membership = await session.scalar(
                select(Membership)
                .where(Membership.id == record.membership_id)
                .with_for_update()
            )
            employee = await session.scalar(
                select(Employee)
                .where(Employee.id == record.employee_id)
                .with_for_update()
            )
            if (
                user is None
                or membership is None
                or employee is None
                or membership.user_id != user.id
                or membership.company_id != record.company_id
                or employee.company_id != record.company_id
                or employee.membership_id != membership.id
                or membership.default_branch_id != record.branch_id
                or employee.home_branch_id != record.branch_id
            ):
                raise OnboardingConflictError("Invitation scope is invalid.")
            if await session.scalar(
                select(UserCredential.id).where(UserCredential.user_id == user.id)
            ):
                raise OnboardingConflictError("Credential already exists.")
            session.add(
                credential_service.build_initial_credential(
                    user_id=user.id, password=password, now=now
                )
            )
            user.status = "active"
            user.email_verified_at = now
            membership.status = "active"
            membership.accepted_at = now
            invitation.status = "consumed"
            invitation.consumed_at = now
            record.status = "activated"
            record.activated_at = now
            envelope = await session.scalar(
                select(ProtectedInvitationDeliveryEnvelope)
                .where(
                    ProtectedInvitationDeliveryEnvelope.invitation_id == invitation.id
                )
                .with_for_update()
            )
            if envelope is not None:
                envelope.ciphertext = b""
                envelope.nonce = b""
                envelope.status = "destroyed"
                envelope.destroyed_at = now
            BusinessEventService.stage(
                session,
                BusinessEventCreate(
                    event_type=EventType.IDENTITY_ONBOARDING_ACTIVATED,
                    entity_type="identity_onboarding",
                    entity_id=record.id,
                    company_id=record.company_id,
                    user_id=user.id,
                    payload={
                        "employee_id": str(employee.id),
                        "membership_id": str(membership.id),
                    },
                ),
            )
            audit_service.stage(
                session,
                AuditEntry(
                    action="identity.onboarding_activated",
                    resource_type="identity_onboarding",
                    resource_id=record.id,
                    actor_user_id=user.id,
                    company_id=record.company_id,
                    branch_id=record.branch_id,
                ),
            )
        return record

    async def claim_protected_delivery(
        self,
        session: AsyncSession,
        *,
        invitation_id: UUID | None = None,
        context: AuthorizationContext | None = None,
        request_id: UUID | None = None,
    ) -> ProtectedInvitationDelivery:
        """Internal provider boundary; never exposed by an HTTP route."""
        if (invitation_id is None) == (request_id is None):
            raise OnboardingConflictError("Protected delivery is unavailable.")
        now = datetime.now(timezone.utc)
        async with session.begin():
            request: IdentityOnboardingRequest | None = None
            if request_id is not None:
                if context is None:
                    raise OnboardingConflictError(
                        "Protected delivery scope is unavailable."
                    )
                request = await session.scalar(
                    select(IdentityOnboardingRequest).where(
                        IdentityOnboardingRequest.id == request_id,
                        IdentityOnboardingRequest.company_id == context.company.id,
                        IdentityOnboardingRequest.status == "invited",
                    )
                )
                if request is None or not context.can_access_branch(request.branch_id):
                    raise OnboardingConflictError(
                        "Protected delivery scope is unavailable."
                    )
                invitation = await session.scalar(
                    select(IdentityOnboardingInvitation)
                    .where(
                        IdentityOnboardingInvitation.onboarding_request_id
                        == request.id,
                        IdentityOnboardingInvitation.status == "pending",
                    )
                    .with_for_update()
                )
                invitation_id = invitation.id if invitation is not None else None
            invitation = await session.scalar(
                select(IdentityOnboardingInvitation)
                .where(IdentityOnboardingInvitation.id == invitation_id)
                .with_for_update()
            )
            envelope = await session.scalar(
                select(ProtectedInvitationDeliveryEnvelope)
                .where(
                    ProtectedInvitationDeliveryEnvelope.invitation_id == invitation_id
                )
                .with_for_update()
            )
            if (
                invitation is None
                or invitation.status != "pending"
                or invitation.expires_at <= now
                or envelope is None
                or envelope.status not in {"pending", "claimed"}
            ):
                raise OnboardingConflictError("Protected delivery is unavailable.")
            encoded = self._delivery_keyring().get(envelope.key_id)
            if not encoded:
                raise OnboardingConflictError("Protected delivery key is unavailable.")
            try:
                cipher = AESGCM(base64.urlsafe_b64decode(encoded))
                secret = cipher.decrypt(
                    envelope.nonce,
                    envelope.ciphertext,
                    str(invitation.id).encode(),
                ).decode()
            except (ValueError, TypeError) as error:
                raise OnboardingConflictError(
                    "Protected delivery is unavailable."
                ) from error
            if request is None:
                request = await session.scalar(
                    select(IdentityOnboardingRequest).where(
                        IdentityOnboardingRequest.id == invitation.onboarding_request_id
                    )
                )
            user = (
                await session.scalar(select(User).where(User.id == request.user_id))
                if request
                else None
            )
            if request is None or user is None:
                raise OnboardingConflictError(
                    "Protected delivery scope is unavailable."
                )
            if context is not None:
                envelope.ciphertext = b""
                envelope.nonce = b""
                envelope.status = "delivered"
                envelope.destroyed_at = now
                audit_service.stage(
                    session,
                    AuditEntry(
                        action="identity.onboarding_owner_claimed",
                        resource_type="identity_onboarding",
                        resource_id=request.id,
                        actor_user_id=context.user.id,
                        company_id=request.company_id,
                        branch_id=request.branch_id,
                        details={"invitation_id": str(invitation.id)},
                    ),
                )
            else:
                envelope.status = "claimed"
            return ProtectedInvitationDelivery(
                invitation.id, user.normalized_email, secret
            )

    async def claim_protected_delivery_for_owner(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        request_id: UUID,
    ) -> ProtectedInvitationDelivery:
        """Claim once for an authorized owner in an explicitly non-Production runtime."""
        self._require_admin(context)
        if self.configuration.environment not in {"development", "test", "preview"}:
            raise OnboardingConflictError(
                "Owner-mediated protected delivery is unavailable."
            )
        return await self.claim_protected_delivery(
            session,
            context=context,
            request_id=request_id,
        )

    async def retry_definitive_invitation_rejection(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
        request_id: UUID,
    ) -> tuple[IdentityOnboardingInvitation, NotificationOutbox]:
        """Schedule one Preview-only retry of the original rejected invitation."""
        self._require_admin(context)
        if self.configuration.environment not in {"development", "test", "preview"}:
            raise OnboardingConflictError("Invitation delivery retry is unavailable.")
        now = datetime.now(timezone.utc)
        async with session.begin():
            request = await session.scalar(
                select(IdentityOnboardingRequest)
                .where(
                    IdentityOnboardingRequest.id == request_id,
                    IdentityOnboardingRequest.company_id == context.company.id,
                    IdentityOnboardingRequest.status == "invited",
                )
                .with_for_update()
            )
            if request is None or not context.can_access_branch(request.branch_id):
                raise OnboardingConflictError(
                    "Invitation delivery retry is unavailable."
                )
            invitation = await session.scalar(
                select(IdentityOnboardingInvitation)
                .where(
                    IdentityOnboardingInvitation.onboarding_request_id == request.id,
                    IdentityOnboardingInvitation.status == "pending",
                )
                .with_for_update()
            )
            envelope = (
                await session.scalar(
                    select(ProtectedInvitationDeliveryEnvelope)
                    .where(
                        ProtectedInvitationDeliveryEnvelope.invitation_id
                        == invitation.id
                    )
                    .with_for_update()
                )
                if invitation is not None
                else None
            )
            user = await session.get(User, request.user_id)
            if (
                invitation is None
                or invitation.expires_at <= now
                or envelope is None
                or envelope.status not in {"pending", "claimed"}
                or not envelope.ciphertext
                or not envelope.nonce
                or user is None
            ):
                raise OnboardingConflictError(
                    "Invitation delivery retry is unavailable."
                )
            message = await session.scalar(
                select(NotificationOutbox).where(
                    NotificationOutbox.company_id == context.company.id,
                    NotificationOutbox.branch_id == request.branch_id,
                    NotificationOutbox.recipient_reference
                    == f"invitation:{invitation.id}",
                    NotificationOutbox.recipient == user.normalized_email,
                )
            )
            if message is None:
                raise OnboardingConflictError(
                    "Invitation delivery retry is unavailable."
                )
            reason_digest = _digest(
                {
                    "action": "owner_authorized_definitive_rejection_retry",
                    "request_id": str(request.id),
                    "invitation_id": str(invitation.id),
                    "message_id": str(message.id),
                }
            )
            retried = (
                await NotificationOutboxRepository.authorize_definitive_rejection_retry(
                    session,
                    notification_id=message.id,
                    company_id=context.company.id,
                    branch_id=request.branch_id,
                    actor_user_id=context.user.id,
                    retried_at=now,
                    reason_digest=reason_digest,
                )
            )
            if retried is None:
                raise OnboardingConflictError(
                    "Invitation delivery retry is unavailable."
                )
            audit_service.stage(
                session,
                AuditEntry(
                    action="identity.onboarding_delivery_retry_scheduled",
                    resource_type="identity_onboarding",
                    resource_id=request.id,
                    actor_user_id=context.user.id,
                    company_id=request.company_id,
                    branch_id=request.branch_id,
                    details={
                        "invitation_id": str(invitation.id),
                        "message_id": str(retried.id),
                    },
                ),
            )
        return invitation, retried

    async def complete_protected_delivery(
        self, session: AsyncSession, *, invitation_id: UUID
    ) -> None:
        now = datetime.now(timezone.utc)
        async with session.begin():
            envelope = await session.scalar(
                select(ProtectedInvitationDeliveryEnvelope)
                .where(
                    ProtectedInvitationDeliveryEnvelope.invitation_id == invitation_id
                )
                .with_for_update()
            )
            if envelope is None or envelope.status != "claimed":
                raise OnboardingConflictError("Protected delivery is not claimed.")
            envelope.ciphertext = b""
            envelope.nonce = b""
            envelope.status = "delivered"
            envelope.destroyed_at = now

    async def revoke(
        self, session: AsyncSession, *, context: AuthorizationContext, request_id: UUID
    ) -> IdentityOnboardingRequest:
        self._require_admin(context)
        now = datetime.now(timezone.utc)
        async with session.begin():
            record = await session.scalar(
                select(IdentityOnboardingRequest)
                .where(
                    IdentityOnboardingRequest.id == request_id,
                    IdentityOnboardingRequest.company_id == context.company.id,
                )
                .with_for_update()
            )
            if (
                record is None
                or not context.can_access_branch(record.branch_id)
                or record.status == "activated"
            ):
                raise OnboardingConflictError("Pending onboarding was not found.")
            invitation = await session.scalar(
                select(IdentityOnboardingInvitation)
                .where(
                    IdentityOnboardingInvitation.onboarding_request_id == record.id,
                    IdentityOnboardingInvitation.status == "pending",
                )
                .with_for_update()
            )
            if invitation is not None:
                invitation.status = "revoked"
                invitation.revoked_at = now
                await self._destroy_envelope(session, invitation.id, now)
            record.status = "revoked"
            self._evidence(
                session, context, record, EventType.IDENTITY_INVITATION_REVOKED
            )
        return record

    async def reissue(
        self, session: AsyncSession, *, context: AuthorizationContext, request_id: UUID
    ) -> IdentityOnboardingRequest:
        self._require_admin(context)
        key_id, cipher = self._delivery_cipher()
        now = datetime.now(timezone.utc)
        async with session.begin():
            record = await session.scalar(
                select(IdentityOnboardingRequest)
                .where(
                    IdentityOnboardingRequest.id == request_id,
                    IdentityOnboardingRequest.company_id == context.company.id,
                    IdentityOnboardingRequest.status == "invited",
                )
                .with_for_update()
            )
            if record is None:
                raise OnboardingConflictError("Pending onboarding was not found.")
            if not context.can_access_branch(record.branch_id):
                raise OnboardingConflictError("Pending onboarding was not found.")
            prior = await session.scalar(
                select(IdentityOnboardingInvitation)
                .where(
                    IdentityOnboardingInvitation.onboarding_request_id == record.id,
                    IdentityOnboardingInvitation.status == "pending",
                )
                .with_for_update()
            )
            secret = self.tokens.generate_token()
            token_hash = self.tokens.hash_token(secret)
            replacement = IdentityOnboardingInvitation(
                onboarding_request_id=record.id,
                token_hash=token_hash,
                status="pending",
                issued_by_user_id=context.user.id,
                issued_at=now,
                expires_at=now
                + timedelta(
                    seconds=self.configuration.identity_onboarding_invitation_lifetime_seconds
                ),
                safe_digest=_digest(
                    {"request": str(record.id), "token_hash": token_hash}
                ),
            )
            session.add(replacement)
            await session.flush()
            if prior is not None:
                prior.status = "superseded"
                prior.superseded_by_id = replacement.id
                await self._destroy_envelope(session, prior.id, now)
            nonce = os.urandom(12)
            session.add(
                ProtectedInvitationDeliveryEnvelope(
                    invitation_id=replacement.id,
                    key_id=key_id,
                    nonce=nonce,
                    ciphertext=cipher.encrypt(
                        nonce, secret.encode(), str(replacement.id).encode()
                    ),
                    status="pending",
                )
            )
            user = await session.scalar(select(User).where(User.id == record.user_id))
            if user is None:
                raise OnboardingConflictError("Onboarding User was not found.")
            await self._enqueue_delivery(
                session,
                company_id=context.company.id,
                branch_id=record.branch_id,
                invitation_id=replacement.id,
                recipient=user.normalized_email,
                request_key=f"identity-onboarding:{replacement.id}",
                now=now,
            )
            self._evidence(
                session, context, record, EventType.IDENTITY_INVITATION_SUPERSEDED
            )
            self._evidence(
                session, context, record, EventType.IDENTITY_INVITATION_ISSUED
            )
        return record

    async def get(
        self, session: AsyncSession, *, context: AuthorizationContext, request_id: UUID
    ) -> IdentityOnboardingRequest:
        self._require_admin(context)
        record = await session.scalar(
            select(IdentityOnboardingRequest).where(
                IdentityOnboardingRequest.id == request_id,
                IdentityOnboardingRequest.company_id == context.company.id,
            )
        )
        if record is None or not context.can_access_branch(record.branch_id):
            raise OnboardingConflictError("Onboarding was not found.")
        return record

    async def _destroy_envelope(
        self, session: AsyncSession, invitation_id: UUID, now: datetime
    ) -> None:
        envelope = await session.scalar(
            select(ProtectedInvitationDeliveryEnvelope)
            .where(ProtectedInvitationDeliveryEnvelope.invitation_id == invitation_id)
            .with_for_update()
        )
        if envelope is not None:
            envelope.ciphertext = b""
            envelope.nonce = b""
            envelope.status = "destroyed"
            envelope.destroyed_at = now

    @staticmethod
    async def _mark_expired(
        session: AsyncSession, *, token_hash: str, now: datetime
    ) -> bool:
        """Persist expiry before rejection without ever making a token reusable."""
        async with session.begin():
            invitation = await session.scalar(
                select(IdentityOnboardingInvitation)
                .where(IdentityOnboardingInvitation.token_hash == token_hash)
                .with_for_update()
            )
            if (
                invitation is not None
                and invitation.status == "pending"
                and invitation.expires_at <= now
            ):
                invitation.status = "expired"
                envelope = await session.scalar(
                    select(ProtectedInvitationDeliveryEnvelope)
                    .where(
                        ProtectedInvitationDeliveryEnvelope.invitation_id
                        == invitation.id
                    )
                    .with_for_update()
                )
                if envelope is not None:
                    envelope.ciphertext = b""
                    envelope.nonce = b""
                    envelope.status = "destroyed"
                    envelope.destroyed_at = now
                return True
        return False

    @staticmethod
    async def _enqueue_delivery(
        session: AsyncSession,
        *,
        company_id: UUID,
        branch_id: UUID | None,
        invitation_id: UUID,
        recipient: str,
        request_key: str,
        now: datetime,
    ) -> None:
        await NotificationOutboxRepository.enqueue(
            session,
            notification_type="identity.onboarding_invitation",
            template_identifier="identity-onboarding-invitation-v1",
            recipient=recipient,
            payload={"invitation_id": str(invitation_id), "protected_envelope": True},
            correlation_id=uuid4(),
            idempotency_key=request_key,
            scheduled_at=now,
            now=now,
            company_id=company_id,
            branch_id=branch_id,
            channel="email",
            recipient_reference=f"invitation:{invitation_id}",
            source_action="identity.invitation.issued",
            template_version="identity-onboarding-invitation-v1",
        )

    @staticmethod
    def _evidence(
        session: AsyncSession,
        context: AuthorizationContext,
        record: IdentityOnboardingRequest,
        event_type: EventType,
    ) -> None:
        payload: dict[str, object] = {
            "employee_id": str(record.employee_id),
            "membership_id": str(record.membership_id),
            "status": record.status,
            "request_digest": record.request_digest,
        }
        BusinessEventService.stage(
            session,
            BusinessEventCreate(
                event_type=event_type,
                entity_type="identity_onboarding",
                entity_id=record.id,
                company_id=record.company_id,
                branch_id=record.branch_id,
                user_id=context.user.id,
                payload=payload,
            ),
        )
        audit_service.stage(
            session,
            AuditEntry(
                action=event_type.value,
                resource_type="identity_onboarding",
                resource_id=record.id,
                actor_user_id=context.user.id,
                company_id=record.company_id,
                branch_id=record.branch_id,
                details=payload,
            ),
        )


identity_onboarding_service = IdentityOnboardingService()
