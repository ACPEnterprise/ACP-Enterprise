#!/usr/bin/env python3
"""Contain every identity in one explicitly disposable acceptance tenant.

This is a fail-closed, host-side emergency containment operation.  It uses
the application's authentication/session services, never reads passwords or
tokens, and refuses to run unless the caller explicitly identifies a
development/test disposable runtime.  It is not a production credential
rotation mechanism.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select

# Import the application module so every mapped relationship is registered
# before the containment query configures SQLAlchemy's mapper registry.
import app.main  # noqa: F401,E402
from app.core.config import settings
from app.database.session import AsyncSessionFactory
from app.database.tenant_context import set_database_identity_context, set_database_tenant_context
from app.platform.audit.service import AuditEntry, audit_service
from app.platform.auth.models import AuthenticationSession
from app.platform.auth.services import AuthenticationService
from app.platform.company.membership_models import Membership
from app.platform.company.models import Company
from app.platform.employees.models import Employee
from app.platform.permissions.codes import AdministrationPermission
from app.platform.permissions.models import MembershipRole, Permission, Role, RolePermission
from app.platform.users.models import User, UserCredential


def _check_runtime_guard(environment_id: str) -> None:
    if settings.environment not in {"development", "test", "preview"}:
        raise SystemExit("refusing containment outside development/test")
    if os.environ.get("TWELVEHATS_DISPOSABLE_RUNTIME") != "1":
        raise SystemExit("TWELVEHATS_DISPOSABLE_RUNTIME=1 is required")
    if not environment_id.startswith("acp_application_acceptance_"):
        raise SystemExit("refusing containment for a non-acceptance environment")


async def contain(*, company_id: UUID, actor_user_id: UUID, environment_id: str) -> dict[str, int | str]:
    _check_runtime_guard(environment_id)
    now = datetime.now(timezone.utc)
    # Establish the same request-scoped RLS context used by the application
    # before opening the transaction.  This prevents the containment operation
    # from bypassing tenant isolation while still allowing the explicit
    # disposable-tenant operation to see its own identities.
    set_database_tenant_context(company_id)
    set_database_identity_context(actor_user_id)
    async with AsyncSessionFactory() as session:
        async with session.begin():
            company = await session.scalar(
                select(Company).where(Company.id == company_id).with_for_update()
            )
            if company is None or company.status != "active":
                raise SystemExit("disposable company was not found or is not active")
            actor = await session.scalar(select(User).where(User.id == actor_user_id))
            if actor is None:
                raise SystemExit("containment actor was not found")
            actor_membership = await session.scalar(
                select(Membership)
                .where(
                    Membership.company_id == company_id,
                    Membership.user_id == actor_user_id,
                    Membership.status == "active",
                )
                .with_for_update()
            )
            if actor_membership is None:
                raise SystemExit("containment actor is not an active member of the target company")
            actor_is_admin = await session.scalar(
                select(Permission.id)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .join(Role, Role.id == RolePermission.role_id)
                .join(MembershipRole, MembershipRole.role_id == Role.id)
                .where(
                    MembershipRole.membership_id == actor_membership.id,
                    MembershipRole.company_id == company_id,
                    MembershipRole.revoked_at.is_(None),
                    Role.company_id == company_id,
                    Role.status == "active",
                    Permission.code == AdministrationPermission.COMPANY_ADMINISTER,
                    Permission.status == "active",
                )
            )
            if actor_is_admin is None:
                raise SystemExit("containment actor lacks COMPANY_ADMINISTER in the target company")
            rows = (
                await session.execute(
                    select(User, Membership)
                    .join(Membership, Membership.user_id == User.id)
                    .where(Membership.company_id == company_id)
                    .with_for_update()
                )
            ).all()
            user_ids: set[UUID] = set()
            session_count = 0
            membership_count = 0
            credential_count = 0
            for user, membership in rows:
                user_ids.add(user.id)
                if membership.status == "active":
                    membership.status = "revoked"
                    membership.revoked_at = now
                    membership.revoked_by_user_id = actor_user_id
                    membership_count += 1
                if user.status != "locked":
                    user.status = "locked"
                    user.disabled_at = now
                    user.authorization_version += 1
                credential = await session.scalar(
                    select(UserCredential)
                    .where(UserCredential.user_id == user.id)
                    .with_for_update()
                )
                if credential is not None:
                    credential.credential_version += 1
                    credential_count += 1
                active_before = list(
                    await session.scalars(
                        select(AuthenticationSession).where(
                            AuthenticationSession.user_id == user.id,
                            AuthenticationSession.status == "active",
                        )
                    )
                )
                session_count += len(active_before)
                await AuthenticationService.revoke_user_sessions(
                    session,
                    user_id=user.id,
                    reason="disposable_acceptance_tenant_contained",
                    now=now,
                    revoked_by_user_id=actor_user_id,
                )
                audit_service.stage(
                    session,
                    AuditEntry(
                        action="security.disposable_identity_contained",
                        resource_type="user",
                        resource_id=user.id,
                        actor_user_id=actor_user_id,
                        company_id=company_id,
                        reason_code="disposable_acceptance_teardown",
                        details={
                            "environment_id": environment_id,
                            "credential_invalidated": True,
                            "sessions_revoked": True,
                            "membership_revoked": True,
                        },
                        occurred_at=now,
                    ),
                )
            return {
                "environment_id": environment_id,
                "users_contained": len(user_ids),
                "memberships_revoked": membership_count,
                "credentials_invalidated": credential_count,
                "sessions_revoked": session_count,
            }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", type=UUID, required=True)
    parser.add_argument("--actor-user-id", type=UUID, required=True)
    parser.add_argument("--environment-id", required=True)
    args = parser.parse_args()
    result = asyncio.run(
        contain(
            company_id=args.company_id,
            actor_user_id=args.actor_user_id,
            environment_id=args.environment_id,
        )
    )
    print("disposable tenant containment: PASS")
    for key, value in result.items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
