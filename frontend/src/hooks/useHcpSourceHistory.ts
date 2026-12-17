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

export function useHcpHistoricalCustomerSearch(query: string, offset = 0, locationQuery = "") {
  const scope = useHcpSourceScope();
  return useQuery({
    queryKey: ["hcp-source-history", scope.key, "historical-customer-search", query, offset, locationQuery],
    queryFn: ({ signal }) => searchHcpHistoricalCustomers(query, offset, signal, locationQuery),
    enabled: scope.enabled && [query, locationQuery].every(value => value.trim().length !== 1),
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
