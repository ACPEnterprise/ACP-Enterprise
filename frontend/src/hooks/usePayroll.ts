import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  getPayrollOperationsSummary,
  listComplianceSchemas,
  listPayrollOperatingRegisters,
  listPayrollReports,
  getPayrollPeriodOperations,
  getPayrollEmployeeReadiness, getPayrollEmployeeSetup, draftPayrollCompensation,
  getPayrollEmployeeSourceEvidence,
  getPayrollEmployeeSourceRegister,
  approvePayrollCompensation, approvePayrollInput,
  getPayrollPolicy, draftPayrollPolicy, approvePayrollPolicy,
  type CompensationDraft,
  calculatePayrollRun, closePayrollRun, reviewPayrollRun, decidePayrollRunReview, approvePayrollRun, assemblePayrollRun, issuePayrollPaperCheck, voidPayrollPaperCheck, reissuePayrollPaperCheck,
  listAdministrativePayStatements, listPayrollPaperChecks,
  listOwnPayStatements,
  listHistoricalPayroll,
  getPayrollPeriodEmployeeSelection,
  updatePayrollPeriodEmployeeSelection,
} from "../api/payroll";

export const usePayrollOperationsSummary = (enabled = true) =>
  useQuery({ queryKey: ["payroll", "operations"], queryFn: getPayrollOperationsSummary, enabled });
export const useHistoricalPayroll = (enabled = true, offset = 0, year?: number) =>
  useQuery({
    queryKey: ["payroll", "history", offset, year],
    queryFn: () => listHistoricalPayroll(offset, year),
    enabled,
  });
export const usePayrollPolicy = (enabled = true) =>
  useQuery({ queryKey: ["payroll", "policy"], queryFn: getPayrollPolicy, enabled });

export const usePayrollReports = (enabled = true) =>
  useQuery({ queryKey: ["payroll", "reporting"], queryFn: listPayrollReports, enabled });

export const useComplianceSchemas = (enabled = true) =>
  useQuery({ queryKey: ["payroll", "compliance-schemas"], queryFn: listComplianceSchemas, enabled });

export const usePayrollPeriodOperations = (payPeriodId: string | null, enabled = true) =>
  useQuery({
    queryKey: ["payroll", "period-operations", payPeriodId],
    queryFn: () => getPayrollPeriodOperations(payPeriodId!),
    enabled: enabled && Boolean(payPeriodId),
  });
export const usePayrollPeriodEmployeeSelection = (payPeriodId: string | null, enabled = true) => {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["payroll", "period-employee-selection", payPeriodId],
    queryFn: () => getPayrollPeriodEmployeeSelection(payPeriodId!),
    enabled: enabled && Boolean(payPeriodId),
  });
  const update = useMutation({
    mutationFn: (body: { employee_id: string; included: boolean; reason: string }) =>
      updatePayrollPeriodEmployeeSelection(payPeriodId!, body),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["payroll", "period-employee-selection", payPeriodId] });
      void client.invalidateQueries({ queryKey: ["payroll", "period-operations", payPeriodId] });
      void client.invalidateQueries({ queryKey: ["payroll", "employee-source-register"] });
    },
  });
  return { query, update };
};
export const usePayrollOperatingRegisters = (enabled = true) =>
  useQuery({ queryKey: ["payroll", "operating-registers"], queryFn: listPayrollOperatingRegisters, enabled });
export const usePayrollPaperChecks = (enabled = true) =>
  useQuery({ queryKey: ["payroll", "paper-checks"], queryFn: () => listPayrollPaperChecks(), enabled });
export const useAdministrativePayStatements = (enabled = true) =>
  useQuery({ queryKey: ["payroll", "administrative-pay-statements"], queryFn: () => listAdministrativePayStatements(), enabled });
export const useOwnPayStatements = (enabled = true) =>
  useQuery({ queryKey: ["payroll", "own-pay-statements"], queryFn: listOwnPayStatements, enabled });

