import { apiClient } from "./client";
import type {
  PriceBookCatalog,
  PriceBookCandidateReviewPage,
  PriceBookMaterialCandidateReviewPage,
  PriceBookSpreadsheetImportResult,
  PriceBookActivationReadiness,
  PriceBookAuditItem,
  PriceBookAdjustmentProposal,
  PriceBookBulkMaterialization,
  PriceBookCategory,
  PriceBookOption,
  PriceBookOptionGroup,
  PriceBookReviewBatch,
  PriceBookServiceItem,
  PriceBookSnapshot,
  PriceBookVersion,
  TaxClassification,
} from "../types/priceBook";

const path = "/api/v1/price-book";
export async function getPriceBook(
  branchId?: string,
  filters: {
    search?: string;
    categoryId?: string;
    itemStatus?: string;
    itemType?: "service" | "material" | "equipment";
    limit?: number;
    offset?: number;
    sellableOnly?: boolean;
  } = {},
): Promise<PriceBookCatalog> {
  return (
    await apiClient.get<PriceBookCatalog>(path, {
      params: {
        ...(branchId ? { branch_id: branchId } : {}),
        ...(filters.search ? { search: filters.search } : {}),
        ...(filters.categoryId ? { category_id: filters.categoryId } : {}),
        ...(filters.itemStatus ? { item_status: filters.itemStatus } : {}),
        ...(filters.itemType ? { item_type: filters.itemType } : {}),
        limit: filters.limit ?? 500,
        offset: filters.offset ?? 0,
        ...(filters.sellableOnly ? { sellable_only: true } : {}),
      },
    })
  ).data;
}
export async function getActivationReadiness(versionId: string): Promise<PriceBookActivationReadiness> {
  return (await apiClient.get<PriceBookActivationReadiness>(`${path}/versions/${versionId}/activation-readiness`)).data;
}
export async function recordActivationReview(
  versionId: string,
  decision: "price" | "tax" | "effective-date" | "activation-authorization",
  expectedVersion: number,
  reason: string,
): Promise<PriceBookActivationReadiness> {
  return (await apiClient.post<PriceBookActivationReadiness>(`${path}/versions/${versionId}/review/${decision}`, {
    expected_version: expectedVersion,
    reason,
    idempotency_key: crypto.randomUUID(),
  })).data;
}
export async function getPriceBookAudit(entityId: string): Promise<PriceBookAuditItem[]> {
  return (await apiClient.get<PriceBookAuditItem[]>(`${path}/audit`, { params: { entity_id: entityId } })).data;
}
export async function getCandidateReview(params: {
  search?: string;
  category?: string;
  admission_status?: "admitted" | "held";
  review_flag?: string;
  limit?: number;
  offset?: number;
}): Promise<PriceBookCandidateReviewPage> {
  return (
    await apiClient.get<PriceBookCandidateReviewPage>(`${path}/candidate-review`, {
      params,
    })
  ).data;
}
export async function getMaterialCandidateReview(params: {
  search?: string;
  review_flag?: string;
  limit?: number;
  offset?: number;
}): Promise<PriceBookMaterialCandidateReviewPage> {
  return (
    await apiClient.get<PriceBookMaterialCandidateReviewPage>(
      `${path}/material-candidate-review`,
      { params },
    )
  ).data;
}
export async function exportPriceBookSpreadsheet(): Promise<string> {
  return (
    await apiClient.get<string>(`${path}/spreadsheet/export`, {
      responseType: "text",
    })
  ).data;
}
export async function importPriceBookSpreadsheet(data: {
  csv_text: string;
  mode: "preview" | "apply";
  idempotency_key: string;
}): Promise<PriceBookSpreadsheetImportResult> {
  return (
    await apiClient.post<PriceBookSpreadsheetImportResult>(
      `${path}/spreadsheet/import`,
      data,
    )
  ).data;
}
export async function createCommercialSnapshot(
  itemId: string,
  data: {
    branch_id: string;
    quantity: string;
    currency: string;
    effective_at: string;
    idempotency_key: string;
    option_group_id?: string;
    option_id?: string;
    custom_unit_price?: string;
    custom_price_reason?: string;
  },
): Promise<PriceBookSnapshot> {
  return (
    await apiClient.post<PriceBookSnapshot>(
      `${path}/service-items/${itemId}/snapshots`,
      data,
    )
  ).data;
}
export async function createCustomEstimateSnapshot(data: {
  branch_id: string;
  title: string;
  description: string;
  quantity: string;
  unit_price: string;
  currency: string;
  effective_at: string;
  idempotency_key: string;
  pricing_method?: "enter" | "calculate";
  material_cost_total?: string;
  material_markup_percent?: string;
  material_markup_method?: "fixed_percentage" | "tiered_cost";
  material_markup_tiers?: Array<{ cost_from: string; cost_to: string | null; multiplier: string }>;
  material_key?: string;
  material_category?: string;
  material_specific_markup_percent?: string;
  material_category_markup_percent?: string;
  minimum_material_selling_price?: string;
  estimated_labor_hours?: string;
  labor_recovery_rate?: string;
  other_direct_cost?: string;
  minimum_service_charge?: string;
  rounding_method?: "nearest_cent" | "nearest_dollar" | "nearest_five_dollars";
  pricing_policy_reference?: string;
}): Promise<PriceBookSnapshot> {
  return (
    await apiClient.post<PriceBookSnapshot>(`${path}/custom-estimate-snapshots`, data)
  ).data;
}
export async function calculateEstimatePricing(data: {
  pricing_method: "enter" | "calculate";
  selling_price?: string;
  material_cost_total?: string;
  material_markup_percent?: string;
  material_markup_method?: "fixed_percentage" | "tiered_cost";
  material_markup_tiers?: Array<{ cost_from: string; cost_to: string | null; multiplier: string }>;
  material_key?: string;
  material_category?: string;
  material_specific_markup_percent?: string;
  material_category_markup_percent?: string;
  minimum_material_selling_price?: string;
  estimated_labor_hours?: string;
  labor_recovery_rate?: string;
  other_direct_cost?: string;
  minimum_service_charge?: string;
  rounding_method?: "nearest_cent" | "nearest_dollar" | "nearest_five_dollars";
}) {
  return (await apiClient.post(`${path}/pricing/calculate`, data)).data as {
    pricing_method: "enter" | "calculate";
    material_selling_price: string;
    labor_recovery: string;
    recommended_selling_price: string;
    estimated_direct_cost: string;
    gross_profit_before_unentered_labor_burden: string;
    contribution_toward_overhead: string;
    net_profit: string | null;
    pricing_status: string;
    limitations: string[];
    rounding_method?: string;
  };
}
export async function createCategory(data: {
  code: string;
  name: string;
  description?: string;
  parent_id?: string;
  position?: number;
}): Promise<PriceBookCategory> {
  return (await apiClient.post<PriceBookCategory>(`${path}/categories`, data))
    .data;
}
export async function updateCategory(
  categoryId: string,
  data: {
    code: string;
    name: string;
    description?: string;
    parent_id?: string;
    position?: number;
    status: "draft" | "active" | "archived";
    expected_version: number;
  },
): Promise<PriceBookCategory> {
  return (
    await apiClient.put<PriceBookCategory>(`${path}/categories/${categoryId}`, data)
  ).data;
}
export async function createTax(data: {
  code: string;
  name: string;
  taxable: boolean;
}): Promise<TaxClassification> {
  return (
    await apiClient.post<TaxClassification>(`${path}/tax-classifications`, data)
  ).data;
}
export async function createServiceItem(data: {
  branch_id?: string;
  category_id: string;
  code: string;
  name: string;
  customer_description: string;
  internal_description?: string;
  item_type: "service" | "material" | "equipment";
  pricing_method: "flat_rate" | "custom";
  unit_of_measure: string;
  image_reference?: string;
}): Promise<PriceBookServiceItem> {
  return (
    await apiClient.post<PriceBookServiceItem>(`${path}/service-items`, data)
  ).data;
}
export async function updateServiceItem(
  itemId: string,
  data: {
    branch_id?: string;
    category_id: string;
    code: string;
    name: string;
    customer_description: string;
    internal_description?: string;
    item_type: "service" | "material" | "equipment";
    pricing_method: "flat_rate" | "custom";
    unit_of_measure: string;
    image_reference?: string;
    status: "draft" | "active" | "inactive" | "archived";
    expected_version: number;
  },
): Promise<PriceBookServiceItem> {
  return (
    await apiClient.put<PriceBookServiceItem>(`${path}/service-items/${itemId}`, data)
  ).data;
}
export async function createPriceVersion(
  itemId: string,
  data: {
    branch_id?: string;
    tax_classification_id: string;
    currency: string;
    unit_price: string;
    effective_at: string;
    components: Array<{
      component_type: "labor" | "material" | "other_direct";
      code?: string;
      label: string;
      quantity: string;
      unit_cost?: string;
    }>;
  },
): Promise<PriceBookVersion> {
  return (
    await apiClient.post<PriceBookVersion>(
      `${path}/service-items/${itemId}/versions`,
      data,
    )
  ).data;
}
export async function activatePriceVersion(
  versionId: string,
  version: number,
): Promise<PriceBookVersion> {
  return (
    await apiClient.post<PriceBookVersion>(
      `${path}/versions/${versionId}/activate`,
      {
        expected_version: version,
        reason: "Owner activated Price Book version.",
      },
    )
  ).data;
}
export async function updateDraftPriceVersion(
  versionId: string,
  data: {
    expected_version: number;
    tax_classification_id: string;
    currency: string;
    unit_price: string;
    effective_at: string;
    components: Array<{
      component_type: "labor" | "material" | "other_direct";
      code?: string;
      label: string;
      quantity: string;
      unit_cost?: string;
    }>;
  },
): Promise<PriceBookVersion> {
  return (await apiClient.put<PriceBookVersion>(`${path}/versions/${versionId}/draft`, data)).data;
}
export async function transitionPriceVersion(
  versionId: string,
  action: "inactivate" | "archive",
  expectedVersion: number,
): Promise<PriceBookVersion> {
  return (
    await apiClient.post<PriceBookVersion>(`${path}/versions/${versionId}/${action}`, {
      expected_version: expectedVersion,
      reason: `Owner explicitly requested ${action} through Price Book maintenance.`,
    })
  ).data;
}
export async function createOptionGroup(data: {
  code: string;
  name: string;
  minimum_selections: number;
  maximum_selections: number;
}): Promise<PriceBookOptionGroup> {
  return (
    await apiClient.post<PriceBookOptionGroup>(`${path}/option-groups`, data)
  ).data;
}
export async function addOption(
  groupId: string,
  data: { service_item_id: string; label: string; position: number },
): Promise<PriceBookOption> {
  return (
    await apiClient.post<PriceBookOption>(
      `${path}/option-groups/${groupId}/options`,
      data,
    )
  ).data;
}
export async function createReviewBatch(data: {
  configuration_version: string;
  review_type:
    | "commercial_content"
    | "candidate_prices"
    | "tax_classification"
    | "membership"
    | "source_conflict";
  selector: Record<string, unknown>;
  service_codes: string[];
  exclusions: string[];
  candidate_set_digest: string;
  idempotency_key: string;
}): Promise<PriceBookReviewBatch> {
  return (
    await apiClient.post<PriceBookReviewBatch>(
      `${path}/activation-readiness/review-batches`,
      data,
    )
  ).data;
}
export async function decideReviewBatch(
  batchId: string,
  data: {
    expected_version: number;
    expected_digest: string;
    decision: "approved" | "returned" | "excluded";
    reason: string;
  },
): Promise<PriceBookReviewBatch> {
  return (
    await apiClient.post<PriceBookReviewBatch>(
      `${path}/activation-readiness/review-batches/${batchId}/decision`,
      data,
    )
  ).data;
}
export async function createAdjustmentProposal(data: {
  source_price_book_version: string;
  recommendation_identity: string;
  affected_service_codes: string[];
  owner_exclusions: string[];
  transformation_kind: "percentage" | "fixed_amount";
  transformation: Record<string, string>;
  impacts: Array<Record<string, string>>;
  limitations: string[];
  effective_at: string;
  proposal_digest: string;
}): Promise<PriceBookAdjustmentProposal> {
  return (
    await apiClient.post<PriceBookAdjustmentProposal>(
      `${path}/activation-readiness/adjustment-proposals`,
      data,
    )
  ).data;
}
export async function decideAdjustmentProposal(
  proposalId: string,
  data: { expected_version: number; expected_digest: string; decision: "approved" | "returned" | "rejected"; reason: string },
): Promise<PriceBookAdjustmentProposal> {
  return (
    await apiClient.post<PriceBookAdjustmentProposal>(
      `${path}/activation-readiness/adjustment-proposals/${proposalId}/decision`,
      data,
    )
  ).data;
}
export async function materializeAdjustmentProposal(
  proposalId: string,
  data: { expected_version: number; expected_digest: string; idempotency_key: string },
): Promise<PriceBookBulkMaterialization> {
  return (
    await apiClient.post<PriceBookBulkMaterialization>(
      `${path}/activation-readiness/adjustment-proposals/${proposalId}/materialize`,
      data,
    )
  ).data;
}
