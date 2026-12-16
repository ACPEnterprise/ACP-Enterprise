import { useQuery } from "@tanstack/react-query";

import { getHcpCustomerSourceHistory, getHcpCustomerSourceHistoryBySource, searchHcpHistoricalCustomers } from "../api/hcpSourceHistory";
import { useAuth } from "../auth";

function useHcpSourceScope() {
  const { activeCompany, sessionId } = useAuth();
  return {
    companyId: activeCompany?.id ?? "no-company",
    branchId: activeCompany?.default_branch_id ?? activeCompany?.branches[0]?.id ?? "no-branch",
    sessionId: sessionId ?? "no-session",
    enabled: Boolean(activeCompany && sessionId),
  };
}

export function useHcpCustomerSourceHistory(customerId: string, enabled = true) {
  const scope = useHcpSourceScope();
  return useQuery({
    queryKey: ["hcp-source-history", scope.sessionId, scope.companyId, scope.branchId, "customer", customerId],
    queryFn: () => getHcpCustomerSourceHistory(customerId),
    enabled: enabled && scope.enabled,
    retry: false,
  });
}

export function useHcpHistoricalCustomerSearch(query: string, offset = 0) {
  const scope = useHcpSourceScope();
  return useQuery({
    queryKey: ["hcp-source-history", scope.sessionId, scope.companyId, scope.branchId, "historical-customer-search", query, offset],
    queryFn: () => searchHcpHistoricalCustomers(query, offset),
    enabled: scope.enabled && (query.trim().length === 0 || query.trim().length >= 2),
    retry: false,
  });
}

export function useHcpCustomerSourceHistoryBySource(sourceCustomerId: string | null) {
  const scope = useHcpSourceScope();
  return useQuery({
    queryKey: ["hcp-source-history", scope.sessionId, scope.companyId, scope.branchId, "source-customer", sourceCustomerId],
    queryFn: () => getHcpCustomerSourceHistoryBySource(sourceCustomerId ?? ""),
    enabled: scope.enabled && Boolean(sourceCustomerId),
    retry: false,
  });
}
