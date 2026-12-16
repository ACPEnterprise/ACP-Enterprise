import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  assignAccountingControl,
  createAccountingAccount,
  createAccountingChart,
  createAccountingJournal,
  createAccountingOperation,
  createAccountingPeriod,
  getAccountingAccounts,
  getAccountingArReconciliation,
  getAccountingApReconciliation,
  getAccountingDashboard,
  getAccountingJournals,
  getAccountingOperations,
  getAccountingPeriods,
  getAccountingIntelligenceEvidence,
  getAccountingOperationalExceptions,
  getAccountingSourcePopulations,
  recommendAccountingException,
  resolveAccountingException,
  updateAccountingAccountStatus,
} from "../api/accountingOperations";

export const useAccountingDashboard = () =>
  useQuery({
    queryKey: ["accounting", "dashboard"],
    queryFn: getAccountingDashboard,
  });
export const useAccountingAccounts = () =>
  useQuery({
    queryKey: ["accounting", "accounts"],
    queryFn: getAccountingAccounts,
  });
export const useAccountingPeriods = () =>
  useQuery({
    queryKey: ["accounting", "periods"],
    queryFn: getAccountingPeriods,
  });
export const useAccountingJournals = () =>
  useQuery({
    queryKey: ["accounting", "journals"],
    queryFn: getAccountingJournals,
  });
export const useAccountingOperations = () =>
  useQuery({
    queryKey: ["accounting", "operations"],
    queryFn: getAccountingOperations,
  });
export const useAccountingSourcePopulations = () =>
  useQuery({
    queryKey: ["accounting", "source-populations"],
    queryFn: getAccountingSourcePopulations,
  });
export const useAccountingOperationalExceptions = () =>
  useQuery({
    queryKey: ["accounting", "operational-exceptions"],
    queryFn: getAccountingOperationalExceptions,
  });
export const useAccountingIntelligenceEvidence = () =>
  useQuery({
    queryKey: ["accounting", "intelligence-evidence"],
    queryFn: getAccountingIntelligenceEvidence,
  });
export const useAccountingArReconciliation = (asOf: string, enabled = true) =>
  useQuery({
    queryKey: ["accounting", "ar-reconciliation", asOf],
    queryFn: () => getAccountingArReconciliation(asOf),
    enabled,
  });
export const useAccountingApReconciliation = (asOf: string, enabled = true) =>
  useQuery({
    queryKey: ["accounting", "ap-reconciliation", asOf],
    queryFn: () => getAccountingApReconciliation(asOf),
    enabled,
  });
export function useAccountingExceptionMutations() {
  const client = useQueryClient();
  const refresh = () => client.invalidateQueries({ queryKey: ["accounting"] });
  return {
    recommend: useMutation({ mutationFn: recommendAccountingException, onSuccess: refresh }),
    resolve: useMutation({ mutationFn: resolveAccountingException, onSuccess: refresh }),
  };
}
export function useAccountingMutations() {
  const client = useQueryClient(),
    refresh = () => client.invalidateQueries({ queryKey: ["accounting"] });
  return {
    createChart: useMutation({
      mutationFn: createAccountingChart,
      onSuccess: refresh,
    }),
    createAccount: useMutation({
      mutationFn: createAccountingAccount,
      onSuccess: refresh,
    }),
    assignControl: useMutation({
      mutationFn: assignAccountingControl,
      onSuccess: refresh,
    }),
    createPeriod: useMutation({
      mutationFn: createAccountingPeriod,
      onSuccess: refresh,
    }),
    createJournal: useMutation({
      mutationFn: createAccountingJournal,
      onSuccess: refresh,
    }),
    createOperation: useMutation({
      mutationFn: createAccountingOperation,
      onSuccess: refresh,
    }),
    status: useMutation({
      mutationFn: ({
        id,
        status,
        effectiveOn,
      }: {
        id: string;
        status: "archived";
        effectiveOn: string;
      }) => updateAccountingAccountStatus(id, status, effectiveOn),
      onSuccess: refresh,
    }),
  };
}
