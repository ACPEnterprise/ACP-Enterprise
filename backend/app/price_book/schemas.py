from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)


class PriceBookSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class CategoryCreate(PriceBookSchema):
    code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    parent_id: UUID | None = None
    position: int | None = Field(default=None, ge=1)

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        return value.strip().upper()


class CategoryUpdate(CategoryCreate):
    expected_version: int = Field(ge=1)
    status: str = Field(pattern=r"^(draft|active|archived)$")


class TaxClassificationCreate(PriceBookSchema):
    code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    taxable: bool

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        return value.strip().upper()


class ServiceItemCreate(PriceBookSchema):
    branch_id: UUID | None = None
    category_id: UUID
    code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=240)
    customer_description: str = Field(min_length=1, max_length=4000)
    internal_description: str | None = Field(default=None, max_length=4000)
    item_type: str = Field(default="service", pattern=r"^(service|material|equipment)$")
    pricing_method: str = Field(default="flat_rate", pattern=r"^(flat_rate|custom)$")
    unit_of_measure: str = Field(default="each", min_length=1, max_length=40)
    image_reference: str | None = Field(default=None, max_length=1000)

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("unit_of_measure")
    @classmethod
    def normalize_unit(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("image_reference")
    @classmethod
    def validate_image_reference(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        normalized = value.strip()
        if not normalized.startswith("/") or normalized.startswith("//"):
            raise ValueError("Image reference must be a same-origin absolute path.")
        return normalized


class ServiceItemUpdate(ServiceItemCreate):
    expected_version: int = Field(ge=1)
    status: str = Field(pattern=r"^(draft|active|inactive|archived)$")


class ComponentCreate(PriceBookSchema):
    component_type: str = Field(pattern=r"^(labor|material|other_direct)$")
    code: str | None = Field(default=None, max_length=100)
    label: str = Field(min_length=1, max_length=240)
    quantity: Decimal = Field(gt=0)
    unit_cost: Decimal | None = Field(default=None, ge=0)


class PriceVersionCreate(PriceBookSchema):
    branch_id: UUID | None = None
    tax_classification_id: UUID
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    unit_price: Decimal = Field(ge=0)
    effective_at: datetime
    expires_at: datetime | None = None
    components: tuple[ComponentCreate, ...] = ()


class ActivationRequest(PriceBookSchema):
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)


class ActivationReviewDecision(PriceBookSchema):
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)
    idempotency_key: str = Field(min_length=8, max_length=160)


class ActivationReadinessItem(PriceBookSchema):
    price_version_id: UUID
    draft_version: int
    candidate_identity: str
    service_code: str
    price_approved: bool
    tax_approved: bool
    effective_date_approved: bool
    activation_authorized: bool
    material_mapping_required: bool
    source_conflict: bool
    activation_ready: bool
    remaining_blockers: tuple[str, ...]
    rationale: dict[str, str]


class LifecycleRequest(PriceBookSchema):
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)


class PriceVersionUpdate(PriceBookSchema):
    expected_version: int = Field(ge=1)
    tax_classification_id: UUID
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    unit_price: Decimal = Field(ge=0)
    effective_at: datetime
    expires_at: datetime | None = None
    components: tuple[ComponentCreate, ...] = ()


