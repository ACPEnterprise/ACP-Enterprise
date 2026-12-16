import { useQuery } from "@tanstack/react-query";

import { activeCompanyId } from "../api/client";
import { getHcpCustomerSourceHistory, getHcpCustomerSourceHistoryBySource, searchHcpHistoricalCustomers } from "../api/hcpSourceHistory";

export function useHcpCustomerSourceHistory(customerId: string, enabled = true) {
  const tenantId = activeCompanyId();
  return useQuery({
    queryKey: ["hcp-source-history", tenantId, "customer", customerId],
    queryFn: () => getHcpCustomerSourceHistory(customerId),
    enabled,
    retry: false,
  });
}

export function useHcpHistoricalCustomerSearch(query: string, offset = 0) {
  const tenantId = activeCompanyId();
  return useQuery({
    queryKey: ["hcp-source-history", tenantId, "historical-customer-search", query, offset],
    queryFn: () => searchHcpHistoricalCustomers(query, offset),
    enabled: query.trim().length === 0 || query.trim().length >= 2,
    retry: false,
  });
}

export function useHcpCustomerSourceHistoryBySource(sourceCustomerId: string | null) {
  const tenantId = activeCompanyId();
  return useQuery({
    queryKey: ["hcp-source-history", tenantId, "source-customer", sourceCustomerId],
    queryFn: () => getHcpCustomerSourceHistoryBySource(sourceCustomerId ?? ""),
    enabled: Boolean(sourceCustomerId),
    retry: false,
  });
}
