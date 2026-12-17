import { useQuery } from "@tanstack/react-query";

import { getHcpCustomerSourceHistory, getHcpCustomerSourceHistoryBySource, searchHcpHistoricalCustomers } from "../api/hcpSourceHistory";
import { useCustomerScope } from "./useCustomerScope";
import { useAuth } from "../auth";

function useHcpSourceScope() {
  const { activeCompany, sessionId } = useAuth();
  return {
    key: useCustomerScope(),
    enabled: Boolean(activeCompany && sessionId),
  };
}

export function useHcpCustomerSourceHistory(customerId: string, enabled = true) {
  const scope = useHcpSourceScope();
  return useQuery({
    queryKey: ["hcp-source-history", scope.key, "customer", customerId],
    queryFn: ({ signal }) => getHcpCustomerSourceHistory(customerId, signal),
    enabled: enabled && scope.enabled,
    retry: false,
  });
}

export function useHcpHistoricalCustomerSearch(query: string, offset = 0) {
  const scope = useHcpSourceScope();
  return useQuery({
    queryKey: ["hcp-source-history", scope.key, "historical-customer-search", query, offset],
    queryFn: ({ signal }) => searchHcpHistoricalCustomers(query, offset, signal),
    enabled: scope.enabled && (query.trim().length === 0 || query.trim().length >= 2),
    retry: false,
  });
}

export function useHcpCustomerSourceHistoryBySource(sourceCustomerId: string | null) {
  const scope = useHcpSourceScope();
  return useQuery({
    queryKey: ["hcp-source-history", scope.key, "source-customer", sourceCustomerId],
    queryFn: ({ signal }) => getHcpCustomerSourceHistoryBySource(sourceCustomerId ?? "", signal),
    enabled: scope.enabled && Boolean(sourceCustomerId),
    retry: false,
  });
}
