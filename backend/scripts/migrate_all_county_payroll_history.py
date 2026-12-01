"""Admit sealed All County workforce and Payroll history to an isolated copy."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID

from sqlalchemy import func, select, text

SOURCE_SCHEMA = "d9f5h7j1l3n5"
ADMISSION_SCHEMA = "e1g3i5k7m9o1"
MIGRATION_SCHEMA = "f2h4j6l8n0p2"
EXPECTED_LIANNE_EMAIL = "hrlianne22@yahoo.com"


def _is_synthetic_employee(employee: object) -> bool:
    employee_number = str(getattr(employee, "employee_number", "") or "")
    display_name = str(getattr(employee, "display_name", "") or "")
    return employee_number.startswith("DEMO-") or employee_number == "DEMO0001" or (
        employee_number == "EMP-0005" and display_name.startswith("Disposable Beta")
    )


def _guard(database_url: str, *, apply: bool) -> None:
    parsed = urlparse(database_url.replace("postgresql+asyncpg", "postgresql", 1))
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("recovery database must be loopback-only")
    if os.environ.get("PRODUCTION_ACCESS_ENABLED", "").casefold() != "false":
        raise RuntimeError("PRODUCTION_ACCESS_ENABLED=false is required")
    if os.environ.get("TARGET_ENVIRONMENT") != "payroll_recovery":
        raise RuntimeError("TARGET_ENVIRONMENT=payroll_recovery is required")
    if apply and os.environ.get("PAYROLL_HISTORY_APPLY") != "AUTHORIZED_ISOLATED_COPY":
        raise RuntimeError("PAYROLL_HISTORY_APPLY=AUTHORIZED_ISOLATED_COPY is required")


async def _execute(args: argparse.Namespace) -> dict[str, object]:
    from app.database.session import AsyncSessionFactory
    from app.payroll.historical_migration import apply_plan, build_plan
    from app.platform.company.membership_models import Membership
    from app.platform.employees.models import Employee
    from app.platform.permissions.models import MembershipRole, Role
    from app.platform.users.models import User

    company_id = UUID(args.company_id)
    async with AsyncSessionFactory() as session, session.begin():
        await session.execute(
            select(func.set_config("app.company_id", str(company_id), True))
        )
        schema = await session.scalar(text("SELECT version_num FROM alembic_version"))
        allowed_schemas = (
            {MIGRATION_SCHEMA}
            if args.apply
            else {SOURCE_SCHEMA, ADMISSION_SCHEMA, MIGRATION_SCHEMA}
        )
        if schema not in allowed_schemas:
            raise RuntimeError(
                "recovery schema does not match the authorized migration lineage"
            )
        employees = list(
            (
                await session.scalars(
                    select(Employee)
                    .where(Employee.company_id == company_id)
                    .order_by(Employee.employee_number)
                )
            ).all()
        )
        legitimate = [
            item
            for item in employees
            if not _is_synthetic_employee(item)
        ]
        if len(legitimate) != 8:
            raise RuntimeError(
                "expected exactly eight legitimate recovered Employee rows"
            )
        lianne = [
            item
            for item in legitimate
            if item.employee_number == "EMP-0006"
            and item.display_name == "Lianne Hernandez"
            and item.job_title == "Office Manager"
        ]
        if len(lianne) != 1 or lianne[0].membership_id is None:
            raise RuntimeError("Lianne Employee identity is not reconciled")
        membership = await session.scalar(
            select(Membership).where(
                Membership.company_id == company_id,
                Membership.id == lianne[0].membership_id,
            )
        )
        if membership is None or membership.status != "active":
            raise RuntimeError("Lianne active Membership is missing")
        user = await session.scalar(select(User).where(User.id == membership.user_id))
        if user is None or user.normalized_email != EXPECTED_LIANNE_EMAIL:
            raise RuntimeError("Lianne authorized User identity does not match custody")
        administrator = await session.scalar(
            select(MembershipRole.id)
            .join(Role, Role.id == MembershipRole.role_id)
            .where(
                MembershipRole.company_id == company_id,
                MembershipRole.membership_id == membership.id,
                MembershipRole.revoked_at.is_(None),
                Role.code == "COMPANY_ADMINISTRATOR",
                Role.status == "active",
            )
        )
        if administrator is None:
            raise RuntimeError("Lianne COMPANY_ADMINISTRATOR membership is missing")

        native_identifiers: dict[UUID, list[str]] = {}
        for employee in legitimate:
            if employee.membership_id is None:
                continue
            employee_membership = await session.scalar(
                select(Membership).where(
                    Membership.company_id == company_id,
                    Membership.id == employee.membership_id,
                )
            )
            if employee_membership is None:
                continue
            employee_user = await session.scalar(
                select(User).where(User.id == employee_membership.user_id)
            )
            if employee_user is not None and employee_user.normalized_email:
                native_identifiers[employee.id] = [
                    f"email:{employee_user.normalized_email.casefold()}"
                ]

        plan = build_plan(
            archive_root=Path(args.archive_root),
            employees=employees,
            native_identifiers=native_identifiers,
        )
        result: dict[str, object] = {
            "mode": "apply" if args.apply else "dry_run",
            "company_id": str(company_id),
            "employee_rows": len(legitimate),
            "lianne_identity": "preserved",
            "lianne_employee_id": str(lianne[0].id),
            "lianne_membership_id": str(membership.id),
            "lianne_administrator_role": "preserved",
            "identities": len(plan.identities),
            "paychecks": len(plan.paychecks),
            "aggregate_gross": str(plan.aggregate_gross),
            "aggregate_net": str(plan.aggregate_net),
            "gross_2026": str(plan.gross_2026),
            "net_2026": str(plan.net_2026),
            "wage_control_2026": dict(plan.wage_control_2026),
            "detail_control_totals": dict(plan.detail_control_totals),
            "paycheck_gross_matches_2026_wage_control": (
                str(plan.gross_2026) == "302958.77"
                and bool(plan.wage_control_2026.get("verified_unique"))
            ),
            "source_manifest_sha256": plan.source_manifest_sha256,
            "unsupported_inputs": [
                "employee_and_employer_tax_detail_when_absent_from_labeled_source",
                "deduction_detail_when_absent_from_labeled_source",
                "compensation_basis_and_rate_history",
                "commission_detail",
                "timecard_detail",
                "authoritative_ytd_detail",
            ],
            "identities_with_employee_tax_evidence": sum(
                item.employee_taxes is not None for item in plan.identities
            ),
            "identities_with_employer_tax_evidence": sum(
                item.employer_taxes is not None for item in plan.identities
            ),
            "identities_with_deduction_evidence": sum(
                item.deductions is not None for item in plan.identities
            ),
            "identities_with_ytd_evidence": sum(
                item.ytd_totals is not None for item in plan.identities
            ),
            "external_mutation": False,
        }
        if args.apply:
            result.update(
                await apply_plan(session=session, company_id=company_id, plan=plan)
            )
        return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--company-id", required=True)
    parser.add_argument(
        "--archive-root", default=os.environ.get("QBO_MANUAL_ARCHIVE_ROOT")
    )
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not args.archive_root:
        raise SystemExit("QBO_MANUAL_ARCHIVE_ROOT or --archive-root is required")
    database_url = os.environ.get("DATABASE_URL", "")
    if not database_url:
        raise SystemExit("DATABASE_URL is required")
    _guard(database_url, apply=args.apply)
    result = asyncio.run(_execute(args))
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
