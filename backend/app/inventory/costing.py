from collections import defaultdict
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.inventory.models import InventoryQuantity
from app.inventory.schemas import (
    MaterialCostEvidenceResponse,
    MaterialCostReadinessResponse,
    MaterialValuationReadinessResponse,
)
from app.platform.permissions.authorization import AuthorizationContext
from app.purchasing.models import (
    OperationalVendor,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderReceipt,
    PurchaseOrderReceiptLine,
    SupplyChainPolicy,
)


class MaterialCostingService:
    async def readiness(
        self,
        session: AsyncSession,
        *,
        context: AuthorizationContext,
    ) -> MaterialCostReadinessResponse:
        branches = tuple(context.authorized_branch_ids)
        receipt_rows = (
            (
                await session.execute(
                    select(
                        PurchaseOrderLine.inventory_item_id,
                        PurchaseOrderReceipt.vendor_id,
                        OperationalVendor.display_name,
                        PurchaseOrder.id,
                        PurchaseOrderLine.id,
                        PurchaseOrderReceipt.id,
                        PurchaseOrderReceiptLine.id,
                        PurchaseOrderReceipt.received_at,
                        PurchaseOrderReceipt.effective_date,
                        PurchaseOrderReceiptLine.accepted_quantity,
                        PurchaseOrderReceiptLine.unit_snapshot,
                        PurchaseOrderReceiptLine.unit_cost_snapshot,
                        PurchaseOrderReceiptLine.currency_snapshot,
                        PurchaseOrderReceipt.source_reference,
                    )
                    .join(
                        PurchaseOrderReceiptLine,
                        PurchaseOrderReceiptLine.purchase_order_line_id
                        == PurchaseOrderLine.id,
                    )
                    .join(
                        PurchaseOrderReceipt,
                        PurchaseOrderReceipt.id == PurchaseOrderReceiptLine.receipt_id,
                    )
                    .join(
                        PurchaseOrder,
                        PurchaseOrder.id == PurchaseOrderLine.purchase_order_id,
                    )
                    .join(
                        OperationalVendor,
                        OperationalVendor.id == PurchaseOrderReceipt.vendor_id,
                    )
                    .where(
                        PurchaseOrderLine.company_id == context.company.id,
                        PurchaseOrder.company_id == context.company.id,
                        PurchaseOrderReceipt.company_id == context.company.id,
                        PurchaseOrderReceiptLine.company_id == context.company.id,
                        OperationalVendor.company_id == context.company.id,
                        PurchaseOrderReceipt.branch_id.in_(branches),
                        PurchaseOrderLine.inventory_item_id.is_not(None),
                        PurchaseOrderReceiptLine.accepted_quantity > 0,
                        PurchaseOrderReceiptLine.unit_cost_snapshot.is_not(None),
                        PurchaseOrderReceiptLine.currency_snapshot.is_not(None),
                    )
                    .order_by(
                        PurchaseOrderReceipt.received_at.desc(),
                        PurchaseOrderReceiptLine.id,
                    )
                )
            ).all()
            if branches
            else []
        )
        evidence = tuple(
            MaterialCostEvidenceResponse(
                inventory_item_id=row[0],
                vendor_id=row[1],
                vendor_name=row[2],
                purchase_order_id=row[3],
                purchase_order_line_id=row[4],
                receipt_id=row[5],
                receipt_line_id=row[6],
                received_at=row[7],
                effective_date=row[8],
                accepted_quantity=row[9],
                unit=row[10],
                unit_cost=row[11],
                currency=row[12],
                source_reference=row[13],
            )
            for row in receipt_rows
        )
        costs_by_item: dict[UUID, list[MaterialCostEvidenceResponse]] = defaultdict(
            list
        )
        for row in evidence:
            costs_by_item[row.inventory_item_id].append(row)
        quantity_rows = (
            (
                await session.execute(
                    select(
                        InventoryQuantity.item_id,
                        InventoryQuantity.branch_id,
                        InventoryQuantity.on_hand,
                    ).where(
                        InventoryQuantity.company_id == context.company.id,
                        InventoryQuantity.branch_id.in_(branches),
                    )
                )
            ).all()
            if branches
            else []
        )
        on_hand_by_item: dict[UUID, Decimal] = defaultdict(Decimal)
        item_branches: dict[UUID, set[UUID]] = defaultdict(set)
        for item_id, branch_id, quantity in quantity_rows:
            on_hand_by_item[item_id] += Decimal(quantity)
            if Decimal(quantity) != 0:
                item_branches[item_id].add(branch_id)
        policy_rows = (
            (
                await session.scalars(
                    select(SupplyChainPolicy).where(
                        SupplyChainPolicy.company_id == context.company.id,
                        SupplyChainPolicy.branch_id.in_(branches),
                        SupplyChainPolicy.policy_type == "valuation",
                        SupplyChainPolicy.status == "active",
                    )
                )
            ).all()
            if branches
            else []
        )
        valuation_method_by_branch = {
            row.branch_id: (
                row.configuration.get("method")
                if isinstance(row.configuration.get("method"), str)
                else None
            )
            for row in policy_rows
        }
        item_ids = set(on_hand_by_item) | set(costs_by_item)
        readiness: list[MaterialValuationReadinessResponse] = []
        for item_id in sorted(item_ids, key=str):
            costs = costs_by_item[item_id]
            currencies = tuple(sorted({row.currency for row in costs}))
            blockers: list[str] = []
            if on_hand_by_item[item_id] > 0 and not costs:
                blockers.append("UNVALUED_STOCK")
            if len(currencies) > 1:
                blockers.append("CURRENCY_MISMATCH")
            methods = {
                valuation_method_by_branch.get(branch_id)
                for branch_id in item_branches[item_id]
            }
            if on_hand_by_item[item_id] > 0 and (not methods or None in methods):
                blockers.append("VALUATION_METHOD_POLICY_REQUIRED")
            supported_method = (
                next(iter(methods))
                if len(methods) == 1 and None not in methods
                else None
            )
            if supported_method not in {None, "weighted_average"}:
                blockers.append("VALUATION_METHOD_NOT_SUPPORTED")
            valuation_unit_cost: Decimal | None = None
            inventory_value: Decimal | None = None
            valuation_currency = currencies[0] if len(currencies) == 1 else None
            if not blockers and supported_method == "weighted_average":
                total_quantity = sum(
                    (row.accepted_quantity for row in costs), Decimal(0)
                )
                if total_quantity > 0:
                    valuation_unit_cost = (
                        sum(
                            (row.accepted_quantity * row.unit_cost for row in costs),
                            Decimal(0),
                        )
                        / total_quantity
                    ).quantize(Decimal("0.0001"))
                    inventory_value = (
                        on_hand_by_item[item_id] * valuation_unit_cost
                    ).quantize(Decimal("0.01"))
            readiness.append(
                MaterialValuationReadinessResponse(
                    inventory_item_id=item_id,
                    on_hand_quantity=on_hand_by_item[item_id],
                    actual_receipt_cost_available=bool(costs),
                    currencies=currencies,
                    readiness_state="READY"
                    if not blockers
                    else "POLICY_OR_SOURCE_REQUIRED",
                    blockers=tuple(blockers),
                    valuation_method=supported_method,
                    valuation_unit_cost=valuation_unit_cost,
                    valuation_currency=valuation_currency,
                    inventory_value=inventory_value,
                )
            )
        return MaterialCostReadinessResponse(
            evidence=evidence, readiness=tuple(readiness)
        )


material_costing_service = MaterialCostingService()