class SnapshotRequest(PriceBookSchema):
    branch_id: UUID
    quantity: Decimal = Field(gt=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    effective_at: datetime
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")
    option_group_id: UUID | None = None
    option_id: UUID | None = None
    custom_unit_price: Decimal | None = Field(default=None, ge=0)
    custom_price_reason: str | None = Field(default=None, min_length=3, max_length=500)
    historical: bool = False

    @model_validator(mode="after")
    def require_complete_custom_price_authority(self) -> "SnapshotRequest":
        if (self.custom_unit_price is None) != (self.custom_price_reason is None):
            raise ValueError(
                "Custom unit price and its authorization reason must be supplied together."
            )
        if self.custom_price_reason is not None:
            normalized_reason = self.custom_price_reason.strip()
            if len(normalized_reason) < 3:
                raise ValueError("Custom price authorization reason is too short.")
            self.custom_price_reason = normalized_reason
        return self


class CustomEstimateSnapshotRequest(PriceBookSchema):
    branch_id: UUID
    title: str = Field(min_length=1, max_length=240)
    description: str = Field(min_length=1, max_length=4000)
    quantity: Decimal = Field(gt=0)
    unit_price: Decimal = Field(ge=0)
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    effective_at: datetime
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")
    pricing_method: str = Field(default="enter", pattern=r"^(enter|calculate)$")
    material_cost_total: Decimal = Field(default=Decimal(0), ge=0)
    material_markup_percent: Decimal = Field(default=Decimal(0), ge=0)
    material_markup_method: str = Field(default="fixed_percentage", pattern=r"^(fixed_percentage|tiered_cost)$")
    material_markup_tiers: list[dict[str, Decimal | None]] = Field(default_factory=list, max_length=50)
    material_key: str | None = Field(default=None, max_length=160)
    material_category: str | None = Field(default=None, max_length=160)
    material_specific_markup_percent: Decimal | None = Field(default=None, ge=0)
    material_category_markup_percent: Decimal | None = Field(default=None, ge=0)
    minimum_material_selling_price: Decimal | None = Field(default=None, ge=0)
    estimated_labor_hours: Decimal = Field(default=Decimal(0), ge=0)
    labor_recovery_rate: Decimal = Field(default=Decimal(0), ge=0)
    other_direct_cost: Decimal = Field(default=Decimal(0), ge=0)
    minimum_service_charge: Decimal = Field(default=Decimal(0), ge=0)
    rounding_method: str = Field(default="nearest_cent", pattern="^(nearest_cent|nearest_dollar|nearest_five_dollars)$")
    pricing_policy_reference: str | None = Field(default=None, max_length=160)


class OptionGroupCreate(PriceBookSchema):
    code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    minimum_selections: int = Field(default=0, ge=0)
    maximum_selections: int = Field(default=1, ge=1)

    @field_validator("maximum_selections")
    @classmethod
    def validate_bounds(cls, value: int, info) -> int:
        minimum = info.data.get("minimum_selections", 0)
        if value < minimum:
            raise ValueError("Maximum selections must be at least minimum selections.")
        return value

    @field_validator("code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        return value.strip().upper()


class OptionCreate(PriceBookSchema):
    service_item_id: UUID
    label: str = Field(min_length=1, max_length=160)
    position: int = Field(ge=1)


class ReviewBatchCreate(PriceBookSchema):
    configuration_version: str = Field(min_length=1, max_length=120)
    review_type: str = Field(
        pattern=r"^(commercial_content|candidate_prices|tax_classification|membership|source_conflict)$"
    )
    selector: dict[str, object]
    service_codes: tuple[str, ...] = Field(min_length=1, max_length=500)
    exclusions: tuple[str, ...] = Field(default=(), max_length=500)
    candidate_set_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


class ReviewBatchDecision(PriceBookSchema):
    expected_version: int = Field(ge=1)
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: str = Field(pattern=r"^(approved|returned|excluded)$")
    reason: str = Field(min_length=1, max_length=500)


class ReviewBatchItem(PriceBookSchema):
    id: UUID
    company_id: UUID
    configuration_version: str
    review_type: str
    selector: dict[str, object]
    service_codes: list[str]
    exclusions: list[str]
    candidate_set_digest: str
    status: str
    decision_reason: str | None
    idempotency_key: str
    version: int
    created_by_user_id: UUID
    decided_by_user_id: UUID | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AdjustmentProposalCreate(PriceBookSchema):
    source_price_book_version: str = Field(min_length=1, max_length=120)
    recommendation_identity: str = Field(min_length=1, max_length=160)
    economics_evidence_version: str | None = Field(default=None, max_length=160)
    model_version: str | None = Field(default=None, max_length=160)
    affected_service_codes: tuple[str, ...] = Field(min_length=1, max_length=500)
    owner_exclusions: tuple[str, ...] = Field(default=(), max_length=500)
    transformation_kind: str = Field(
        pattern=r"^(percentage|fixed_amount|markup_policy)$"
    )
    transformation: dict[str, object]
    impacts: tuple[dict[str, object], ...] = Field(min_length=1, max_length=500)
    limitations: tuple[str, ...] = Field(default=(), max_length=100)
    effective_at: datetime
    proposal_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class AdjustmentProposalDecision(PriceBookSchema):
    expected_version: int = Field(ge=1)
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: str = Field(pattern=r"^(approved|returned|rejected)$")
    reason: str = Field(min_length=1, max_length=500)


class AdjustmentProposalItem(PriceBookSchema):
    id: UUID
    company_id: UUID
    source_price_book_version: str
    recommendation_identity: str
    economics_evidence_version: str | None
    model_version: str | None
    affected_service_codes: list[str]
    owner_exclusions: list[str]
    transformation_kind: str
    transformation: dict[str, object]
    impacts: list[dict[str, object]]
    limitations: list[str]
    effective_at: datetime
    proposal_digest: str
    status: str
    version: int
    created_by_user_id: UUID
    approved_by_user_id: UUID | None
    approved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CategoryItem(PriceBookSchema):
    id: UUID
    company_id: UUID
    parent_id: UUID | None
    code: str
    name: str
    description: str | None
    position: int | None
    status: str
    version: int


class TaxClassificationItem(PriceBookSchema):
    id: UUID
    company_id: UUID
    code: str
    name: str
    taxable: bool
    status: str
    version: int


class ServiceItem(PriceBookSchema):
    id: UUID
    company_id: UUID
    branch_id: UUID | None
    category_id: UUID
    code: str
    name: str
    customer_description: str
    internal_description: str | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    item_type: str
    pricing_method: str
    unit_of_measure: str
    image_reference: str | None
    status: str
    current_version_id: UUID | None
    version: int


class ComponentItem(PriceBookSchema):
    id: UUID
    component_type: str
    code: str | None
    label: str
    quantity: Decimal
    unit_cost: Decimal | None = None
    extended_cost: Decimal | None = None
    position: int

    @model_serializer(mode="wrap")
    def serialize_without_restricted_nulls(self, handler):
        data = handler(self)
        if self.unit_cost is None:
            data.pop("unit_cost", None)
            data.pop("extended_cost", None)
        return data


class PriceVersionItem(PriceBookSchema):
    id: UUID
    company_id: UUID
    service_item_id: UUID
    branch_id: UUID | None
    tax_classification_id: UUID
    revision: int
    currency: str
    unit_price: Decimal
    effective_at: datetime
    expires_at: datetime | None
    status: str
    rounding_mode: str
    version: int
    components: tuple[ComponentItem, ...] = ()
    cost_readiness: str = "INSUFFICIENT_COST_EVIDENCE"
    expected_direct_cost: Decimal | None = None
    expected_direct_contribution: Decimal | None = None
    gross_margin_percent: Decimal | None = None


class SnapshotItem(PriceBookSchema):
    id: UUID
    company_id: UUID
    branch_id: UUID
    service_item_id: UUID
    price_version_id: UUID
    quantity: Decimal
    unit_price: Decimal
    extended_amount: Decimal
    currency: str
    effective_at: datetime
    snapshot_data: dict[str, object]
    digest: str
    idempotency_key: str
    created_at: datetime


class AuditItem(PriceBookSchema):
    id: UUID
    company_id: UUID
    entity_type: str
    entity_id: UUID
    action: str
    actor_user_id: UUID
    prior_state: dict[str, object] | None
    new_state: dict[str, object]
    reason: str
    version: int
    occurred_at: datetime


class OptionGroupItem(PriceBookSchema):
    id: UUID
    company_id: UUID
    code: str
    name: str
    status: str
    minimum_selections: int
    maximum_selections: int


class OptionItem(PriceBookSchema):
    id: UUID
    company_id: UUID
    option_group_id: UUID
    service_item_id: UUID
    label: str
    position: int


class CatalogPage(PriceBookSchema):
    categories: tuple[CategoryItem, ...]
    tax_classifications: tuple[TaxClassificationItem, ...]
    service_items: tuple[ServiceItem, ...]
    versions: tuple[PriceVersionItem, ...]
    option_groups: tuple[OptionGroupItem, ...]
    options: tuple[OptionItem, ...]
    total_service_items: int = 0
    limit: int = 100
    offset: int = 0
    costs_visible: bool = False


class CandidateReviewItem(PriceBookSchema):
    candidate_identity: str
    native_service_item_id: UUID | None
    service_code: str
    name: str
    customer_description: str
    category: str
    admission_status: str
    review_flags: list[str]
    activation_blockers: list[str]
    candidate_prices: dict[str, str | None]
    price_derivation: str
    labor_hours: str | None
    material_cost_evidence: str | None
    source_sheet: str
    source_row: int
    source_digest: str
    evidence_digest: str
    tax_decision_group: str
    conflict_reason: str | None


class CandidateReviewPage(PriceBookSchema):
    items: list[CandidateReviewItem]
    counts: dict[str, int]
    total: int
    limit: int
    offset: int
    costs_visible: bool


class MaterialCandidateReviewItem(PriceBookSchema):
    candidate_identity: str
    source_name: str | None
    description: str | None
    category_hierarchy: list[str]
    vendor_sku: str | None
    unit: str | None
    cost_evidence: dict[str, object] | None
    standard_cost_evidence: dict[str, object] | None
    customer_price: str | None
    taxable_source_value: bool | None
    admission_status: str
    review_flags: list[str]
    activation_blockers: list[str]
    source_sheet: str
    source_row: int
    source_digest: str
    evidence_digest: str


class MaterialCandidateReviewPage(PriceBookSchema):
    items: list[MaterialCandidateReviewItem]
    counts: dict[str, int]
    total: int
    limit: int
    offset: int
    costs_visible: bool


class SpreadsheetImportRequest(PriceBookSchema):
    csv_text: str = Field(min_length=1, max_length=5_000_000)
    mode: str = Field(pattern=r"^(preview|apply)$")
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


class SpreadsheetImportIssue(PriceBookSchema):
    row: int
    field: str
    message: str


class SpreadsheetImportResult(PriceBookSchema):
    mode: str
    valid: bool
    payload_digest: str
    row_count: int
    create_categories: int
    create_items: int
    create_price_versions: int
    replayed: bool
    issues: tuple[SpreadsheetImportIssue, ...]


class BulkMaterializeRequest(PriceBookSchema):
    expected_version: int = Field(ge=1)
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{8,128}$")


class BulkMaterializeItem(PriceBookSchema):
    proposal_id: UUID
    proposal_digest: str
    created_version_ids: tuple[UUID, ...]
    created_count: int
    replayed: bool
