import { apiClient } from "./client";
import type { HcpCustomerSourceHistory, HcpHistoricalCustomerSearch } from "../types/hcpSourceHistory";

// Cold reads verify sealed pages and the selected customer's media digests.
const historyTimeout = 90_000;

export async function getHcpCustomerSourceHistory(customerId: string, signal?: AbortSignal) {
  return (
    await apiClient.get<HcpCustomerSourceHistory>(
      `/api/v1/migration/source-history/customers/${encodeURIComponent(customerId)}`,
      { signal, timeout: historyTimeout },
    )
  ).data;
}

export async function searchHcpHistoricalCustomers(query: string, offset = 0, signal?: AbortSignal) {
  return (
    await apiClient.get<HcpHistoricalCustomerSearch>(
      "/api/v1/migration/source-history/customers",
      { params: { query, limit: 20, offset }, signal, timeout: historyTimeout },
    )
  ).data;
}

export async function getHcpCustomerSourceHistoryBySource(sourceCustomerId: string, signal?: AbortSignal) {
  return (
    await apiClient.get<HcpCustomerSourceHistory>(
      `/api/v1/migration/source-history/customers/by-source/${encodeURIComponent(sourceCustomerId)}`,
      { signal, timeout: historyTimeout },
    )
  ).data;
}
