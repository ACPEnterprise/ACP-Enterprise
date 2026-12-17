import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Collection
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounting.business_calendar import company_zone
from app.accounting.models import (
    Account,
    AccountingPeriod,
    ChartVersion,
    ControlAccountAssignment,
)
from app.accounting.operational_holds import active_operational_hold
from app.accounts_payable.aging import (
    AgingApplicationFact,
    AgingBillFact,
    AgingEntryFact,
    entries_for_bill_scope,
    reconstruct_bill_open_amount,
)
from app.accounts_payable.contracts import (
    BillSpec,
    CreditSpec,
    DisbursementSpec,
    PostingReceiptSpec,
    VendorSpec,
)
from app.accounts_payable.errors import APConflict, APNotFound, APValidation
from app.accounts_payable.models import (
    AccountingVendor,
    APAccountMapping,
    APPostingReceipt,
    APSubledgerEntry,
    BillLine,
    BillRevision,
    CreditApplication,
    Disbursement,
    DisbursementApplication,
    DuplicateOverride,
    VendorBill,
    VendorCredit,
    VendorSourceMapping,
)
from app.events.schemas import BusinessEventCreate
from app.events.service import BusinessEventService
from app.events.types import EventType
from app.platform.audit.models import AuditRecord
from app.procurement_matching.models import ProcurementMatch
from app.procurement_matching.service import is_current_eligible_match

CENT = Decimal("0.01")


def _exact_amount(value: Decimal) -> Decimal:
    if not value.is_finite() or not 0 < value < 10**16 or value != value.quantize(CENT):
        raise APValidation("A positive exact cent amount is required.")
    return value.quantize(CENT)


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def normalize_document(value: str) -> str:
    normalized = re.sub(r"[^A-Z0-9]", "", value.upper())
    if not normalized:
        raise APValidation("A genuine vendor document number is required.")
    return normalized


