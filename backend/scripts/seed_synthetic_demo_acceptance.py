"""Create the guarded preserved Sales Demo fixture for disposable acceptance.

This command is intentionally usable only in the isolated acceptance runtime.
It publishes the approved agreement, creates a separate Demo-only identity,
and invokes the same preserved-company restoration service used by the hosted
operator.  It never changes the bootstrap credentials and emits only tenant
identities and non-secret counts.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from uuid import UUID, uuid4

from app import main as application_model_registry  # noqa: F401
from app.access_agreements.models import AccessAgreementDocument
from app.access_agreements.service import SALES_DEMO_AGREEMENT_CODE
from app.core.config import settings
from app.database.session import (
    AsyncSessionFactory,
    apply_database_tenant_context,
    engine,
)
from app.database.tenant_context import (
    clear_database_tenant_context,
    set_database_tenant_context,
)
from app.demo.enrichment import demo_enrichment_service
from app.demo.service import PRESERVED_DEMO_COMPANY_ID, sales_demo_service
from app.platform.auth.passwords import PasswordService
from app.platform.company.membership_models import Membership
from app.platform.company.models import Company
from app.platform.permissions.authorization import AuthorizationContext
from app.platform.users.models import UserCredential
from app.platform.users.models import User
from sqlalchemy import select


AGREEMENT_SOURCE = Path(
    os.getenv(
        "SALES_DEMO_AGREEMENT_SOURCE",
        "/app/docs/legal/TwelveHats_NDA_v1.0_Approved_Source.md",
    )
)
AGREEMENT_TITLE = "TWELVEHATS — CONFIDENTIALITY, NON-DISCLOSURE, INTELLECTUAL PROPERTY PROTECTION & RESTRICTED SYSTEM ACCESS AGREEMENT"
AGREEMENT_VERSION = 1
AGREEMENT_SHA256 = "aaf90aafe6aa6e10ef1ae7bc9d002634cad7fd36018a9279d77153fd5d804fd6"


async def publish_agreement(*, created_by_user_id: UUID) -> dict[str, object]:
    content_bytes = AGREEMENT_SOURCE.read_bytes()
    digest = hashlib.sha256(content_bytes).hexdigest()
    if digest != AGREEMENT_SHA256:
        raise RuntimeError(f"approved agreement digest mismatch: {digest}")
    content = content_bytes.decode("utf-8")
    async with AsyncSessionFactory() as session, session.begin():
        existing = await session.scalar(
            select(AccessAgreementDocument).where(
                AccessAgreementDocument.code == SALES_DEMO_AGREEMENT_CODE,
                AccessAgreementDocument.version == AGREEMENT_VERSION,
            )
        )
        if existing is not None:
            if (
                existing.content_sha256 != digest
                or existing.content.encode("utf-8") != content_bytes
            ):
                raise RuntimeError("existing agreement content is not immutable")
            return {"status": existing.status, "action": "already_present"}
        document = AccessAgreementDocument(
            id=uuid4(),
            code=SALES_DEMO_AGREEMENT_CODE,
            title=AGREEMENT_TITLE,
            version=AGREEMENT_VERSION,
            effective_at=datetime.now(UTC),
            content=content,
            content_sha256=digest,
            status="published",
            mandatory=True,
            created_by_user_id=created_by_user_id,
        )
        session.add(document)
        await session.flush()
        return {"status": document.status, "action": "published"}


async def execute() -> dict[str, object]:
    if os.getenv("ENVIRONMENT") != "preview":
        raise RuntimeError("synthetic Demo acceptance requires the preview runtime")
    if not settings.sales_demo_enabled:
        raise RuntimeError("Sales Demo is not enabled for this disposable runtime")
    if (
        settings.qbo_production_enabled
        or settings.communications_delivery_enabled
        or settings.google_ads_live_access_enabled
        or settings.identity_outbox_worker_enabled
    ):
        raise RuntimeError("external delivery or production integration is enabled")
    bootstrap_email = os.environ.get("ACCEPTANCE_OWNER_EMAIL", "").strip().lower()
    demo_email = os.environ.get("SYNTHETIC_DEMO_OWNER_EMAIL", "").strip().lower()
    demo_password = os.environ.get("SYNTHETIC_DEMO_OWNER_PASSWORD", "")
    if not bootstrap_email or not demo_email or not demo_password:
        raise RuntimeError(
            "ACCEPTANCE_OWNER_EMAIL, SYNTHETIC_DEMO_OWNER_EMAIL, and "
            "SYNTHETIC_DEMO_OWNER_PASSWORD are required"
        )

    async with AsyncSessionFactory() as session:
        bootstrap_user = await session.scalar(
            select(User).where(
                User.normalized_email == bootstrap_email,
                User.status == "active",
                User.archived_at.is_(None),
            )
        )
        if bootstrap_user is None:
            raise RuntimeError("the disposable bootstrap identity was not found")
        foreign_company = await session.scalar(
            select(Company).where(
                Company.code
                == os.environ.get("ACCEPTANCE_COMPANY_CODE", "ACCEPTANCE").upper()
            )
        )
        if foreign_company is None:
            raise RuntimeError("the disposable bootstrap company was not found")
        set_database_tenant_context(foreign_company.id)
        await apply_database_tenant_context(session)
        foreign_membership = await session.scalar(
            select(Membership).where(
                Membership.user_id == bootstrap_user.id,
                Membership.status == "active",
            )
        )
        if foreign_membership is None:
            raise RuntimeError("the disposable bootstrap tenant membership was not found")
        bootstrap_credential = await session.scalar(
            select(UserCredential).where(UserCredential.user_id == bootstrap_user.id)
        )
        if bootstrap_credential is None:
            raise RuntimeError("the disposable bootstrap credential was not found")
        foreign_company_id = foreign_membership.company_id

    agreement = await publish_agreement(created_by_user_id=bootstrap_user.id)
    if agreement.get("status") != "published":
        raise RuntimeError("the mandatory Sales Demo agreement was not published")

    clear_database_tenant_context()
    set_database_tenant_context(PRESERVED_DEMO_COMPANY_ID)
    async with AsyncSessionFactory() as session:
        existing_demo = await session.scalar(
            select(User).where(User.normalized_email == demo_email)
        )
        if existing_demo is not None:
            raise RuntimeError("the synthetic Demo identity already exists")
        now = datetime.now(UTC)
        demo_user = User(
            normalized_email=demo_email,
            first_name="Synthetic",
            last_name="Demo Reviewer",
            display_name="Synthetic Demo Reviewer",
            status="active",
            authorization_version=1,
            email_verified_at=now,
        )
        session.add(demo_user)
        await session.flush()
        demo_credential_hash = PasswordService(settings).hash_password(demo_password)
        session.add(
            UserCredential(
                user_id=demo_user.id,
                password_hash=demo_credential_hash,
                password_changed_at=now,
                failed_login_count=0,
                credential_version=1,
            )
        )
        identity_id = demo_user.id
        demo_credential_version = 1
        await session.flush()
        memberships = (
            await session.scalars(
                select(Membership).where(Membership.user_id == identity_id)
            )
        ).all()
        if memberships:
            raise RuntimeError("the synthetic Demo identity already has membership")
        context = cast(
            AuthorizationContext,
            SimpleNamespace(user=SimpleNamespace(id=identity_id)),
        )
        result = await sales_demo_service.restore_preserved_company(
            session, context=context
        )
        enrichment = await demo_enrichment_service.enrich(
            session, company_id=result.company_id, actor_id=identity_id
        )
        refreshed = await session.scalar(
            select(UserCredential).where(UserCredential.user_id == identity_id)
        )
        if (
            refreshed is None
            or refreshed.password_hash != demo_credential_hash
            or refreshed.credential_version != demo_credential_version
        ):
            raise RuntimeError("Sales Demo restoration changed the credential")
        demo_agreement = await session.scalar(
            select(AccessAgreementDocument).where(
                AccessAgreementDocument.code == SALES_DEMO_AGREEMENT_CODE,
                AccessAgreementDocument.status == "published",
                AccessAgreementDocument.mandatory.is_(True),
            )
        )
        if demo_agreement is None:
            raise RuntimeError("the mandatory Sales Demo agreement is unavailable")
        await session.commit()
        return {
            "status": "PASS",
            "synthetic_only": True,
            "demo_company_id": str(result.company_id),
            "foreign_company_id": str(
                foreign_company_id
            ),
            "branch_id": str(result.branch_id),
            "action": result.action,
            "enrichment_version": enrichment.version,
            "agreement_status": demo_agreement.status,
            "credential_preserved": True,
        }


async def main() -> None:
    try:
        print(json.dumps(await execute(), sort_keys=True))
    finally:
        clear_database_tenant_context()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
