import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";

import {
  admitCustomerCleanMajority,
  addCustomerContact,
  addCustomerNote,
  addCustomerProperty,
  archiveCustomer,
  checkCustomerDuplicates,
  createCustomer,
  getCustomer,
  getCustomerTimeline,
  listCustomers,
  listCustomerConsents,
  recordCustomerConsent,
  refreshCustomerPopulation,
  restoreCustomer,
  searchCustomers,
  updateCustomer,
  updateCustomerContact,
  updateCustomerProperty,
} from "../api/customers";
import { useCustomerScope } from "./useCustomerScope";
import { useAuth } from "../auth";
import type { CustomerDetail, CustomerSearchCriteria } from "../types/customers";

export function useCustomerList(search: string, limit: number, offset: number) {
  const scope = useCustomerScope();
  return useQuery({
    queryKey: ["customers", search, limit, offset, scope],
    queryFn: () => listCustomers(search, limit, offset),
  });
}
export function useCustomerSearch(
  criteria: CustomerSearchCriteria,
  enabled = true,
) {
  const scope = useCustomerScope();
  const companyId = useAuth().activeCompany?.id;
  return useQuery({
    queryKey: ["customers", "search", criteria, scope],
    queryFn: () => searchCustomers(criteria, companyId),
    enabled,
  });
}
export function useCustomerDetail(customerId: string | null, enabled = true) {
  const scope = useCustomerScope();
  const companyId = useAuth().activeCompany?.id;
  return useQuery({
    queryKey: ["customer", customerId, scope],
    queryFn: () => getCustomer(customerId as string, companyId),
    enabled: enabled && Boolean(customerId),
  });
}

export function useCustomerPopulationRefresh() {
  const { activeCompany } = useAuth();
  const idempotencyKey = useRef<string | null>(null);
  const branchId =
    activeCompany?.default_branch_id ?? activeCompany?.branches[0]?.id ?? null;
  return useMutation({
    mutationFn: () => {
      if (!branchId) {
        throw new Error("An active Branch is required to refresh source classification.");
      }
      idempotencyKey.current ??= `customer-population-refresh-${crypto.randomUUID()}`;
      return refreshCustomerPopulation(idempotencyKey.current, branchId);
    },
    onSuccess: () => {
      idempotencyKey.current = null;
      // This command records source dispositions and its own receipt only.
      // Native Customers and the sealed readiness projection do not change, so
      // forcing either query to refetch can only place an unrelated failure
      // beside a successful authoritative reconciliation result.
    },
  });
}

export function useCustomerCleanMajorityAdmission() {
  const queryClient = useQueryClient();
  const { activeCompany } = useAuth();
  const branchId =
    activeCompany?.default_branch_id ?? activeCompany?.branches[0]?.id ?? null;
  return useMutation({
    mutationFn: () => {
      if (!branchId) {
        throw new Error("An active Branch is required to admit source Customers.");
      }
      return admitCustomerCleanMajority(branchId);
    },
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["customers"] }),
        queryClient.invalidateQueries({
          queryKey: ["administration", "migration-readiness"],
        }),
      ]);
    },
  });
}
const consentPageSize = 25;

export function useCustomerConsents(customerId: string | null) {
  const scope = useCustomerScope();
  const query = useInfiniteQuery({
    queryKey: ["customer-consents", customerId, scope, "pages"],
    enabled: Boolean(customerId),
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }) => {
      if (!customerId) throw new Error("Customer is required");
      const rows = await listCustomerConsents(customerId, {
        offset: pageParam, limit: consentPageSize + 1,
      }, signal);
      const items = rows.slice(0, consentPageSize);
      const more = rows.length > consentPageSize;
      // A long run of one channel must never hide the other channel's latest decision.
      const missing = (["sms", "email"] as const).find(channel =>
        !items.some(row => row.channel === channel));
      const additional = !pageParam && more && missing
        ? await listCustomerConsents(customerId, { offset: 0, limit: 1, channel: missing }, signal)
        : [];
      return { items, additional, next: more ? pageParam + consentPageSize : undefined };
    },
    getNextPageParam: page => page.next,
  });
  const pages = query.data?.pages;
  const rows = pages?.flatMap(page => page.items);
  return {
    ...query,
    data: rows && [...new Map(rows.map(row => [row.id, row])).values()],
    latest: pages && [...pages[0].items, ...pages[0].additional],
  };
}