class AccountsPayableService:
    @staticmethod
    def _validate_page(limit: int, offset: int) -> None:
        if not 1 <= limit <= 200 or offset < 0:
            raise APValidation("AP page is invalid.")

    async def list_vendors(
        self,
        session: AsyncSession,
        company_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[AccountingVendor, ...]:
        self._validate_page(limit, offset)
        rows = await session.scalars(
            select(AccountingVendor)
            .where(AccountingVendor.company_id == company_id)
            .order_by(
                AccountingVendor.display_name,
                AccountingVendor.code,
                AccountingVendor.id,
            )
            .limit(limit)
            .offset(offset)
        )
        return tuple(rows)

    async def list_account_mappings(
        self,
        session: AsyncSession,
        company_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[APAccountMapping, ...]:
        self._validate_page(limit, offset)
        rows = await session.scalars(
            select(APAccountMapping)
            .where(APAccountMapping.company_id == company_id)
            .order_by(
                APAccountMapping.mapping_key,
                APAccountMapping.effective_from.desc(),
                APAccountMapping.id,
            )
            .limit(limit)
            .offset(offset)
        )
        return tuple(rows)

    async def list_bills(
        self,
        session: AsyncSession,
        company_id: UUID,
        authorized_branch_ids: Collection[UUID],
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[VendorBill, ...]:
        self._validate_page(limit, offset)
        if not authorized_branch_ids:
            return ()
        rows = await session.scalars(
            select(VendorBill)
            .where(
                VendorBill.company_id == company_id,
                VendorBill.branch_id.in_(authorized_branch_ids),
            )
            .order_by(
                VendorBill.due_date,
                VendorBill.bill_number,
                VendorBill.id,
            )
            .limit(limit)
            .offset(offset)
        )
        return tuple(rows)

    async def create_vendor(
        self, session: AsyncSession, spec: VendorSpec
    ) -> AccountingVendor:
        if not all(
            (
                spec.code.strip(),
                spec.legal_name.strip(),
                spec.display_name.strip(),
                spec.provenance.strip(),
            )
        ):
            raise APValidation("Vendor identity fields are required.")
        async with session.begin():
            await self._lock_identities(
                session, f"ap:vendor:{spec.company_id}:{spec.code.strip()}"
            )
            existing = await session.scalar(
                select(AccountingVendor)
                .where(
                    AccountingVendor.company_id == spec.company_id,
                    AccountingVendor.code == spec.code.strip(),
                )
                .with_for_update()
            )
            if existing:
                raise APConflict(
                    "Vendor code is already assigned and cannot be reused."
                )
            vendor = AccountingVendor(
                company_id=spec.company_id,
                code=spec.code.strip(),
                legal_name=spec.legal_name.strip(),
                display_name=spec.display_name.strip(),
                provenance=spec.provenance.strip(),
                default_terms=spec.default_terms,
                created_by_user_id=spec.actor_user_id,
            )
            session.add(vendor)
            await session.flush()
            self._event(
                session,
                EventType.ACCOUNTS_PAYABLE_VENDOR_CREATED,
                vendor.id,
                spec.company_id,
                spec.actor_user_id,
                {"vendor_id": str(vendor.id)},
            )
            self._audit(
                session,
                "accounts_payable.vendor_created",
                "ap_vendor",
                vendor.id,
                spec.company_id,
                spec.actor_user_id,
            )
        return vendor

    async def map_vendor(
        self,
        session: AsyncSession,
        company_id: UUID,
        vendor_id: UUID,
        actor_id: UUID,
        source_system: str,
        source_company_id: str,
        source_vendor_id: str,
        source_digest: str,
    ) -> VendorSourceMapping:
        async with session.begin():
            vendor = await self._vendor(session, company_id, vendor_id, lock=True)
            if vendor.status != "active" or not all(
                value.strip()
                for value in (
                    source_system,
                    source_company_id,
                    source_vendor_id,
                    source_digest,
                )
            ):
                raise APValidation(
                    "Active vendor and immutable source identity evidence are required."
                )
            await self._lock_identities(
                session,
                f"ap:vendor-source:{company_id}:{source_system}:{source_company_id}:{source_vendor_id}",
            )
            existing = await session.scalar(
                select(VendorSourceMapping)
                .where(
                    VendorSourceMapping.company_id == company_id,
                    VendorSourceMapping.source_system == source_system,
                    VendorSourceMapping.source_company_id == source_company_id,
                    VendorSourceMapping.source_vendor_id == source_vendor_id,
                )
                .with_for_update()
            )
            if existing:
                if (
                    existing.vendor_id != vendor_id
                    or existing.source_digest != source_digest
                ):
                    raise APConflict(
                        "Source vendor identity is already mapped differently."
                    )
                return existing
            mapping = VendorSourceMapping(
                company_id=company_id,
                vendor_id=vendor_id,
                source_system=source_system,
                source_company_id=source_company_id,
                source_vendor_id=source_vendor_id,
                source_digest=source_digest,
                mapped_by_user_id=actor_id,
            )
            session.add(mapping)
            await session.flush()
            self._event(
                session,
                EventType.ACCOUNTS_PAYABLE_VENDOR_MAPPED,
                mapping.id,
                company_id,
                actor_id,
                {"vendor_id": str(vendor_id), "mapping_id": str(mapping.id)},
            )
        return mapping

    async def archive_vendor(
        self,
        session: AsyncSession,
        company_id: UUID,
        vendor_id: UUID,
        actor_id: UUID,
        expected_version: int,
    ) -> AccountingVendor:
        async with session.begin():
            vendor = await self._vendor(session, company_id, vendor_id, lock=True)
            if vendor.version != expected_version or vendor.status != "active":
                raise APConflict("Vendor state or version changed.")
            vendor.status = "archived"
            vendor.version += 1
            vendor.archived_at = datetime.now(timezone.utc)
            self._audit(
                session,
                "accounts_payable.vendor_archived",
                "ap_vendor",
                vendor.id,
                company_id,
                actor_id,
            )
        return vendor

    async def create_account_mapping(
        self,
        session: AsyncSession,
        company_id: UUID,
        actor_id: UUID,
        mapping_key: str,
        classification: str,
        account_id: UUID,
        effective_from: date,
        effective_to: date | None,
        policy_version: str,
    ) -> APAccountMapping:
        if (
            classification
            not in {
                "expense",
                "prepaid",
                "fixed_asset",
                "inventory_asset",
                "tax",
                "freight",
                "discount",
                "cash",
                "clearing",
                "other",
            }
            or not mapping_key.strip()
            or not policy_version.strip()
        ):
            raise APValidation(
                "Complete Finance-approved mapping classification and version are required."
            )
        if effective_to is not None and effective_to < effective_from:
            raise APValidation("Mapping effective range is invalid.")
        async with session.begin():
            account = await session.scalar(
                select(Account).where(
                    Account.company_id == company_id,
                    Account.id == account_id,
                    Account.status == "active",
                )
            )
            if account is None:
                raise APValidation(
                    "An active same-Company Accounting Core account is required."
                )
            overlap = await session.scalar(
                select(APAccountMapping).where(
                    APAccountMapping.company_id == company_id,
                    APAccountMapping.mapping_key == mapping_key,
                    APAccountMapping.effective_from <= (effective_to or date.max),
                    (
                        APAccountMapping.effective_to.is_(None)
                        | (APAccountMapping.effective_to >= effective_from)
                    ),
                )
            )
            if overlap:
                raise APConflict(
                    "Account mapping effective range overlaps existing authority."
                )
            row = APAccountMapping(
                company_id=company_id,
                mapping_key=mapping_key,
                classification=classification,
                account_id=account_id,
                effective_from=effective_from,
                effective_to=effective_to,
                policy_version=policy_version,
                approved_by_user_id=actor_id,
            )
            session.add(row)
        return row

    async def create_bill(self, session: AsyncSession, spec: BillSpec) -> VendorBill:
        normalized = normalize_document(spec.vendor_document_number)
        canonical = _digest(spec)
        total = sum(
            (line.net_amount + line.tax_amount for line in spec.lines), Decimal(0)
        ).quantize(CENT)
        if (
            not spec.lines
            or total <= 0
            or spec.due_date < spec.bill_date
            or not spec.evidence_reference.strip()
        ):
            raise APValidation(
                "Complete positive bill lines, valid dates, and evidence are required."
            )
        async with session.begin():
            await self._lock_identities(
                session,
                f"ap:bill-source:{spec.company_id}:{spec.source_system}:{spec.source_identity}",
                f"ap:bill-number:{spec.company_id}",
            )
            replay = await session.scalar(
                select(VendorBill)
                .where(
                    VendorBill.company_id == spec.company_id,
                    VendorBill.source_system == spec.source_system,
                    VendorBill.source_identity == spec.source_identity,
                )
                .with_for_update()
            )
            if replay:
                revision = await session.scalar(
                    select(BillRevision).where(
                        BillRevision.company_id == spec.company_id,
                        BillRevision.bill_id == replay.id,
                        BillRevision.revision == 1,
                    )
                )
                if (
                    replay.source_digest != spec.source_digest
                    or revision is None
                    or revision.canonical_digest != canonical
                ):
                    raise APConflict(
                        "Source identity conflicts with prior bill evidence."
                    )
                return replay
            await self._validate_core(
                session, spec.company_id, spec.currency, spec.bill_date
            )
            await self._vendor(session, spec.company_id, spec.vendor_id, lock=True)
            await self._assert_operation_allowed(
                session,
                company_id=spec.company_id,
                families=("bill", "accounts_payable_control"),
                source_identities=(spec.source_identity,),
            )
            duplicate = await session.scalar(
                select(VendorBill).where(
                    VendorBill.company_id == spec.company_id,
                    VendorBill.vendor_id == spec.vendor_id,
                    VendorBill.normalized_document_number == normalized,
                )
            )
            if duplicate:
                raise APConflict("Hard duplicate vendor bill identity.")
            for line in spec.lines:
                await self._mapping(
                    session, spec.company_id, line.mapping_id, spec.bill_date
                )
                if (
                    line.quantity <= 0
                    or line.net_amount < 0
                    or line.tax_amount < 0
                    or line.branch_id != spec.branch_id
                ):
                    raise APValidation(
                        "Bill line amount, quantity, and Branch scope are invalid."
                    )
            count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(VendorBill)
                    .where(VendorBill.company_id == spec.company_id)
                )
                or 0
            )
            bill = VendorBill(
                company_id=spec.company_id,
                branch_id=spec.branch_id,
                vendor_id=spec.vendor_id,
                bill_number=f"BILL-{count + 1:06d}",
                vendor_document_number=spec.vendor_document_number.strip(),
                normalized_document_number=normalized,
                bill_date=spec.bill_date,
                received_date=spec.received_date,
                due_date=spec.due_date,
                terms_snapshot=spec.terms_snapshot,
                currency=spec.currency.upper(),
                total_amount=total,
                open_amount=total,
                source_system=spec.source_system,
                source_identity=spec.source_identity,
                source_digest=spec.source_digest,
                evidence_reference=spec.evidence_reference,
                prepared_by_user_id=spec.actor_user_id,
                replacement_for_bill_id=spec.replacement_for_bill_id,
            )
            session.add(bill)
            await session.flush()
            revision = BillRevision(
                company_id=spec.company_id,
                bill_id=bill.id,
                revision=1,
                canonical_digest=canonical,
                created_by_user_id=spec.actor_user_id,
            )
            session.add(revision)
            await session.flush()
            session.add_all(
                [
                    BillLine(
                        company_id=spec.company_id,
                        revision_id=revision.id,
                        position=index,
                        description=line.description,
                        quantity=line.quantity,
                        unit=line.unit,
                        net_amount=line.net_amount,
                        tax_amount=line.tax_amount,
                        mapping_id=line.mapping_id,
                        branch_id=line.branch_id,
                        purchasing_reference=line.purchasing_reference,
                        receipt_reference=line.receipt_reference,
                    )
                    for index, line in enumerate(spec.lines, 1)
                ]
            )
            self._audit(
                session,
                "accounts_payable.bill_created",
                "ap_bill",
                bill.id,
                spec.company_id,
                spec.actor_user_id,
            )
        return bill

    async def submit_bill(
        self,
        session: AsyncSession,
        company_id: UUID,
        bill_id: UUID,
        actor_id: UUID,
        expected_version: int,
        authorized_branch_ids: frozenset[UUID],
    ) -> VendorBill:
        return await self._transition(
            session,
            company_id,
            bill_id,
            actor_id,
            expected_version,
            "draft",
            "submitted",
            authorized_branch_ids,
        )

    async def approve_bill(
        self,
        session: AsyncSession,
        company_id: UUID,
        bill_id: UUID,
        actor_id: UUID,
        expected_version: int,
        authorized_branch_ids: frozenset[UUID],
    ) -> VendorBill:
        async with session.begin():
            await self._lock_identities(
                session, f"procurement-match:{company_id}:{bill_id}"
            )
            bill = await self._bill(
                session,
                company_id,
                bill_id,
                lock=True,
                branch_ids=authorized_branch_ids,
            )
            await self._assert_bill_operation_allowed(session, bill)
            if bill.status != "submitted" or bill.version != expected_version:
                raise APConflict("Bill state or version changed.")
            if bill.prepared_by_user_id == actor_id:
                raise APValidation("Bill preparer cannot approve the same bill.")
            revision_for_match = await session.scalar(
                select(BillRevision).where(
                    BillRevision.company_id == company_id,
                    BillRevision.bill_id == bill.id,
                    BillRevision.revision == bill.current_revision,
                )
            )
            has_purchasing_reference = (
                await session.scalar(
                    select(BillLine.id).where(
                        BillLine.company_id == company_id,
                        BillLine.revision_id == revision_for_match.id,
                        BillLine.purchasing_reference.is_not(None),
                    )
                )
                if revision_for_match
                else None
            )
            if has_purchasing_reference is not None:
                procurement_match = await session.scalar(
                    select(ProcurementMatch)
                    .where(
                        ProcurementMatch.company_id == company_id,
                        ProcurementMatch.vendor_bill_id == bill.id,
                        ProcurementMatch.superseded_at.is_(None),
                    )
                    .with_for_update()
                )
                if procurement_match is None or not await is_current_eligible_match(
                    session, procurement_match, bill, lock_order=True
                ):
                    raise APConflict(
                        "PO-backed Vendor Bill requires current eligible three-way match evidence."
                    )
            await self._validate_core(
                session, company_id, bill.currency, bill.bill_date
            )
            possible = await session.scalar(
                select(VendorBill).where(
                    VendorBill.company_id == company_id,
                    VendorBill.vendor_id == bill.vendor_id,
                    VendorBill.id != bill.id,
                    VendorBill.bill_date == bill.bill_date,
                    VendorBill.currency == bill.currency,
                    VendorBill.total_amount == bill.total_amount,
                )
            )
            override = await session.scalar(
                select(DuplicateOverride).where(
                    DuplicateOverride.company_id == company_id,
                    DuplicateOverride.bill_id == bill.id,
                )
            )
            if possible and override is None:
                raise APConflict(
                    "Possible duplicate requires independent override evidence."
                )
            revision = await session.scalar(
                select(BillRevision)
                .where(
                    BillRevision.company_id == company_id,
                    BillRevision.bill_id == bill.id,
                    BillRevision.revision == bill.current_revision,
                )
                .with_for_update()
            )
            assert revision is not None
            revision.frozen_at = datetime.now(timezone.utc)
            bill.status = "approved"
            bill.approved_by_user_id = actor_id
            bill.version += 1
            entry = APSubledgerEntry(
                company_id=company_id,
                branch_id=bill.branch_id,
                vendor_id=bill.vendor_id,
                currency=bill.currency,
                entry_type="bill",
                source_id=bill.id,
                effective_date=bill.bill_date,
                amount=bill.total_amount,
                idempotency_key=f"bill:{bill.id}:{bill.current_revision}",
                evidence_digest=revision.canonical_digest,
                actor_user_id=actor_id,
            )
            session.add(entry)
            event = self._event(
                session,
                EventType.ACCOUNTS_PAYABLE_BILL_APPROVED,
                bill.id,
                company_id,
                actor_id,
                {
                    "bill_id": str(bill.id),
                    "amount": str(bill.total_amount),
                    "currency": bill.currency,
                },
            )
            await session.flush()
            entry.idempotency_key = f"event:{event.id}"
            self._audit(
                session,
                "accounts_payable.bill_approved",
                "ap_bill",
                bill.id,
                company_id,
                actor_id,
            )
        return bill

    async def authorize_duplicate(
        self,
        session: AsyncSession,
        company_id: UUID,
        bill_id: UUID,
        duplicate_bill_id: UUID,
        requester_id: UUID,
        reviewer_id: UUID,
        reason: str,
        evidence_reference: str,
        authorized_branch_ids: frozenset[UUID],
    ) -> DuplicateOverride:
        if (
            requester_id == reviewer_id
            or not reason.strip()
            or not evidence_reference.strip()
        ):
            raise APValidation(
                "Independent reviewer, reason, and evidence are required."
            )
        async with session.begin():
            await self._bill(
                session,
                company_id,
                bill_id,
                lock=True,
                branch_ids=authorized_branch_ids,
            )
            await self._bill(
                session, company_id, duplicate_bill_id, branch_ids=authorized_branch_ids
            )
            row = DuplicateOverride(
                company_id=company_id,
                bill_id=bill_id,
                duplicate_bill_id=duplicate_bill_id,
                requester_user_id=requester_id,
                reviewer_user_id=reviewer_id,
                reason=reason,
                evidence_reference=evidence_reference,
            )
            session.add(row)
        return row

    async def issue_credit(
        self, session: AsyncSession, spec: CreditSpec
    ) -> VendorCredit:
        amount = _exact_amount(spec.amount)
        if amount <= 0 or not spec.reason.strip():
            raise APValidation("Positive credit and reason are required.")
        async with session.begin():
            await self._lock_identities(
                session,
                f"ap:credit-source:{spec.company_id}:{spec.source_system}:{spec.source_identity}",
            )
            replay = await session.scalar(
                select(VendorCredit).where(
                    VendorCredit.company_id == spec.company_id,
                    VendorCredit.source_system == spec.source_system,
                    VendorCredit.source_identity == spec.source_identity,
                )
            )
            if replay:
                if (
                    replay.source_digest != spec.source_digest
                    or replay.credit_number != spec.credit_number
                    or replay.credit_date != spec.credit_date
                    or replay.mapping_id != spec.mapping_id
                    or replay.reason != spec.reason
                    or replay.created_by_user_id != spec.actor_user_id
                    or replay.vendor_id != spec.vendor_id
                    or replay.amount != amount
                    or replay.currency != spec.currency.upper()
                ):
                    raise APConflict(
                        "Source identity conflicts with prior credit evidence."
                    )
                return replay
            await self._assert_operation_allowed(
                session,
                company_id=spec.company_id,
                families=("vendor_credit", "credit", "accounts_payable_control"),
                source_identities=(spec.source_identity,),
            )
            await self._vendor(session, spec.company_id, spec.vendor_id)
            await self._validate_core(
                session, spec.company_id, spec.currency, spec.credit_date
            )
            await self._mapping(
                session, spec.company_id, spec.mapping_id, spec.credit_date
            )
            credit = VendorCredit(
                company_id=spec.company_id,
                vendor_id=spec.vendor_id,
                credit_number=spec.credit_number,
                credit_date=spec.credit_date,
                currency=spec.currency.upper(),
                amount=amount,
                available_amount=amount,
                reason=spec.reason,
                mapping_id=spec.mapping_id,
                source_system=spec.source_system,
                source_identity=spec.source_identity,
                source_digest=spec.source_digest,
                created_by_user_id=spec.actor_user_id,
            )
            session.add(credit)
            await session.flush()
            session.add(
                APSubledgerEntry(
                    company_id=spec.company_id,
                    vendor_id=spec.vendor_id,
                    currency=credit.currency,
                    entry_type="credit",
                    source_id=credit.id,
                    effective_date=credit.credit_date,
                    amount=-amount,
                    idempotency_key=f"credit:{credit.id}",
                    evidence_digest=credit.source_digest,
                    actor_user_id=spec.actor_user_id,
                )
            )
            self._event(
                session,
                EventType.ACCOUNTS_PAYABLE_VENDOR_CREDIT_ISSUED,
                credit.id,
                spec.company_id,
                spec.actor_user_id,
                {"credit_id": str(credit.id), "amount": str(amount)},
            )
        return credit

    async def apply_credit(
        self,
        session: AsyncSession,
        company_id: UUID,
        credit_id: UUID,
        bill_id: UUID,
        actor_id: UUID,
        amount: Decimal,
        idempotency_key: str,
        authorized_branch_ids: frozenset[UUID],
    ) -> CreditApplication:
        amount = _exact_amount(amount)
        async with session.begin():
            await self._lock_identities(
                session, f"ap:credit-application:{company_id}:{idempotency_key}"
            )
            bill = await self._bill(
                session,
                company_id,
                bill_id,
                lock=True,
                branch_ids=authorized_branch_ids,
            )
            replay = await session.scalar(
                select(CreditApplication).where(
                    CreditApplication.company_id == company_id,
                    CreditApplication.idempotency_key == idempotency_key,
                )
            )
            if replay:
                if (
                    replay.credit_id != credit_id
                    or replay.actor_user_id != actor_id
                    or replay.bill_id != bill_id
                    or replay.amount != amount
                ):
                    raise APConflict(
                        "Idempotency key conflicts with prior credit application."
                    )
                return replay
            await self._assert_bill_operation_allowed(session, bill)
            credit = await session.scalar(
                select(VendorCredit)
                .where(
                    VendorCredit.company_id == company_id, VendorCredit.id == credit_id
                )
                .with_for_update()
            )
            if credit is None:
                raise APNotFound("Vendor credit was not found.")
            await self._assert_operation_allowed(
                session,
                company_id=company_id,
                families=("vendor_credit", "credit", "accounts_payable_control"),
                source_identities=(credit.source_identity,),
                native_identities=(str(credit.id), credit.credit_number),
            )
            if (
                credit.vendor_id != bill.vendor_id
                or credit.currency != bill.currency
                or amount <= 0
                or amount > credit.available_amount
                or amount > bill.open_amount
            ):
                raise APValidation(
                    "Credit application cannot cross vendor/currency or exceed available amounts."
                )
            effective_date = datetime.now(
                await company_zone(session, company_id, APValidation)
            ).date()
            await self._require_open_period(session, company_id, effective_date)
            if bill.status not in {
                "approved",
                "posted",
                "partially_paid",
            } or effective_date < max(bill.bill_date, credit.credit_date):
                raise APConflict(
                    "Credit requires an approved bill and effective source documents."
                )
            credit.available_amount -= amount
            bill.open_amount -= amount
            if not bill.open_amount:
                bill.status = "credited"
            app = CreditApplication(
                company_id=company_id,
                credit_id=credit_id,
                bill_id=bill_id,
                amount=amount,
                idempotency_key=idempotency_key,
                actor_user_id=actor_id,
            )
            session.add(app)
            await session.flush()
            session.add(
                APSubledgerEntry(
                    company_id=company_id,
                    branch_id=bill.branch_id,
                    vendor_id=bill.vendor_id,
                    currency=bill.currency,
                    entry_type="credit_application",
                    source_id=app.id,
                    effective_date=effective_date,
                    amount=Decimal(0),
                    idempotency_key=f"credit-application:{app.id}",
                    evidence_digest=_digest(app.id),
                    actor_user_id=actor_id,
                )
            )
            self._event(
                session,
                EventType.ACCOUNTS_PAYABLE_VENDOR_CREDIT_APPLIED,
                app.id,
                company_id,
                actor_id,
                {
                    "credit_id": str(credit_id),
                    "bill_id": str(bill_id),
                    "amount": str(amount),
                },
            )
        return app

    async def unapply_credit(
        self,
        session: AsyncSession,
        company_id: UUID,
        application_id: UUID,
        actor_id: UUID,
        idempotency_key: str,
        authorized_branch_ids: frozenset[UUID],
    ) -> CreditApplication:
        async with session.begin():
            await self._lock_identities(
                session, f"ap:credit-unapply:{company_id}:{idempotency_key}"
            )
            existing_entry = await session.scalar(
                select(APSubledgerEntry).where(
                    APSubledgerEntry.company_id == company_id,
                    APSubledgerEntry.idempotency_key == idempotency_key,
                )
            )
            application = await session.scalar(
                select(CreditApplication)
                .where(
                    CreditApplication.company_id == company_id,
                    CreditApplication.id == application_id,
                )
                .with_for_update()
            )
            if application is None:
                raise APNotFound("Credit application was not found.")
            bill = await self._bill(
                session,
                company_id,
                application.bill_id,
                lock=True,
                branch_ids=authorized_branch_ids,
            )
            if existing_entry:
                if (
                    existing_entry.entry_type != "credit_unapplication"
                    or existing_entry.source_id != application.id
                    or existing_entry.actor_user_id != actor_id
                    or application.status != "unapplied"
                ):
                    raise APConflict(
                        "Idempotency key conflicts with prior credit unapplication."
                    )
                return application
            await self._assert_bill_operation_allowed(session, bill)
            if application.status != "applied":
                raise APConflict("Credit application is already unapplied.")
            credit = await session.scalar(
                select(VendorCredit)
                .where(
                    VendorCredit.company_id == company_id,
                    VendorCredit.id == application.credit_id,
                )
                .with_for_update()
            )
            assert credit is not None
            await self._assert_operation_allowed(
                session,
                company_id=company_id,
                families=("vendor_credit", "credit", "accounts_payable_control"),
                source_identities=(credit.source_identity,),
                native_identities=(str(credit.id), credit.credit_number),
            )
            effective_date = datetime.now(
                await company_zone(session, company_id, APValidation)
            ).date()
            await self._require_open_period(session, company_id, effective_date)
            credit.available_amount += application.amount
            bill.open_amount += application.amount
            if bill.status in {"credited", "paid"}:
                bill.status = (
                    "posted" if bill.accounting_status == "posted" else "approved"
                )
            application.status = "unapplied"
            session.add(
                APSubledgerEntry(
                    company_id=company_id,
                    branch_id=bill.branch_id,
                    vendor_id=bill.vendor_id,
                    currency=bill.currency,
                    entry_type="credit_unapplication",
                    source_id=application.id,
                    effective_date=effective_date,
                    amount=Decimal(0),
                    idempotency_key=idempotency_key,
                    evidence_digest=_digest(application.id),
                    actor_user_id=actor_id,
                )
            )
        return application

    async def record_disbursement(
        self, session: AsyncSession, spec: DisbursementSpec
    ) -> Disbursement:
        amount = _exact_amount(spec.amount)
        if (
            amount <= 0
            or spec.recorder_user_id == spec.approver_user_id
            or not all(
                (
                    spec.external_reference.strip(),
                    spec.source_identity.strip(),
                    spec.evidence_digest.strip(),
                )
            )
        ):
            raise APValidation(
                "Verified evidence and distinct recorder/approver are required."
            )
        async with session.begin():
            await self._lock_identities(
                session,
                f"ap:disbursement-source:{spec.company_id}:{spec.source_system}:{spec.source_identity}",
            )
            replay = await session.scalar(
                select(Disbursement).where(
                    Disbursement.company_id == spec.company_id,
                    Disbursement.source_system == spec.source_system,
                    Disbursement.source_identity == spec.source_identity,
                )
            )
            if replay:
                if (
                    replay.evidence_digest != spec.evidence_digest
                    or replay.branch_id != spec.branch_id
                    or replay.effective_date != spec.effective_date
                    or replay.method_category != spec.method_category
                    or replay.external_reference != spec.external_reference
                    or replay.recorder_user_id != spec.recorder_user_id
                    or replay.approver_user_id != spec.approver_user_id
                    or replay.vendor_id != spec.vendor_id
                    or replay.amount != amount
                    or replay.currency != spec.currency.upper()
                ):
                    raise APConflict(
                        "Source identity conflicts with prior disbursement evidence."
                    )
                return replay
            await self._assert_operation_allowed(
                session,
                company_id=spec.company_id,
                families=("disbursement", "payment", "accounts_payable_control"),
                source_identities=(spec.source_identity,),
            )
            await self._vendor(session, spec.company_id, spec.vendor_id)
            await self._validate_core(
                session, spec.company_id, spec.currency, spec.effective_date
            )
            row = Disbursement(
                company_id=spec.company_id,
                branch_id=spec.branch_id,
                vendor_id=spec.vendor_id,
                amount=amount,
                available_amount=amount,
                currency=spec.currency.upper(),
                effective_date=spec.effective_date,
                method_category=spec.method_category,
                external_reference=spec.external_reference,
                source_system=spec.source_system,
                source_identity=spec.source_identity,
                evidence_digest=spec.evidence_digest,
                recorder_user_id=spec.recorder_user_id,
                approver_user_id=spec.approver_user_id,
            )
            session.add(row)
            await session.flush()
            self._event(
                session,
                EventType.ACCOUNTS_PAYABLE_DISBURSEMENT_RECORDED,
                row.id,
                spec.company_id,
                spec.recorder_user_id,
                {"disbursement_id": str(row.id), "amount": str(amount)},
            )
        return row

    async def apply_disbursement(
        self,
        session: AsyncSession,
        company_id: UUID,
        disbursement_id: UUID,
        bill_id: UUID,
        actor_id: UUID,
        amount: Decimal,
        idempotency_key: str,
        authorized_branch_ids: frozenset[UUID],
    ) -> DisbursementApplication:
        amount = _exact_amount(amount)
        async with session.begin():
            await self._lock_identities(
                session, f"ap:disbursement-application:{company_id}:{idempotency_key}"
            )
            disbursement = await session.scalar(
                select(Disbursement)
                .where(
                    Disbursement.company_id == company_id,
                    Disbursement.id == disbursement_id,
                )
                .with_for_update()
            )
            if disbursement is None:
                raise APNotFound("Disbursement was not found.")
            if disbursement.branch_id not in authorized_branch_ids:
                raise APNotFound("Disbursement was not found.")
            bill = await self._bill(
                session,
                company_id,
                bill_id,
                lock=True,
                branch_ids=authorized_branch_ids,
            )
            replay = await session.scalar(
                select(DisbursementApplication).where(
                    DisbursementApplication.company_id == company_id,
                    DisbursementApplication.idempotency_key == idempotency_key,
                )
            )
            if replay:
                if (
                    replay.disbursement_id != disbursement_id
                    or replay.actor_user_id != actor_id
                    or replay.bill_id != bill_id
                    or replay.amount != amount
                ):
                    raise APConflict(
                        "Idempotency key conflicts with prior disbursement application."
                    )
                return replay
            await self._assert_bill_operation_allowed(session, bill)
            await self._assert_operation_allowed(
                session,
                company_id=company_id,
                families=("disbursement", "payment", "accounts_payable_control"),
                source_identities=(disbursement.source_identity,),
                native_identities=(str(disbursement.id),),
            )
            if (
                disbursement.vendor_id != bill.vendor_id
                or disbursement.currency != bill.currency
                or amount <= 0
                or amount > disbursement.available_amount
                or amount > bill.open_amount
            ):
                raise APValidation(
                    "Disbursement cannot cross vendor/currency or over-apply."
                )
            if (
                bill.status not in {"approved", "posted", "partially_paid"}
                or disbursement.status != "recorded"
                or disbursement.branch_id != bill.branch_id
                or disbursement.effective_date < bill.bill_date
            ):
                raise APConflict(
                    "Disbursement requires an effective approved bill in the same branch."
                )
            await self._require_open_period(
                session, company_id, disbursement.effective_date
            )
            disbursement.available_amount -= amount
            bill.open_amount -= amount
            bill.status = "paid" if bill.open_amount == 0 else "partially_paid"
            row = DisbursementApplication(
                company_id=company_id,
                disbursement_id=disbursement_id,
                bill_id=bill_id,
                amount=amount,
                idempotency_key=idempotency_key,
                actor_user_id=actor_id,
            )
            session.add(row)
            await session.flush()
            session.add(
                APSubledgerEntry(
                    company_id=company_id,
                    branch_id=bill.branch_id,
                    vendor_id=bill.vendor_id,
                    currency=bill.currency,
                    entry_type="disbursement",
                    source_id=row.id,
                    effective_date=disbursement.effective_date,
                    amount=-amount,
                    idempotency_key=f"disbursement:{row.id}",
                    evidence_digest=disbursement.evidence_digest,
                    actor_user_id=actor_id,
                )
            )
            self._event(
                session,
                EventType.ACCOUNTS_PAYABLE_DISBURSEMENT_APPLIED,
                row.id,
                company_id,
                actor_id,
                {
                    "disbursement_application_id": str(row.id),
                    "disbursement_id": str(disbursement.id),
                    "bill_id": str(bill.id),
                    "amount": str(amount),
                    "currency": bill.currency,
                },
            )
        return row

    async def reverse_disbursement(
        self,
        session: AsyncSession,
        company_id: UUID,
        disbursement_id: UUID,
        actor_id: UUID,
        reason: str,
        authorized_branch_ids: frozenset[UUID],
    ) -> Disbursement:
        if not reason.strip():
            raise APValidation("Disbursement reversal reason is required.")
        async with session.begin():
            row = await session.scalar(
                select(Disbursement)
                .where(
                    Disbursement.company_id == company_id,
                    Disbursement.id == disbursement_id,
                )
                .with_for_update()
            )
            if row is None:
                raise APNotFound("Disbursement was not found.")
            if row.branch_id not in authorized_branch_ids:
                raise APNotFound("Disbursement was not found.")
            await self._assert_operation_allowed(
                session,
                company_id=company_id,
                families=("disbursement", "payment", "accounts_payable_control"),
                source_identities=(row.source_identity,),
                native_identities=(str(row.id),),
            )
            if row.status != "recorded":
                raise APConflict("Disbursement is already reversed.")
            effective_date = datetime.now(
                await company_zone(session, company_id, APValidation)
            ).date()
            await self._require_open_period(session, company_id, effective_date)
            applications = (
                await session.scalars(
                    select(DisbursementApplication)
                    .where(
                        DisbursementApplication.company_id == company_id,
                        DisbursementApplication.disbursement_id == row.id,
                        DisbursementApplication.status == "applied",
                    )
                    .with_for_update()
                )
            ).all()
            if (
                effective_date < row.effective_date
                or sum((item.amount for item in applications), Decimal(0))
                != row.amount - row.available_amount
            ):
                raise APConflict(
                    "Disbursement reversal does not tie to effective applications."
                )
            for application in applications:
                bill = await self._bill(
                    session,
                    company_id,
                    application.bill_id,
                    lock=True,
                    branch_ids=authorized_branch_ids,
                )
                await self._assert_bill_operation_allowed(session, bill)
                bill.open_amount += application.amount
                bill.status = (
                    "posted" if bill.accounting_status == "posted" else "approved"
                )
                application.status = "reversed"
            applied = row.amount - row.available_amount
            row.status = "reversed"
            row.available_amount = Decimal(0)
            session.add(
                APSubledgerEntry(
                    company_id=company_id,
                    branch_id=row.branch_id,
                    vendor_id=row.vendor_id,
                    currency=row.currency,
                    entry_type="disbursement_reversal",
                    source_id=row.id,
                    effective_date=effective_date,
                    amount=applied,
                    idempotency_key=f"disbursement-reversal:{row.id}",
                    evidence_digest=_digest(reason),
                    actor_user_id=actor_id,
                )
            )
            self._event(
                session,
                EventType.ACCOUNTS_PAYABLE_DISBURSEMENT_REVERSED,
                row.id,
                company_id,
                actor_id,
                {"disbursement_id": str(row.id), "reason_digest": _digest(reason)},
            )
        return row

    async def reverse_bill(
        self,
        session: AsyncSession,
        company_id: UUID,
        bill_id: UUID,
        actor_id: UUID,
        effective_date: date,
        reason: str,
        authorized_branch_ids: frozenset[UUID],
    ) -> VendorBill:
        if not reason.strip():
            raise APValidation("Reversal reason is required.")
        async with session.begin():
            bill = await self._bill(
                session,
                company_id,
                bill_id,
                lock=True,
                branch_ids=authorized_branch_ids,
            )
            await self._assert_bill_operation_allowed(session, bill)
            if (
                bill.status not in {"approved", "posted"}
                or bill.open_amount != bill.total_amount
            ):
                raise APConflict(
                    "Only an unapplied approved/posted bill can be reversed."
                )
            if effective_date < bill.bill_date:
                raise APValidation("Bill reversal cannot precede the bill date.")
            await self._validate_core(
                session, company_id, bill.currency, effective_date
            )
            bill.status = "reversed"
            bill.accounting_status = "reversed"
            bill.open_amount = Decimal(0)
            bill.version += 1
            session.add(
                APSubledgerEntry(
                    company_id=company_id,
                    branch_id=bill.branch_id,
                    vendor_id=bill.vendor_id,
                    currency=bill.currency,
                    entry_type="bill_reversal",
                    source_id=bill.id,
                    effective_date=effective_date,
                    amount=-bill.total_amount,
                    idempotency_key=f"bill-reversal:{bill.id}:{bill.version}",
                    evidence_digest=_digest(reason),
                    actor_user_id=actor_id,
                )
            )
            self._event(
                session,
                EventType.ACCOUNTS_PAYABLE_BILL_REVERSED,
                bill.id,
                company_id,
                actor_id,
                {"bill_id": str(bill.id), "reason_digest": _digest(reason)},
            )
        return bill

    async def record_posting_receipt(
        self, session: AsyncSession, spec: PostingReceiptSpec
    ) -> APPostingReceipt:
        if spec.status == "posted" and (
            spec.journal_id is None or spec.journal_version is None
        ):
            raise APValidation("Posted status requires an Accounting journal receipt.")
        async with session.begin():
            await self._lock_identities(
                session, f"ap:posting-receipt:{spec.company_id}:{spec.source_event_id}"
            )
            existing = await session.scalar(
                select(APPostingReceipt)
                .where(
                    APPostingReceipt.company_id == spec.company_id,
                    APPostingReceipt.source_event_id == spec.source_event_id,
                )
                .with_for_update()
            )
            if existing:
                existing_authority = (
                    existing.source_type,
                    existing.source_id,
                    existing.journal_id,
                    existing.journal_version,
                    existing.mapping_version,
                    existing.status,
                    existing.effective_date,
                    existing.failure_reason,
                )
                requested_authority = (
                    spec.source_type,
                    spec.source_id,
                    spec.journal_id,
                    spec.journal_version,
                    spec.mapping_version,
                    spec.status,
                    spec.effective_date,
                    spec.failure_reason,
                )
                if _digest(existing_authority) != _digest(requested_authority):
                    raise APConflict("Contradictory Accounting posting receipt.")
                return existing
            receipt = APPostingReceipt(**spec.__dict__)
            session.add(receipt)
            await session.flush()
            if spec.source_type == "bill":
                bill = await self._bill(
                    session, spec.company_id, spec.source_id, lock=True
                )
                bill.accounting_status = (
                    "posted" if spec.status == "posted" else "reconciliation_required"
                )
                if spec.status == "posted" and bill.status == "approved":
                    bill.status = "posted"
        return receipt

    async def aging(
        self,
        session: AsyncSession,
        company_id: UUID,
        as_of: date,
        branch_ids: frozenset[UUID],
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, object]:
        self._validate_page(limit, offset)
        zone = await company_zone(session, company_id, APValidation)
        items, page_issues = await self.payables_as_of(
            session,
            company_id,
            as_of,
            branch_ids,
            current_date=datetime.now(zone).date(),
            zone=zone,
        )
        total = len(items)
        page = items[offset : offset + limit]
        next_offset = offset + limit if offset + limit < total else None
        return {
            "as_of": as_of,
            "items": page,
            "total": total,
            "limit": limit,
            "offset": offset,
            "next_offset": next_offset,
            "completeness": "partial" if page_issues else "complete",
            "issues": sorted(page_issues),
        }

    async def payables_as_of(
        self,
        session: AsyncSession,
        company_id: UUID,
        as_of: date,
        branch_ids: frozenset[UUID],
        *,
        current_date: date,
        zone: ZoneInfo,
    ) -> tuple[list[dict[str, object]], set[str]]:
        """Return the complete reconstruction before any operator pagination."""
        bills = tuple(
            await session.scalars(
                select(VendorBill)
                .where(
                    VendorBill.company_id == company_id,
                    VendorBill.branch_id.in_(branch_ids),
                    VendorBill.bill_date <= as_of,
                    VendorBill.status.in_(
                        {
                            "approved",
                            "posted",
                            "partially_paid",
                            "paid",
                            "credited",
                            "reversed",
                        }
                    ),
                )
                .order_by(VendorBill.due_date, VendorBill.bill_number, VendorBill.id)
            )
        )
        bill_ids = {bill.id for bill in bills}
        entries = tuple(
            (
                await session.scalars(
                    select(APSubledgerEntry).where(
                        APSubledgerEntry.company_id == company_id,
                        APSubledgerEntry.effective_date <= as_of,
                        or_(
                            APSubledgerEntry.branch_id.in_(branch_ids),
                            APSubledgerEntry.branch_id.is_(None),
                        ),
                        APSubledgerEntry.entry_type.in_(
                            {
                                "bill",
                                "bill_reversal",
                                "credit_application",
                                "credit_unapplication",
                                "disbursement",
                                "disbursement_reversal",
                                "correction",
                            }
                        ),
                    )
                )
            ).all()
        )
        credit_apps = tuple(
            (
                await session.scalars(
                    select(CreditApplication).where(
                        CreditApplication.company_id == company_id,
                        CreditApplication.bill_id.in_(bill_ids),
                    )
                )
            ).all()
        )
        disbursement_apps = tuple(
            (
                await session.scalars(
                    select(DisbursementApplication).where(
                        DisbursementApplication.company_id == company_id,
                        DisbursementApplication.bill_id.in_(bill_ids),
                    )
                )
            ).all()
        )

        # Resolve each application to its bill before iterating. A payment may
        # cover several bills, and one bill's correction cannot affect its peers.
        credits: dict[UUID, list[AgingApplicationFact]] = defaultdict(list)
        payments: dict[UUID, list[AgingApplicationFact]] = defaultdict(list)
        targets: dict[UUID, set[UUID]] = defaultdict(set)
        for credit in credit_apps:
            credits[credit.bill_id].append(
                AgingApplicationFact(
                    id=credit.id,
                    bill_id=credit.bill_id,
                    amount=credit.amount,
                    occurred_date=credit.occurred_at.astimezone(zone).date(),
                )
            )
            targets[credit.id].add(credit.bill_id)
        # The disbursement's business date controls aging. Its application
        # can be recorded later and a single reversal covers all its bills.
        totals: dict[UUID, Decimal] = defaultdict(Decimal)
        for payment in disbursement_apps:
            totals[payment.disbursement_id] += payment.amount
        sources = (
            {
                row.id: row
                for row in await session.scalars(
                    select(Disbursement).where(
                        Disbursement.company_id == company_id,
                        Disbursement.branch_id.in_(branch_ids),
                        Disbursement.id.in_(totals.keys()),
                    )
                )
            }
            if totals
            else {}
        )
        by_id = {bill.id: bill for bill in bills}
        page_issues: set[str] = set()
        for payment in disbursement_apps:
            source = sources.get(payment.disbursement_id)
            target = by_id[payment.bill_id]
            if source is None:
                page_issues.add("disbursement_source_unavailable")
                continue
            if source.effective_date <= as_of and (
                source.vendor_id != target.vendor_id
                or source.branch_id != target.branch_id
                or source.currency != target.currency
                or totals[source.id] > source.amount
            ):
                page_issues.add("disbursement_scope_or_amount_conflict")
            payments[payment.bill_id].append(
                AgingApplicationFact(
                    id=payment.id,
                    bill_id=payment.bill_id,
                    amount=payment.amount,
                    occurred_date=source.effective_date,
                    disbursement_id=payment.disbursement_id,
                    disbursement_total_applied=totals[source.id],
                )
            )
            targets[payment.id].add(payment.bill_id)
            targets[payment.disbursement_id].add(payment.bill_id)

        items: list[dict[str, object]] = []
        entries_by_bill: dict[UUID, list[AgingEntryFact]] = defaultdict(list)
        for entry in entries:
            if entry.entry_type in {"bill", "bill_reversal", "correction"}:
                if entry.source_id not in bill_ids:
                    if entry.branch_id in branch_ids:
                        page_issues.add("unallocated_bill_evidence")
                    continue
                related = {entry.source_id}
            else:
                related = targets.get(entry.source_id, set())
                if (
                    not related
                    and entry.branch_id in branch_ids
                    and (
                        entry.amount != 0
                        or entry.entry_type
                        in {
                            "credit_application",
                            "credit_unapplication",
                            "disbursement",
                        }
                    )
                ):
                    page_issues.add("unallocated_application_evidence")
            fact = AgingEntryFact(
                entry_type=entry.entry_type,
                source_id=entry.source_id,
                effective_date=entry.effective_date,
                amount=entry.amount,
                vendor_id=entry.vendor_id,
                branch_id=entry.branch_id,
                currency=entry.currency,
            )
            for target in related:
                entries_by_bill[target].append(fact)

        for bill in bills:
            balance = reconstruct_bill_open_amount(
                bill=AgingBillFact(
                    id=bill.id,
                    total_amount=bill.total_amount,
                    current_open_amount=bill.open_amount,
                ),
                entries=entries_for_bill_scope(
                    tuple(entries_by_bill[bill.id]),
                    vendor_id=bill.vendor_id,
                    branch_id=bill.branch_id,
                    currency=bill.currency,
                ),
                credit_applications=tuple(credits[bill.id]),
                disbursement_applications=tuple(payments[bill.id]),
                as_of=as_of,
                current_date=current_date,
            )
            # A zero balance with complete evidence is not an open item.  Held or
            # unavailable evidence remains visible instead of being reported as zero.
            if balance.open_amount == 0 and balance.evidence_status == "complete":
                continue
            page_issues.update(balance.evidence_issues)
            items.append(
                {
                    "vendor_id": bill.vendor_id,
                    "bill_id": bill.id,
                    "bill_number": bill.bill_number,
                    "bill_date": bill.bill_date,
                    "due_date": bill.due_date,
                    "original_amount": bill.total_amount,
                    "open_amount": balance.open_amount,
                    "currency": bill.currency,
                    "days_past_due": max(0, (as_of - bill.due_date).days),
                    "status": bill.status,
                    "evidence_status": balance.evidence_status,
                    "evidence_issues": list(balance.evidence_issues),
                }
            )
        return items, page_issues

    async def _transition(
        self,
        session: AsyncSession,
        company_id: UUID,
        bill_id: UUID,
        actor_id: UUID,
        expected_version: int,
        expected: str,
        target: str,
        authorized_branch_ids: frozenset[UUID],
    ) -> VendorBill:
        async with session.begin():
            bill = await self._bill(
                session,
                company_id,
                bill_id,
                lock=True,
                branch_ids=authorized_branch_ids,
            )
            await self._assert_bill_operation_allowed(session, bill)
            if bill.status != expected or bill.version != expected_version:
                raise APConflict("Bill state or version changed.")
            bill.status = target
            bill.version += 1
            bill.updated_at = datetime.now(timezone.utc)
            self._audit(
                session,
                f"accounts_payable.bill_{target}",
                "ap_bill",
                bill.id,
                company_id,
                actor_id,
            )
        return bill

    @staticmethod
    async def _require_open_period(
        session: AsyncSession, company_id: UUID, effective_date: date
    ) -> None:
        # A concurrent close takes an exclusive row lock. Keep shared access
        # until the subledger entry commits and reject ambiguous coverage.
        statuses = tuple(
            await session.scalars(
                select(AccountingPeriod.status)
                .where(
                    AccountingPeriod.company_id == company_id,
                    AccountingPeriod.start_date <= effective_date,
                    AccountingPeriod.end_date >= effective_date,
                )
                .with_for_update(read=True)
            )
        )
        if len(statuses) != 1 or statuses[0] not in {"open", "reopened"}:
            raise APValidation("Accounting effective date must be in an open period.")

    async def _validate_core(
        self,
        session: AsyncSession,
        company_id: UUID,
        currency: str,
        effective_date: date,
    ) -> None:
        chart = await session.scalar(
            select(ChartVersion).where(
                ChartVersion.company_id == company_id, ChartVersion.is_active.is_(True)
            )
        )
        if chart is None or chart.currency != currency.upper():
            raise APValidation(
                "Active Accounting Core functional currency is required."
            )
        await self._require_open_period(session, company_id, effective_date)
        control = await session.scalar(
            select(ControlAccountAssignment).where(
                ControlAccountAssignment.company_id == company_id,
                ControlAccountAssignment.control_role == "accounts_payable",
                ControlAccountAssignment.effective_from <= effective_date,
                (
                    ControlAccountAssignment.effective_to.is_(None)
                    | (ControlAccountAssignment.effective_to >= effective_date)
                ),
            )
        )
        if control is None:
            raise APValidation("An effective AP control assignment is required.")

    async def _mapping(
        self,
        session: AsyncSession,
        company_id: UUID,
        mapping_id: UUID,
        effective_date: date,
    ) -> APAccountMapping:
        mapping = await session.scalar(
            select(APAccountMapping)
            .join(Account, Account.id == APAccountMapping.account_id)
            .where(
                APAccountMapping.company_id == company_id,
                APAccountMapping.id == mapping_id,
                APAccountMapping.effective_from <= effective_date,
                (
                    APAccountMapping.effective_to.is_(None)
                    | (APAccountMapping.effective_to >= effective_date)
                ),
                Account.company_id == company_id,
                Account.status == "active",
            )
        )
        if mapping is None:
            raise APValidation(
                "An active, effective, same-Company account mapping is required."
            )
        return mapping

    async def _vendor(
        self,
        session: AsyncSession,
        company_id: UUID,
        vendor_id: UUID,
        lock: bool = False,
    ) -> AccountingVendor:
        query = select(AccountingVendor).where(
            AccountingVendor.company_id == company_id, AccountingVendor.id == vendor_id
        )
        vendor = await session.scalar(query.with_for_update() if lock else query)
        if vendor is None:
            raise APNotFound("Accounting vendor was not found.")
        return vendor

    async def _bill(
        self,
        session: AsyncSession,
        company_id: UUID,
        bill_id: UUID,
        lock: bool = False,
        branch_ids: frozenset[UUID] | None = None,
    ) -> VendorBill:
        query = select(VendorBill).where(
            VendorBill.company_id == company_id, VendorBill.id == bill_id
        )
        if branch_ids is not None:
            query = query.where(VendorBill.branch_id.in_(branch_ids))
        bill = await session.scalar(query.with_for_update() if lock else query)
        if bill is None:
            raise APNotFound("Vendor bill was not found.")
        return bill

    async def _assert_bill_operation_allowed(
        self, session: AsyncSession, bill: VendorBill
    ) -> None:
        await self._assert_operation_allowed(
            session,
            company_id=bill.company_id,
            families=("bill", "accounts_payable_control"),
            source_identities=(bill.source_identity,),
            native_identities=(str(bill.id), bill.bill_number),
        )

    @staticmethod
    async def _assert_operation_allowed(
        session: AsyncSession,
        *,
        company_id: UUID,
        families: tuple[str, ...],
        source_identities: tuple[str, ...] = (),
        native_identities: tuple[str, ...] = (),
    ) -> None:
        hold = await active_operational_hold(
            session,
            company_id=company_id,
            families=families,
            source_identities=source_identities,
            native_identities=native_identities,
        )
        if hold is not None:
            raise APConflict(
                "A/P mutation is held by an active governed accounting exception."
            )

    async def _lock_identities(self, session: AsyncSession, *identities: str) -> None:
        for identity in sorted(identities):
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"),
                {"identity": identity},
            )

    def _event(
        self,
        session: AsyncSession,
        event_type: EventType,
        aggregate_id: UUID,
        company_id: UUID,
        actor_id: UUID,
        payload: dict[str, object],
    ):
        return BusinessEventService.stage(
            session,
            BusinessEventCreate(
                event_type=event_type,
                entity_type="accounts_payable",
                entity_id=aggregate_id,
                company_id=company_id,
                user_id=actor_id,
                payload=payload,
            ),
        )

    def _audit(
        self,
        session: AsyncSession,
        action: str,
        resource_type: str,
        resource_id: UUID,
        company_id: UUID,
        actor_id: UUID,
    ) -> None:
        session.add(
            AuditRecord(
                id=uuid4(),
                action=action,
                outcome="success",
                actor_user_id=actor_id,
                company_id=company_id,
                resource_type=resource_type,
                resource_id=resource_id,
                correlation_id=uuid4(),
                details={},
                occurred_at=datetime.now(timezone.utc),
            )
        )


accounts_payable_service = AccountsPayableService()
