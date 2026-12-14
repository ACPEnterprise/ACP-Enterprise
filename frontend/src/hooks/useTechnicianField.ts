import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import * as api from "../api/technicianField";
import { getOwnActiveJobClock, recordOwnJobClock, type JobClockAction } from "../api/timekeeping";
import type { CustomerDisposition } from "../types/technicianField";
import type { FieldJobState } from "../types/technicianField";

const key = (jobId: string) => ["technician-field", jobId] as const;

export function useFieldJobState(jobId: string, enabled = true) {
  return useQuery({
    queryKey: key(jobId),
    queryFn: () => api.getFieldJob(jobId),
    enabled: Boolean(jobId) && enabled,
  });
}

export function useTechnicianField(jobId: string, jobVersion: number, assignmentVersion: number) {
  const client = useQueryClient();
  const versions = () => {
    const state = client.getQueryData<FieldJobState>(key(jobId));
    return {
      jobVersion: state?.job_version ?? jobVersion,
      appointmentVersion: state?.appointment_version ?? 1,
      assignmentVersion: state?.assignment_version ?? assignmentVersion,
    };
  };
  const update = (value: Awaited<ReturnType<typeof api.getFieldJob>>) => client.setQueryData(key(jobId), value);
  return {
    state: useFieldJobState(jobId),
    jobClock: useQuery({
      queryKey: ["technician-field", jobId, "job-clock"],
      queryFn: getOwnActiveJobClock,
      enabled: Boolean(jobId),
      retry: false,
    }),
    jobClockMutation: useMutation({
      mutationFn: (input: { action: JobClockAction; appointmentId: string | null }) =>
        recordOwnJobClock(input.action, jobId, input.appointmentId, crypto.randomUUID()),
      onSuccess: async () => {
        await client.invalidateQueries({ queryKey: ["technician-field", jobId, "job-clock"] });
      },
    }),
    note: useMutation({ mutationFn: (content: string) => { const current = versions(); return api.addWorkNote(jobId, content, current.jobVersion, current.assignmentVersion); }, onSuccess: update }),
    approval: useMutation({
      mutationFn: (input: { disposition: CustomerDisposition; customerName: string; reason: string }) => {
        const current = versions();
        return api.recordCustomerDisposition(jobId, input.disposition, input.customerName, input.reason, current.jobVersion, current.assignmentVersion);
      },
      onSuccess: update,
    }),
    handoff: useMutation({ mutationFn: () => { const current = versions(); return api.refreshInvoiceHandoff(jobId, current.jobVersion, current.assignmentVersion); }, onSuccess: update }),
    arrival: useMutation({ mutationFn: (input: { appointmentId: string; state: "en_route" | "arrived"; version: number }) => api.recordArrival(input.appointmentId, input.state, input.version), onSuccess: async () => { await client.invalidateQueries({ queryKey: ["technician-itinerary"] }); await client.invalidateQueries({ queryKey: key(jobId) }); } }),
    lifecycle: useMutation({ mutationFn: (input: { action: "start" | "pause" | "resume" | "complete"; version: number }) => api.transitionJob(jobId, input.action, input.version), onSuccess: async () => { await client.invalidateQueries({ queryKey: ["technician-itinerary"] }); await client.invalidateQueries({ queryKey: key(jobId) }); } }),
    activity: useMutation({
      mutationFn: (input: { action: "start" | "change" | "finish_visit"; activity: "working" | "parts_run" | null; jobVersion: number; appointmentVersion: number }) => {
        const current = versions();
        return api.recordJobActivity(jobId, {
          action: input.action,
          activity: input.activity,
          jobVersion: current.jobVersion,
          appointmentVersion: current.appointmentVersion,
        });
      },
      onSuccess: async () => { await client.invalidateQueries({ queryKey: key(jobId) }); },
    }),
    continuation: useMutation({ mutationFn: () => api.continueJob(jobId), onSuccess: () => client.invalidateQueries({ queryKey: key(jobId) }) }),
  };
}