export function usePayrollRunActions() {
  const client = useQueryClient();
  const refresh = () => { void client.invalidateQueries({ queryKey: ["payroll"] }); };
  return {
    assemble: useMutation({ mutationFn: assemblePayrollRun, onSuccess: refresh }),
    calculate: useMutation({ mutationFn: ({ runId, idempotencyKey }: { runId: string; idempotencyKey: string }) => calculatePayrollRun(runId, idempotencyKey), onSuccess: refresh }),
    review: useMutation({ mutationFn: ({ runId, reason }: { runId: string; reason: string }) => reviewPayrollRun(runId, reason), onSuccess: refresh }),
    acceptReview: useMutation({ mutationFn: ({ runId, reason }: { runId: string; reason: string }) => decidePayrollRunReview(runId, reason), onSuccess: refresh }),
    approve: useMutation({ mutationFn: ({ runId, reason }: { runId: string; reason: string }) => approvePayrollRun(runId, reason), onSuccess: refresh }),
    close: useMutation({ mutationFn: ({ runId, reason, idempotencyKey }: { runId: string; reason: string; idempotencyKey: string }) => closePayrollRun(runId, reason, idempotencyKey), onSuccess: refresh }),
    issuePaperCheck: useMutation({ mutationFn: ({ runId, body }: { runId: string; body: { employee_id: string; check_number: string; issue_date: string; idempotency_key: string } }) => issuePayrollPaperCheck(runId, body), onSuccess: refresh }),
    voidPaperCheck: useMutation({ mutationFn: ({ checkId, reason, idempotencyKey }: { checkId: string; reason: string; idempotencyKey: string }) => voidPayrollPaperCheck(checkId, reason, idempotencyKey), onSuccess: refresh }),
    reissuePaperCheck: useMutation({ mutationFn: ({ runId, body }: { runId: string; body: { original_check_id: string; employee_id: string; check_number: string; issue_date: string; idempotency_key: string } }) => reissuePayrollPaperCheck(runId, body), onSuccess: refresh }),
  };
}

export function usePayrollPolicyActions() {
  const client = useQueryClient();
  const refresh = () => { void client.invalidateQueries({ queryKey: ["payroll", "policy"] }); void client.invalidateQueries({ queryKey: ["payroll"] }); };
  return {
    draft: useMutation({ mutationFn: draftPayrollPolicy, onSuccess: refresh }),
    approve: useMutation({ mutationFn: approvePayrollPolicy, onSuccess: refresh }),
  };
}

export function usePayrollEmployeeSetup(employeeId: string | null, payPeriodId: string | null, enabled = true) {
  const client = useQueryClient();
  const key = ["payroll", "employee-setup", employeeId];
  const readinessKey = ["payroll", "employee-readiness", employeeId, payPeriodId];
  const refresh = () => { void client.invalidateQueries({ queryKey: key }); void client.invalidateQueries({ queryKey: readinessKey }); void client.invalidateQueries({ queryKey: ["payroll"] }); };
  return {
    query: useQuery({ queryKey: key, queryFn: () => getPayrollEmployeeSetup(employeeId!), enabled: enabled && Boolean(employeeId) }),
    sourceEvidence: useQuery({ queryKey: ["payroll", "employee-source-evidence", employeeId], queryFn: () => getPayrollEmployeeSourceEvidence(employeeId!), enabled: enabled && Boolean(employeeId) }),
    readiness: useQuery({ queryKey: readinessKey, queryFn: () => getPayrollEmployeeReadiness(employeeId!, payPeriodId!), enabled: enabled && Boolean(employeeId) && Boolean(payPeriodId) }),
    draftCompensation: useMutation({ mutationFn: (body: CompensationDraft) => draftPayrollCompensation(employeeId!, body), onSuccess: refresh }),
    approveCompensation: useMutation({ mutationFn: approvePayrollCompensation, onSuccess: refresh }),
    approveInput: useMutation({ mutationFn: approvePayrollInput, onSuccess: refresh }),
  };
}

export const usePayrollEmployeeSourceRegister = (enabled = true, payPeriodId: string | null = null) =>
  useQuery({
    queryKey: ["payroll", "employee-source-register", payPeriodId],
    queryFn: () => getPayrollEmployeeSourceRegister(payPeriodId),
    enabled,
  });
