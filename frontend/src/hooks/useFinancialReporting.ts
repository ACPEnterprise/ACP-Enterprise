import { useQuery } from "@tanstack/react-query";

import {
  getFinancialReport,
  type ReportRequest,
} from "../api/financialReporting";
import { useAuth } from "../auth";

export const useFinancialReport = (request: ReportRequest, enabled = true) => {
  const { activeCompany, sessionId } = useAuth();
  return useQuery({
    queryKey: [
      "financial-reporting",
      sessionId ?? "no-session",
      activeCompany?.id ?? "no-company",
      request.branchId || "company-wide",
      request,
    ],
    queryFn: () => getFinancialReport(request),
    enabled: enabled && Boolean(activeCompany),
  });
};
