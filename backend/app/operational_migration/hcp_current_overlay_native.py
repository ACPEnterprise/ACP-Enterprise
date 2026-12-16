"""Native domain-service implementation for safe HCP current overlays."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4, uuid5

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.customer_migration.models import (
    CustomerSourceIdentity,
    ServiceLocationSourceIdentity,
)
from app.customers.models import Customer, ServiceLocation
from app.customers.schemas import (
    ContactCreate,
    CustomerCreate,
    CustomerStatus,
    CustomerUpdateRequest,
    ServiceLocationCreate,
)
from app.customers.service import CustomerService
from app.customers.update import CustomerUpdateService, customer_update_service
from app.financials.models import Estimate, Invoice
from app.financials.service import (
    FinancialService,
    FinancialValidationError,
    MigratedLineItem,
    MigrateEstimate,
    MigrateInvoice,
)
from app.jobs.commands import MigrateJob, UpdateJob
from app.jobs.errors import JobValidationError
from app.jobs.models import Job, JobAppointmentLink
from app.jobs.service import JobService
from app.jobs.types import JobPriority
from app.operational_migration.hcp_current_overlay import (
    OverlayDomainHold,
    OverlayKey,
    OverlayRecord,
    OverlaySourceState,
)
from app.operational_migration.hcp_current_overlay_adapter import (
    CurrentOverlayDomainServices,
)
from app.operational_migration.hcp_hybrid_customer import hcp_customer_name
from app.operational_migration.hcp_migration2b import (
    EmployeeCrosswalkCommand,
    persist_employee_crosswalk,
)
from app.operational_migration.hcp_source4_contracts import (
    JOB_STATUS,
    build_estimate,
    build_invoice,
)
from app.operational_migration.hcp_source4_native_binding import (
    HcpSource4NativeBindingBootstrap,
)
from app.operational_migration.models import (
    AppointmentSourceIdentity,
    EstimateLineItemSourceIdentity,
    EstimateSourceIdentity,
    HcpEmployeeSourceCrosswalk,
    HcpMigrationHold,
    InvoiceLineItemSourceIdentity,
    InvoiceSourceIdentity,
    JobSourceIdentity,
)
from app.operational_migration.repository import OperationalMigrationRepository
from app.platform.employees.models import Employee
from app.platform.permissions.authorization import AuthorizationContext
from app.scheduling.errors import SchedulingValidationError
from app.scheduling.models import Appointment
from app.scheduling.service import (
    MigrateAppointmentCommand,
    RescheduleAppointmentCommand,
    SchedulingService,
)
from app.scheduling.types import (
    AppointmentReference,
    AppointmentRescheduleReason,
    AppointmentStatus,
)


def _bounded_hold_code(reason: str) -> str:
    """Fit a hold reason into the persisted 100-character display code."""
    if len(reason) <= 100:
        return reason
    suffix = hashlib.sha256(reason.encode("utf-8")).hexdigest()[:12]
    return f"{reason[:87]}~{suffix}"


SOURCE_SYSTEM = "housecall_pro_source4"
TRANSFORMATION_VERSION = "hcp-current-native-overlay/v1"
EMPLOYEE_NAMESPACE = UUID("82f43837-ceec-5d02-bb92-cf65b9ac6af8")


class HcpCurrentOverlayNativeServices(CurrentOverlayDomainServices):
    """Apply validated operational assertions through existing domain services."""

    def __init__(
        self,
        *,
        context: AuthorizationContext,
        master_run_id: UUID,
        customer_run_id: UUID,
        operational_run_id: UUID,
        package_digest: str,
        base_source_digests: Mapping[OverlayKey, str],
        customers: CustomerService | None = None,
        customer_updates: CustomerUpdateService = customer_update_service,
        jobs: JobService | None = None,
        scheduling: SchedulingService | None = None,
        financials: FinancialService | None = None,
        repository: OperationalMigrationRepository | None = None,
        qualified_targets: Mapping[OverlayKey, UUID] | None = None,
        allow_clean_baseline_bootstrap: bool = False,
    ) -> None:
        if context.active_branch is None:
            raise ValueError("overlay requires active Branch scope")
        self.context = context
        self.branch = context.active_branch
        self.master_run_id = master_run_id
        self.customer_run_id = customer_run_id
        self.operational_run_id = operational_run_id
        self.package_digest = package_digest
        self.base_source_digests = dict(base_source_digests)
        self.customers = customers or CustomerService()
        self.customer_updates = customer_updates
        self.jobs = jobs or JobService()
        self.scheduling = scheduling or SchedulingService()
        self.financials = financials or FinancialService()
        self.repository = repository or OperationalMigrationRepository()
        self._binding_bootstrap: HcpSource4NativeBindingBootstrap | None = None
        self._update_records: dict[OverlayKey, OverlayRecord] = {}
        self._records: dict[OverlayKey, OverlayRecord] = {}
        self._qualified_targets = dict(qualified_targets or {})
        self._allow_clean_baseline_bootstrap = allow_clean_baseline_bootstrap

    def bind_lineage(
        self, *, master_run_id: UUID, customer_run_id: UUID, operational_run_id: UUID
    ) -> None:
        """Bind database-created children before any native mutation occurs."""
        if master_run_id != self.master_run_id:
            raise ValueError("overlay native master lineage conflict")
        self.customer_run_id = customer_run_id
        self.operational_run_id = operational_run_id
        self._binding_bootstrap = HcpSource4NativeBindingBootstrap(
            company_id=self.context.company.id,
            branch_id=self.branch.id,
            master_run_id=master_run_id,
            customer_run_id=customer_run_id,
            operational_run_id=operational_run_id,
            package_digest=self.package_digest,
        )

    async def prepare_update_bindings(
        self, session: AsyncSession, records: tuple[OverlayRecord, ...]
    ) -> dict[str, dict[str, int]]:
        if self._binding_bootstrap is None:
            raise ValueError("overlay native lineage is not bound")
        self._records = {record.key: record for record in records}
        self._update_records = {
            record.key: record
            for record in records
            if record.assertion.value == "update"
            and record.key not in self._qualified_targets
        }
        if self._allow_clean_baseline_bootstrap:
            # An empty Preview baseline has no legacy native successor to bind.
            # The executor will apply the explicit authority-bound bootstrap
            # action through the normal native CREATE path.
            return {"clean_baseline_bootstrap": {"UPDATE": len(self._update_records)}}
        remaining = tuple(
            record for record in records if record.key not in self._qualified_targets
        )
        return await self._binding_bootstrap.inventory(session, remaining)

    async def source_state(
        self, session: AsyncSession, key: OverlayKey
    ) -> OverlaySourceState | None:
        target = await self._target(session, key)
        if target is None and key in self._qualified_targets:
            await self._bind_qualified_target(session, key)
            target = await self._target(session, key)
        update = self._update_records.get(key)
        if target is None and update is not None:
            if self._allow_clean_baseline_bootstrap:
                return None
            if self._binding_bootstrap is None:
                raise ValueError("overlay UPDATE binding bootstrap is unavailable")
            await self._binding_bootstrap.bind_for_update(session, update)
            target = await self._target(session, key)
        if target is None:
            return None
        digest = self.base_source_digests.get(key)
        metadata = getattr(target[0], "external_metadata", None)
        if isinstance(metadata, dict):
            digest = str(metadata.get("current_overlay_source_digest") or digest or "")
        if not digest:
            raise ValueError("bound source identity lacks base digest authority")
        return OverlaySourceState(digest, str(target[1].id), {})

    async def persisted_source_state(
        self, session: AsyncSession, key: OverlayKey
    ) -> OverlaySourceState | None:
        """Read an existing binding without invoking any bootstrap behavior."""
        target = await self._target(session, key)
        if target is None:
            return None
        digest = self.base_source_digests.get(key)
        metadata = getattr(target[0], "external_metadata", None)
        if isinstance(metadata, dict):
            digest = str(metadata.get("current_overlay_source_digest") or digest or "")
        if not digest:
            raise ValueError("bound source identity lacks base digest authority")
        return OverlaySourceState(digest, str(target[1].id), {})

    async def _bind_qualified_target(
        self, session: AsyncSession, key: OverlayKey
    ) -> None:
        native_id = self._qualified_targets[key]
        if key.domain == "customer":
            native: Any = await session.get(Customer, native_id)
            if native is None or native.company_id != self.context.company.id:
                raise ValueError("qualified v4 Customer target drifted")
            session.add(
                CustomerSourceIdentity(
                    company_id=self.context.company.id,
                    branch_id=self.branch.id,
                    customer_id=native.id,
                    source_system=SOURCE_SYSTEM,
                    source_customer_id=key.source_id,
                    first_run_id=self.customer_run_id,
                )
            )
        elif key.domain == "service_location":
            native = await session.get(ServiceLocation, native_id)
            record = self._records.get(key)
            if native is None or record is None:
                raise ValueError("qualified v4 Location target drifted")
            customer = await self._customer_identity(session, record.parent_keys)
            if native.customer_id != customer.customer_id:
                raise ValueError("qualified v4 Location parent drifted")
            session.add(
                ServiceLocationSourceIdentity(
                    company_id=self.context.company.id,
                    branch_id=self.branch.id,
                    master_run_id=self.master_run_id,
                    customer_source_identity_id=customer.id,
                    service_location_id=native.id,
                    customer_id=native.customer_id,
                    source_system=SOURCE_SYSTEM,
                    source_location_id=key.source_id,
                    source_digest=self.base_source_digests[key],
                    package_digest=self.package_digest,
                    transformation_version=TRANSFORMATION_VERSION,
                    transformation_digest=_digest({"qualified_reuse": str(native_id)}),
                    source_context={"authority": "hcp-current-overlay-merge-packet/v4"},
                    first_run_id=self.customer_run_id,
                )
            )
        else:
            raise ValueError("v4 qualified target domain is unsupported")
        await session.flush()

    async def source_exists(self, session: AsyncSession, key: OverlayKey) -> bool:
        return await self._target(session, key) is not None

    async def source_native_id(
        self, session: AsyncSession, key: OverlayKey
    ) -> UUID | None:
        target = await self._target(session, key)
        return target[1].id if target is not None else None

    async def qualified_native(
        self, session: AsyncSession, domain: str, native_id: UUID
    ) -> Customer | ServiceLocation | Job | Appointment | None:
        model = {
            "customer": Customer,
            "service_location": ServiceLocation,
            "job": Job,
            "appointment": Appointment,
            "employee": Employee,
            "estimate": Estimate,
            "invoice": Invoice,
        }.get(domain)
        if model is None:
            return None
        native: Any = await session.get(model, native_id)
        if native is None:
            return None
        if domain == "service_location":
            customer = await session.get(Customer, native.customer_id)
            if customer is None or customer.company_id != self.context.company.id:
                return None
        elif domain in {"estimate", "invoice"}:
            if (
                native.company_id != self.context.company.id
                or native.branch_id != self.branch.id
            ):
                return None
        elif native.company_id != self.context.company.id:
            return None
        if hasattr(native, "branch_id") and native.branch_id != self.branch.id:
            return None
        return native

    async def fingerprint_owners(
        self, session: AsyncSession, domain: str, fingerprint: str
    ) -> tuple[str, ...]:
        if domain == "service_location":
            values = await session.scalars(
                select(ServiceLocationSourceIdentity.service_location_id).where(
                    ServiceLocationSourceIdentity.company_id == self.context.company.id,
                    ServiceLocationSourceIdentity.source_digest == fingerprint,
                )
            )
        elif domain == "job":
            values = await session.scalars(
                select(JobSourceIdentity.job_id).where(
                    JobSourceIdentity.company_id == self.context.company.id,
                    JobSourceIdentity.external_metadata[
                        "current_overlay_source_digest"
                    ].astext
                    == fingerprint,
                )
            )
        elif domain == "appointment":
            values = await session.scalars(
                select(AppointmentSourceIdentity.appointment_id).where(
                    AppointmentSourceIdentity.company_id == self.context.company.id,
                    AppointmentSourceIdentity.external_metadata[
                        "current_overlay_source_digest"
                    ].astext
                    == fingerprint,
                )
            )
        else:
            # Customer source uniqueness and the qualified canonical classifier are
            # the durable duplicate boundary; Customer identities carry no digest.
            return ()
        return tuple(sorted(str(value) for value in values.all()))

    async def create(
        self, session: AsyncSession, record: OverlayRecord
    ) -> OverlaySourceState:
        try:
            if record.domain == "customer":
                native: Any = await self._create_customer(session, record)
            elif record.domain == "service_location":
                native = await self._create_location(session, record)
            elif record.domain == "job":
                native = await self._create_job(session, record)
            elif record.domain == "appointment":
                native = await self._create_appointment(session, record)
            elif record.domain == "employee":
                native = await self._create_employee(session, record)
            elif record.domain == "estimate":
                native = await self._create_estimate(session, record)
            elif record.domain == "invoice":
                native = await self._create_invoice(session, record)
            else:
                raise ValueError("financial overlay mutation is prohibited")
        except (
            JobValidationError,
            FinancialValidationError,
            SchedulingValidationError,
            KeyError,
            ValueError,
        ) as error:
            raise OverlayDomainHold(
                f"source record validation failed: {error}"
            ) from error
        return OverlaySourceState(record.source_digest, str(native.id), record.payload)

    async def update(
        self,
        session: AsyncSession,
        state: OverlaySourceState,
        record: OverlayRecord,
    ) -> OverlaySourceState:
        if record.domain == "customer":
            native = await self._update_customer(session, state, record)
        elif record.domain == "job":
            native = await self._update_job(session, state, record)
        elif record.domain == "appointment":
            native = await self._update_appointment(session, state, record)
        else:
            raise ValueError("this overlay domain does not permit updates")
        await self._stamp_identity(session, record)
        return OverlaySourceState(record.source_digest, str(native.id), record.payload)

    async def record_non_mutating_assertion(
        self, session: AsyncSession, record: OverlayRecord
    ) -> None:
        digest = _digest(
            {
                "master_run_id": str(self.master_run_id),
                "domain": record.domain,
                "source_id": record.source_id,
                "assertion": record.assertion.value,
                "source_digest": record.source_digest,
                "reason": record.reason,
            }
        )
        existing = await session.scalar(
            select(HcpMigrationHold).where(
                HcpMigrationHold.company_id == self.context.company.id,
                HcpMigrationHold.hold_digest == digest,
            )
        )
        if existing is not None:
            return
        session.add(
            HcpMigrationHold(
                company_id=self.context.company.id,
                branch_id=self.branch.id,
                master_run_id=self.master_run_id,
                entity_kind=record.domain,
                native_id=record.source_id,
                hold_code=_bounded_hold_code(
                    record.reason or f"overlay_{record.assertion.value}"
                ),
                package_digest=self.package_digest,
                evidence_digest=record.source_digest,
                reconciliation_key=f"{record.domain}:{record.source_id}"[:191],
                state="HELD",
                hold_digest=digest,
                evidence_version=1,
                operational_effects_enabled=False,
                financial_truth_accepted=False,
            )
        )

    async def _create_customer(
        self, session: AsyncSession, record: OverlayRecord
    ) -> Customer:
        payload = record.payload
        first = _text(payload.get("first_name"))
        last = _text(payload.get("last_name"))
        name = hcp_customer_name(payload)
        if name is None:
            raise ValueError("source Customer has no authoritative display name")
        customer = await self.customers.stage_migrated_customer(
            session,
            context=self.context,
            customer_data=CustomerCreate(
                customer_type=name.customer_type,
                display_name=name.display_name,
                legal_name=name.legal_name,
                marketing_source=_text(payload.get("lead_source")),
                notes=_text(payload.get("notes")),
                status=CustomerStatus.ACTIVE,
            ),
            contact_data=ContactCreate(
                first_name=first,
                last_name=last,
                email=_text(payload.get("email")),
                mobile_phone=_text(payload.get("mobile_number")),
                office_phone=_text(payload.get("work_number")),
                is_preferred=True,
                active=True,
            )
            if first and last
            else None,
            service_location_data=None,
            billing_address_data=None,
        )
        session.add(
            CustomerSourceIdentity(
                company_id=self.context.company.id,
                branch_id=self.branch.id,
                customer_id=customer.id,
                source_system=SOURCE_SYSTEM,
                source_customer_id=record.source_id,
                first_run_id=self.customer_run_id,
            )
        )
        await session.flush()
        return customer

    async def _create_location(self, session: AsyncSession, record: OverlayRecord):
        customer_identity = await self._customer_identity(session, record.parent_keys)
        data = _location(record.payload)
        location = await self.customers.stage_migrated_service_location(
            session,
            context=self.context,
            customer_id=customer_identity.customer_id,
            data=data,
        )
        session.add(
            ServiceLocationSourceIdentity(
                company_id=self.context.company.id,
                branch_id=self.branch.id,
                master_run_id=self.master_run_id,
                customer_source_identity_id=customer_identity.id,
                service_location_id=location.id,
                customer_id=customer_identity.customer_id,
                source_system=SOURCE_SYSTEM,
                source_location_id=record.source_id,
                source_digest=record.source_digest,
                package_digest=self.package_digest,
                transformation_version=TRANSFORMATION_VERSION,
                transformation_digest=_digest(record.payload),
                source_context={"acquired_at": record.acquired_at},
                first_run_id=self.customer_run_id,
            )
        )
        await session.flush()
        return location

    async def _create_job(self, session: AsyncSession, record: OverlayRecord) -> Job:
        customer, location = await self._job_parents(session, record.parent_keys)
        payload = record.payload
        status = _job_status(payload)
        if status == "cancelled":
            raise OverlayDomainHold(
                "cancelled Job requires unsupported lifecycle detail and remains held"
            )
        timestamps = _mapping(payload.get("work_timestamps"))
        created = _datetime(payload.get("created_at"))
        started = _datetime(timestamps.get("started_at"))
        completed = _datetime(timestamps.get("completed_at"))
        job = await self.jobs.stage_migrated_job(
            session,
            context=self.context,
            command=MigrateJob(
                branch_id=self.branch.id,
                customer_id=customer.customer_id,
                service_location_id=location.service_location_id,
                status=status,
                priority=JobPriority.NORMAL,
                customer_reported_problem=_text(payload.get("description")),
                internal_description=None,
                activated_at=created if status != "draft" else None,
                started_at=started if status in {"in_progress", "completed"} else None,
                completed_at=completed if status == "completed" else None,
            ),
        )
        identity = JobSourceIdentity(
            company_id=self.context.company.id,
            branch_id=self.branch.id,
            job_id=job.id,
            customer_id=job.customer_id,
            service_location_id=job.service_location_id,
            customer_source_identity_id=customer.id,
            service_location_source_identity_id=location.id,
            source_system=SOURCE_SYSTEM,
            source_job_id=record.source_id,
            source_job_number=_text(payload.get("invoice_number")),
            source_status=str(payload.get("work_status") or ""),
            assigned_technician_source_ids=_technicians(payload),
            external_metadata=_metadata(record),
            first_run_id=self.operational_run_id,
        )
        session.add(identity)
        await session.flush()
        return job

    async def _create_appointment(
        self, session: AsyncSession, record: OverlayRecord
    ) -> Appointment:
        job_identity, job = await self._appointment_parent(session, record.parent_keys)
        start = _datetime(record.payload.get("start_time"))
        end = _datetime(record.payload.get("end_time"))
        if job.status == "cancelled":
            raise OverlayDomainHold(
                "cancelled Appointment requires unsupported lifecycle detail"
            )
        status = (
            AppointmentStatus.COMPLETED
            if job.status == "completed"
            else AppointmentStatus.SCHEDULED
            if start and end
            else AppointmentStatus.DRAFT
        )
        appointment = await self.scheduling.stage_migrated_appointment(
            session,
            context=self.context,
            command=MigrateAppointmentCommand(
                branch_id=self.branch.id,
                customer_id=job.customer_id,
                service_location_id=job.service_location_id,
                status=status,
                arrival_window_start_at=start,
                arrival_window_end_at=end,
                expected_duration_minutes=(
                    int((end - start).total_seconds() // 60) if start and end else None
                ),
            ),
        )
        visit_sequence = 1 + int(
            await session.scalar(
                select(
                    func.coalesce(func.max(JobAppointmentLink.visit_sequence), 0)
                ).where(JobAppointmentLink.job_id == job.id)
            )
            or 0
        )
        await self.jobs.stage_migrated_appointment_link(
            session,
            context=self.context,
            job=job,
            appointment=AppointmentReference(
                id=appointment.id,
                company_id=appointment.company_id,
                branch_id=appointment.branch_id,
                customer_id=appointment.customer_id,
                service_location_id=appointment.service_location_id,
                status=status,
            ),
            visit_sequence=visit_sequence,
        )
        session.add(
            AppointmentSourceIdentity(
                company_id=self.context.company.id,
                branch_id=self.branch.id,
                appointment_id=appointment.id,
                job_source_identity_id=job_identity.id,
                job_id=job.id,
                customer_id=job.customer_id,
                service_location_id=job.service_location_id,
                source_system=SOURCE_SYSTEM,
                source_appointment_id=record.source_id,
                source_status=status.value,
                assigned_technician_source_ids=_string_list(
                    record.payload.get("dispatched_employees_ids")
                ),
                external_metadata=_metadata(record),
                first_run_id=self.operational_run_id,
            )
        )
        await session.flush()
        return appointment

    async def _create_employee(
        self, session: AsyncSession, record: OverlayRecord
    ) -> Employee:
        payload = record.payload
        first = _text(payload.get("first_name"))
        last = _text(payload.get("last_name"))
        if not first or not last:
            raise ValueError("source Employee has no authoritative name")
        employee_id = uuid5(
            EMPLOYEE_NAMESPACE, f"{self.context.company.id}:{record.source_id}"
        )
        if await session.get(Employee, employee_id) is not None:
            raise ValueError("deterministic Employee exists without source crosswalk")
        employee = Employee(
            id=employee_id,
            company_id=self.context.company.id,
            home_branch_id=self.branch.id,
            employee_number=record.source_id,
            first_name=first,
            last_name=last,
            display_name=_text(payload.get("display_name")) or f"{first} {last}",
            phone=_text(payload.get("mobile_number")),
            job_title=_text(payload.get("role")),
            employee_type="employee",
            status="active",
        )
        session.add(employee)
        command = EmployeeCrosswalkCommand(
            native_employee_id=record.source_id,
            disposition="CREATE_ENTERPRISE_EMPLOYEE_CANDIDATE",
            source_digest=record.source_digest,
            owner_receipt_digest=record.source_digest,
            employee_id=employee_id,
        )
        await persist_employee_crosswalk(
            session,
            context=self.context,
            master_run_id=self.master_run_id,
            command=command,
        )
        await session.flush()
        return employee

    async def _job_identity(
        self, session: AsyncSession, parents: tuple[OverlayKey, ...]
    ):
        key = next((item for item in parents if item.domain == "job"), None)
        if key is None:
            raise ValueError("financial record Job parent is missing")
        identity = await self.repository.get_job_identity(
            session,
            company_id=self.context.company.id,
            source_system=SOURCE_SYSTEM,
            source_job_id=key.source_id,
        )
        if identity is None:
            raise ValueError("financial record Job parent identity is missing")
        return identity

    async def _create_estimate(
        self, session: AsyncSession, record: OverlayRecord
    ) -> Estimate:
        parent = await self._job_identity(session, record.parent_keys)
        payload = dict(record.payload)
        payload.setdefault("_source_digest", record.source_digest)
        payload.setdefault("_owner_disposition", record.source_disposition or "CREATE")
        payload.setdefault(
            "_source_job_id",
            next(key.source_id for key in record.parent_keys if key.domain == "job"),
        )
        source = build_estimate(payload)
        estimate, items = await self.financials.stage_migrated_estimate(
            session,
            context=self.context,
            command=MigrateEstimate(
                branch_id=self.branch.id,
                job_id=parent.job_id,
                status=source.status,
                currency=source.currency,
                subtotal_amount=source.subtotal_amount,
                tax_amount=source.tax_amount,
                total_amount=source.total_amount,
                line_items=tuple(
                    MigratedLineItem(**vars(item)) for item in source.line_items
                ),
                presented_at=source.presented_at,
                expires_on=source.expires_on,
            ),
        )
        identity = EstimateSourceIdentity(
            id=uuid4(),
            company_id=self.context.company.id,
            branch_id=self.branch.id,
            estimate_id=estimate.id,
            job_source_identity_id=parent.id,
            job_id=parent.job_id,
            customer_id=estimate.customer_id,
            service_location_id=estimate.service_location_id,
            source_system=SOURCE_SYSTEM,
            source_estimate_id=record.source_id,
            source_status=source.status,
            external_metadata={
                **dict(source.external_metadata or {}),
                **_metadata(record),
            },
            first_run_id=self.operational_run_id,
        )
        session.add(identity)
        # The line-item identity has a composite FK to this parent.  Flush the
        # parent explicitly because these legacy lineage models do not expose
        # an ORM relationship for dependency ordering.
        await session.flush()
        session.add_all(
            EstimateLineItemSourceIdentity(
                company_id=self.context.company.id,
                estimate_source_identity_id=identity.id,
                estimate_id=estimate.id,
                estimate_line_item_id=item.id,
                source_system=SOURCE_SYSTEM,
                source_line_item_id=source_item.source_id,
                first_run_id=self.operational_run_id,
            )
            for source_item, item in zip(source.line_items, items, strict=True)
        )
        await session.flush()
        return estimate

    async def _create_invoice(
        self, session: AsyncSession, record: OverlayRecord
    ) -> Invoice:
        payload = dict(record.payload)
        payload.setdefault("_source_digest", record.source_digest)
        payload.setdefault("_owner_disposition", record.source_disposition or "CREATE")
        source = build_invoice(payload)
        parent = await self._job_identity(session, record.parent_keys)
        invoice, items = await self.financials.stage_migrated_invoice(
            session,
            context=self.context,
            command=MigrateInvoice(
                branch_id=self.branch.id,
                job_id=parent.job_id,
                status=source.status,
                currency=source.currency,
                subtotal_amount=source.subtotal_amount,
                tax_amount=source.tax_amount,
                total_amount=source.total_amount,
                line_items=tuple(
                    MigratedLineItem(**vars(item)) for item in source.line_items
                ),
                issued_at=source.issued_at,
                due_on=source.due_on,
            ),
        )
        identity = InvoiceSourceIdentity(
            id=uuid4(),
            company_id=self.context.company.id,
            branch_id=self.branch.id,
            invoice_id=invoice.id,
            job_source_identity_id=parent.id,
            job_id=parent.job_id,
            customer_id=invoice.customer_id,
            service_location_id=invoice.service_location_id,
            source_system=SOURCE_SYSTEM,
            source_invoice_id=record.source_id,
            source_status=source.status,
            external_metadata={
                **dict(source.external_metadata or {}),
                **_metadata(record),
            },
            first_run_id=self.operational_run_id,
        )
        session.add(identity)
        # The line-item identity has a composite FK to this parent.  Flush the
        # parent explicitly because these legacy lineage models do not expose
        # an ORM relationship for dependency ordering.
        await session.flush()
        session.add_all(
            InvoiceLineItemSourceIdentity(
                company_id=self.context.company.id,
                invoice_source_identity_id=identity.id,
                invoice_id=invoice.id,
                invoice_line_item_id=item.id,
                source_system=SOURCE_SYSTEM,
                source_line_item_id=source_item.source_id,
                first_run_id=self.operational_run_id,
            )
            for source_item, item in zip(source.line_items, items, strict=True)
        )
        await session.flush()
        return invoice

    async def _update_customer(
        self, session: AsyncSession, state: OverlaySourceState, record: OverlayRecord
    ):
        payload = record.payload
        customer = await session.get(
            Customer, UUID(state.native_id), with_for_update=True
        )
        if customer is None or customer.company_id != self.context.company.id:
            raise ValueError("overlay Customer target is missing or out of scope")
        source_updated_at = _datetime(payload.get("updated_at"))
        if source_updated_at and customer.updated_at > source_updated_at:
            raise OverlayDomainHold(
                "newer native Customer state is authoritative and remains unchanged"
            )
        first, last = _text(payload.get("first_name")), _text(payload.get("last_name"))
        name = hcp_customer_name(payload)
        if name is None:
            raise OverlayDomainHold("source Customer has no customer-owned name")
        company = name.legal_name
        return await self.customer_updates.stage_update(
            session,
            context=self.context,
            customer_id=UUID(state.native_id),
            data=CustomerUpdateRequest(
                display_name=name.display_name,
                legal_name=company,
                marketing_source=_text(payload.get("lead_source")),
                notes=_text(payload.get("notes")),
                first_name=first,
                last_name=last,
                business_name=company,
                primary_phone=_text(payload.get("mobile_number")),
                secondary_phone=_text(payload.get("home_number")),
                email=_text(payload.get("email")),
            ),
        )

    async def _update_job(
        self, session: AsyncSession, state: OverlaySourceState, record: OverlayRecord
    ):
        job = await session.get(Job, UUID(state.native_id), with_for_update=True)
        if job is None or job.company_id != self.context.company.id:
            raise ValueError("overlay Job target is missing or out of scope")
        source_updated_at = _datetime(record.payload.get("updated_at"))
        if source_updated_at and job.updated_at > source_updated_at:
            raise OverlayDomainHold(
                "newer native Job state is authoritative and remains unchanged"
            )
        if job.status != _job_status(record.payload):
            raise OverlayDomainHold("overlay Job lifecycle conflict must remain held")
        if job.status not in {"draft", "ready"}:
            raise OverlayDomainHold(
                "historical Job metadata is non-authoritative and remains held"
            )
        return await self.jobs.stage_update_job(
            session,
            context=self.context,
            command=UpdateJob(
                job_id=job.id,
                expected_version=job.concurrency_version,
                customer_reported_problem=_text(record.payload.get("description")),
            ),
        )

    async def _update_appointment(
        self, session: AsyncSession, state: OverlaySourceState, record: OverlayRecord
    ):
        appointment = await session.get(
            Appointment, UUID(state.native_id), with_for_update=True
        )
        if appointment is None or appointment.company_id != self.context.company.id:
            raise ValueError("overlay Appointment target is missing or out of scope")
        start = _datetime(record.payload.get("start_time"))
        end = _datetime(record.payload.get("end_time"))
        if appointment.status not in {"scheduled", "confirmed"} or not start or not end:
            raise OverlayDomainHold(
                "overlay Appointment lifecycle conflict must remain held"
            )
        acquired_at = _datetime(record.acquired_at)
        if acquired_at is not None and end < acquired_at:
            raise OverlayDomainHold(
                "historical Appointment window is not rescheduled into native truth"
            )
        if (appointment.arrival_window_start_at, appointment.arrival_window_end_at) == (
            start,
            end,
        ):
            return appointment
        return await self.scheduling.stage_reschedule_appointment(
            session,
            context=self.context,
            command=RescheduleAppointmentCommand(
                appointment_id=appointment.id,
                expected_version=appointment.concurrency_version,
                arrival_window_start_at=start,
                arrival_window_end_at=end,
                expected_duration_minutes=int((end - start).total_seconds() // 60),
                capacity_units=Decimal("1.00"),
                reason_code=AppointmentRescheduleReason.OPERATIONAL_ADJUSTMENT,
            ),
        )

    async def _stamp_identity(
        self, session: AsyncSession, record: OverlayRecord
    ) -> None:
        target = await self._target(session, record.key)
        if target is None:
            raise ValueError("overlay source identity disappeared")
        identity = target[0]
        if hasattr(identity, "external_metadata"):
            metadata = dict(identity.external_metadata or {})
            metadata.update(_metadata(record))
            identity.external_metadata = metadata

    async def _target(self, session: AsyncSession, key: OverlayKey):
        target = await self._lookup_target(session, key)
        if target is None or key.domain == "employee":
            return target
        identity, native = target
        if (
            native is None
            or identity.company_id != self.context.company.id
            or identity.branch_id != self.branch.id
        ):
            raise ValueError("overlay source identity scope or target mismatch")
        if key.domain == "service_location":
            owner = await session.get(Customer, native.customer_id)
            if owner is None or owner.company_id != self.context.company.id:
                raise ValueError("overlay Location owner scope mismatch")
        elif native.company_id != self.context.company.id or (
            key.domain != "customer" and native.branch_id != self.branch.id
        ):
            raise ValueError("overlay native target scope mismatch")
        if key.domain != "customer" and identity.customer_id != native.customer_id:
            raise ValueError("overlay Customer parent mismatch")
        if key.domain in {"job", "appointment", "estimate", "invoice"} and (
            identity.service_location_id != native.service_location_id
        ):
            raise ValueError("overlay Location parent mismatch")
        if key.domain in {"appointment", "estimate", "invoice"} and identity.job_id != native.job_id:
            raise ValueError("overlay Job parent mismatch")
        return target

    async def _lookup_target(self, session: AsyncSession, key: OverlayKey):
        company_id = self.context.company.id
        if key.domain == "customer":
            customer_identity = await self.repository.get_customer_identity(
                session,
                company_id=company_id,
                branch_id=self.branch.id,
                source_system=SOURCE_SYSTEM,
                source_customer_id=key.source_id,
            )
            return (
                (
                    customer_identity,
                    await session.get(Customer, customer_identity.customer_id),
                )
                if customer_identity
                else None
            )
        if key.domain == "service_location":
            location_identity = await session.scalar(
                select(ServiceLocationSourceIdentity).where(
                    ServiceLocationSourceIdentity.company_id == company_id,
                    ServiceLocationSourceIdentity.source_system == SOURCE_SYSTEM,
                    ServiceLocationSourceIdentity.source_location_id == key.source_id,
                )
            )
            return (
                (
                    location_identity,
                    await session.get(
                        ServiceLocation, location_identity.service_location_id
                    ),
                )
                if location_identity
                else None
            )
        if key.domain == "job":
            job_identity = await self.repository.get_job_identity(
                session,
                company_id=company_id,
                source_system=SOURCE_SYSTEM,
                source_job_id=key.source_id,
            )
            return (
                (job_identity, await session.get(Job, job_identity.job_id))
                if job_identity
                else None
            )
        if key.domain == "appointment":
            appointment_identity = await self.repository.get_appointment_identity(
                session,
                company_id=company_id,
                source_system=SOURCE_SYSTEM,
                source_appointment_id=key.source_id,
            )
            return (
                (
                    appointment_identity,
                    await session.get(Appointment, appointment_identity.appointment_id),
                )
                if appointment_identity
                else None
            )
        if key.domain == "employee":
            crosswalk = await session.scalar(
                select(HcpEmployeeSourceCrosswalk).where(
                    HcpEmployeeSourceCrosswalk.company_id == company_id,
                    HcpEmployeeSourceCrosswalk.native_employee_id == key.source_id,
                    HcpEmployeeSourceCrosswalk.employee_id.is_not(None),
                )
            )
            return (
                (crosswalk, await session.get(Employee, crosswalk.employee_id))
                if crosswalk is not None
                else None
            )
        if key.domain == "estimate":
            identity = await session.scalar(
                select(EstimateSourceIdentity).where(
                    EstimateSourceIdentity.company_id == company_id,
                    EstimateSourceIdentity.source_system == SOURCE_SYSTEM,
                    EstimateSourceIdentity.source_estimate_id == key.source_id,
                )
            )
            return (
                (identity, await session.get(Estimate, identity.estimate_id))
                if identity
                else None
            )
        if key.domain == "invoice":
            identity = await session.scalar(
                select(InvoiceSourceIdentity).where(
                    InvoiceSourceIdentity.company_id == company_id,
                    InvoiceSourceIdentity.source_system == SOURCE_SYSTEM,
                    InvoiceSourceIdentity.source_invoice_id == key.source_id,
                )
            )
            return (
                (identity, await session.get(Invoice, identity.invoice_id))
                if identity
                else None
            )
        return None

    async def _customer_identity(
        self, session: AsyncSession, parents: tuple[OverlayKey, ...]
    ):
        key = next((item for item in parents if item.domain == "customer"), None)
        if key is None:
            raise ValueError("Location Customer parent is missing")
        identity = await self.repository.get_customer_identity(
            session,
            company_id=self.context.company.id,
            branch_id=self.branch.id,
            source_system=SOURCE_SYSTEM,
            source_customer_id=key.source_id,
        )
        if identity is None:
            raise ValueError("Location Customer parent is unresolved")
        return identity

    async def _job_parents(
        self, session: AsyncSession, parents: tuple[OverlayKey, ...]
    ):
        customer = await self._customer_identity(session, parents)
        key = next(
            (item for item in parents if item.domain == "service_location"), None
        )
        if key is None:
            raise ValueError("Job Location parent is missing")
        location = await self.repository.get_location_identity(
            session,
            company_id=self.context.company.id,
            customer_source_identity_id=customer.id,
            source_system=SOURCE_SYSTEM,
            source_location_id=key.source_id,
        )
        if (
            location is None
            or location.branch_id != self.branch.id
            or location.customer_id != customer.customer_id
        ):
            raise ValueError("Job Location parent is unresolved")
        return customer, location

    async def _appointment_parent(
        self, session: AsyncSession, parents: tuple[OverlayKey, ...]
    ):
        key = next((item for item in parents if item.domain == "job"), None)
        if key is None:
            raise ValueError("Appointment Job parent is missing")
        identity = await self.repository.get_job_identity(
            session,
            company_id=self.context.company.id,
            source_system=SOURCE_SYSTEM,
            source_job_id=key.source_id,
        )
        job = (
            await session.get(Job, identity.job_id, with_for_update=True)
            if identity
            else None
        )
        if (
            identity is None or job is None
            or identity.branch_id != self.branch.id
            or job.branch_id != self.branch.id
            or job.company_id != self.context.company.id
            or job.customer_id != identity.customer_id
            or job.service_location_id != identity.service_location_id
        ):
            raise ValueError("Appointment Job parent is unresolved")
        return identity, job


def _text(value: object) -> str | None:
    result = str(value).strip() if value is not None else ""
    return result or None


def _datetime(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None


def _job_status(payload: Mapping[str, object]) -> str:
    source = str(payload.get("work_status") or "")
    try:
        return JOB_STATUS[source]
    except KeyError as error:
        raise ValueError("unsupported HCP Job lifecycle") from error


def _technicians(payload: Mapping[str, object]) -> list[str]:
    employees = payload.get("assigned_employees")
    return (
        [
            str(item["id"])
            for item in employees
            if isinstance(item, Mapping) and item.get("id")
        ]
        if isinstance(employees, list)
        else []
    )


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _string_list(value: object) -> list[str]:
    return [str(item) for item in value] if isinstance(value, list) else []


def _location(payload: Mapping[str, object]) -> ServiceLocationCreate:
    if not all(payload.get(key) for key in ("street", "city", "state", "zip")):
        raise OverlayDomainHold("source Location address is incomplete")
    country = str(payload.get("country") or "US").upper()
    if country in {"USA", "UNITED STATES", "UNITED STATES OF AMERICA"}:
        country = "US"
    return ServiceLocationCreate(
        nickname=_text(payload.get("type")),
        address=str(payload["street"]),
        address_line_2=_text(payload.get("street_line_2")),
        city=str(payload["city"]),
        state=str(payload["state"]),
        postal_code=str(payload["zip"]),
        country=country,
        is_primary=False,
        active=True,
    )


def _metadata(record: OverlayRecord) -> dict[str, object]:
    return {
        "current_overlay_source_digest": record.source_digest,
        "current_overlay_acquired_at": record.acquired_at,
        "current_overlay_contract": TRANSFORMATION_VERSION,
    }


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