export function useCustomerTimeline(customerId: string | null, page = 1, pageSize = 25, filter = "") {
  const scope = useCustomerScope();
  return useQuery({
    queryKey: ["customer-timeline", customerId, page, pageSize, scope, filter],
    queryFn: ({ signal }) => getCustomerTimeline(customerId as string, page, pageSize, filter, signal),
    enabled: Boolean(customerId),
  });
}

function useChildCreate<Input, Result>(
  customerId: string | undefined, scope: string,
  save: (id: string, input: Input, requestId: string) => Promise<Result>,
) {
  const pending = useRef<{ fingerprint: string; key: string } | null>(null);
  return async (input: Input) => {
    if (!customerId) throw new Error("Select a customer before saving.");
    const fingerprint = JSON.stringify([scope, customerId, input]);
    const request = pending.current?.fingerprint === fingerprint
      ? pending.current : { fingerprint, key: crypto.randomUUID() };
    pending.current = request;
    const saved = await save(customerId, input, request.key);
    if (pending.current === request) pending.current = null;
    return saved;
  };
}

export function useCustomerMutations(customerId?: string) {
  const companyId = useAuth().activeCompany?.id;
  const scope = useCustomerScope();
  const addContact = useChildCreate(customerId, scope, addCustomerContact);
  const addProperty = useChildCreate(customerId, scope, addCustomerProperty);
  const addNote = useChildCreate(customerId, scope, addCustomerNote);
  const queryClient = useQueryClient();
  const refresh = async (id?: string) => {
    await queryClient.invalidateQueries({ queryKey: ["customers"] });
    if (id) {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["customer", id] }),
        queryClient.invalidateQueries({ queryKey: ["customer-timeline", id] }),
      ]);
    }
  };

  return {
    create: useMutation({
      mutationFn: (input: Parameters<typeof createCustomer>[0]) => createCustomer(input, companyId),
      onSuccess: (result) => refresh(result.customer.id),
    }),
    update: useMutation({
      mutationFn: (input: Parameters<typeof updateCustomer>[1]) =>
        updateCustomer(customerId as string, input, companyId),
      onSuccess: () => refresh(customerId),
    }),
    archive: useMutation({
      mutationFn: (version: string) => archiveCustomer(customerId ?? "", companyId ?? "", version),
      onSettled: () => { void refresh(customerId); },
    }),
    restore: useMutation({
      mutationFn: (version: string) => restoreCustomer(customerId ?? "", companyId ?? "", version),
      onSettled: () => { void refresh(customerId); },
    }),
    duplicateCheck: useMutation({ mutationFn: checkCustomerDuplicates }),
    addProperty: useMutation({
      mutationFn: addProperty,
      onSuccess: () => refresh(customerId),
    }),
    updateProperty: useMutation({
      mutationFn: ({
        propertyId,
        input,
      }: {
        propertyId: string;
        input: Parameters<typeof updateCustomerProperty>[2];
      }) => updateCustomerProperty(customerId as string, propertyId, input),
      onSuccess: () => refresh(customerId),
    }),
    addContact: useMutation({
      mutationFn: addContact,
      onSuccess: () => refresh(customerId),
    }),
    updateContact: useMutation({
      mutationFn: ({
        contactId,
        input,
      }: {
        contactId: string;
        input: Parameters<typeof updateCustomerContact>[2];
      }) => updateCustomerContact(customerId as string, contactId, input),
      onSuccess: () => refresh(customerId),
    }),
    addNote: useMutation({
      mutationFn: (body: string) => addNote(body.trim()),
      onSuccess: async note => {
        queryClient.setQueryData<CustomerDetail>(["customer", customerId, scope], current =>
          current && current.id === note.customer_id && !current.notes.some(row => row.id === note.id)
            ? { ...current, notes: [note, ...current.notes] } : current);
        await refresh(customerId);
      },
    }),
    recordConsent: useMutation({
      mutationFn: (input: Parameters<typeof recordCustomerConsent>[1]) =>
        recordCustomerConsent(customerId as string, input),
      onSuccess: async () => {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["customer-consents", customerId] }),
          queryClient.invalidateQueries({ queryKey: ["customer-timeline", customerId] }),
        ]);
      },
    }),
  };
}
