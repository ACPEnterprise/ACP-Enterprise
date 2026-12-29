import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  analyzeLuminary,
  getLuminaryBriefing,
  getLuminaryOwnerEconomics,
  approveLuminaryPlanning,
  getLuminaryPlanning,
  saveLuminaryPlanning,
  type LuminaryPlanningRequest,
  getLuminarySourceReadiness,
} from "../api/luminary";

export function useLuminaryBriefing(
  start: string,
  end: string,
  enabled = true,
) {
  return useQuery({
    queryKey: ["luminary", "briefing", start, end],
    queryFn: () => getLuminaryBriefing(start, end),
    enabled,
    retry: false,
  });
}

export function useLuminarySourceReadiness(
  start: string,
  end: string,
  enabled = true,
) {
  return useQuery({
    queryKey: ["luminary", "source-readiness", start, end],
    queryFn: () => getLuminarySourceReadiness(start, end),
    enabled,
    retry: false,
  });
}

export function useLuminaryOwnerEconomics(
  start: string,
  end: string,
  scenarioKind: string | undefined,
  changeBasisPoints: number | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: ["luminary", "owner-economics-readonly", start, end, scenarioKind, changeBasisPoints],
    queryFn: () => getLuminaryOwnerEconomics(start, end, scenarioKind, changeBasisPoints),
    enabled,
    retry: false,
  });
}

export function useAnalyzeLuminary(start: string, end: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => analyzeLuminary(start, end),
    onSuccess: (value) =>
      client.setQueryData(["luminary", "briefing", start, end], value),
  });
}

export function useLuminaryPlanning(enabled = true) {
  return useQuery({
    queryKey: ["luminary", "planning", "current"],
    queryFn: getLuminaryPlanning,
    enabled,
    retry: false,
  });
}

export function useSaveLuminaryPlanning() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (request: LuminaryPlanningRequest) => saveLuminaryPlanning(request),
    onSuccess: (value) => client.setQueryData(["luminary", "planning", "current"], value),
  });
}

export function useApproveLuminaryPlanning() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (assessmentId: string) => approveLuminaryPlanning(assessmentId),
    onSuccess: (value) => client.setQueryData(["luminary", "planning", "current"], value),
  });
}
