import { ArchivedCustomerIdentity } from "./ArchivedCustomerIdentity";
import { useState } from "react";
import { getOperatorApiError } from "../../api/errors";
import type { useCustomerMutations } from "../../hooks/useCustomers";
import type { CustomerSummary } from "../../types/customers";
import { Alert, ConfirmationDialog } from "../../ui";

type Props = {
  customer: CustomerSummary;
  restoring: boolean;
  mutation: ReturnType<typeof useCustomerMutations>["restore"];
  close: () => void;
  confirmed: () => void;
};

export function CustomerLifecycleDialog({ customer, restoring, mutation, close, confirmed }: Props) {
  const [original] = useState(customer);
  const [error, setError] = useState<unknown>();
  const stale = customer.id !== original.id || customer.updated_at !== original.updated_at
    || customer.archived_at !== original.archived_at || Boolean(customer.archived_at) !== restoring
    || (error as { response?: { status?: number } })?.response?.status === 409;
  const missingVersion = !original.updated_at || !Number.isFinite(Date.parse(original.updated_at));
  if (stale || missingVersion) {
    return <ConfirmationDialog title={stale ? "Customer record changed" : "Customer version unavailable"}
      description="Review the latest record before confirming a change to customer visibility."
      confirmLabel="Review record" cancelLabel="Close" onConfirm={close} onCancel={close} />;
  }
  const name = original.display_name || original.business_name ||
    [original.first_name, original.last_name].filter(Boolean).join(" ") || "Customer";
  return <ConfirmationDialog
    title={restoring ? "Restore this customer?" : "Archive this customer?"}
    description={restoring
      ? "The customer will return to the current directory with their existing history and active files."
      : "This customer will leave normal search. Editing and customer file access will be unavailable until restoration."}
    confirmLabel={restoring ? "Confirm restore" : "Archive customer"}
    destructive={!restoring} pending={mutation.isPending} onCancel={close}
    onConfirm={() => {
      setError(undefined);
      mutation.mutate(original.updated_at, { onSuccess: confirmed, onError: setError });
    }}>
    <p className="break-words font-semibold">{name} · {original.customer_number || original.id}</p>
    {restoring && <div className="max-h-56 overflow-auto"><ArchivedCustomerIdentity customer={original} /></div>}
    {Boolean(error) && <Alert variant="danger" title={restoring ? "Restore failed" : "Archive failed"}>
      {getOperatorApiError(error, "Customer").message} Check the directory before retrying.
    </Alert>}
  </ConfirmationDialog>;
}
