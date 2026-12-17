import { apiClient } from "./client";
import type { HcpCustomerSourceHistory, HcpHistoricalCustomerSearch } from "../types/hcpSourceHistory";

// Cold reads verify sealed pages and attachment declarations. File bytes are checked on demand.
const historyTimeout = 90_000;

type NativeHistoryResponse = { native_customer_id: string } & (
  HcpCustomerSourceHistory | { contract: "hcp-customer-history-unlinked/v1"; mutation_authority: "none" }
);

export async function getHcpCustomerSourceHistory(customerId: string, signal?: AbortSignal) {
  const { data } = await apiClient.get<NativeHistoryResponse>(
    `/api/v1/migration/source-history/customers/${encodeURIComponent(customerId)}`,
    { params: { defer_files: true }, signal, timeout: historyTimeout },
  );
  if (data?.native_customer_id !== customerId || data.mutation_authority !== "none") {
    throw new Error("Customer history could not be verified.");
  }
  if (data.contract === "hcp-customer-history-unlinked/v1") return null;
  if (data.contract !== "hcp-customer-source-history/v3" || !data.source_customer_id
    || !/^[a-f0-9]{64}$/.test(data.source_manifest_sha256)) {
    throw new Error("Customer history is incomplete.");
  }
  return data;
}

export async function searchHcpHistoricalCustomers(query: string, offset = 0, signal?: AbortSignal, locationQuery = "") {
  const result = (
    await apiClient.get<HcpHistoricalCustomerSearch>(
      "/api/v1/migration/source-history/customers",
      { params: { query, limit: 20, offset, location_query: locationQuery || undefined }, signal, timeout: historyTimeout },
    )
  ).data;
  if ((result.location_query ?? "") !== locationQuery || result.query !== query || result.offset !== offset) {
    throw new Error("The history directory returned a different search.");
  }
  return result;
}

export async function getHcpCustomerSourceHistoryBySource(sourceCustomerId: string, signal?: AbortSignal) {
  return (
    await apiClient.get<HcpCustomerSourceHistory>(
      `/api/v1/migration/source-history/customers/by-source/${encodeURIComponent(sourceCustomerId)}`,
      { params: { defer_files: true }, signal, timeout: historyTimeout },
    )
  ).data;
}
