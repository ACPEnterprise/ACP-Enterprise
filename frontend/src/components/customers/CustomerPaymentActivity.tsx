import { useEffect, useState } from "react";
import { Link } from "react-router";

import { apiClient } from "../../api/client";
import { humanizeCommercialState } from "../../presentation/commercialLabels";
import { Button } from "../../ui";

type Domain = "applications" | "refunds";
type Entry = {
  id: string;
  status: string;
  occurred_at: string;
  currency: string;
  amount: string;
  needs_review: boolean;
  receipt_id: string | null;
  invoice_id: string | null;
  invoice_number: string | null;
  payment_method: string | null;
};
type Result = { customer_id: string; items: Entry[]; has_more: boolean };

export function CustomerPaymentActivity({ customerId, canReadInvoices }: { customerId: string; canReadInvoices: boolean }) {
  const [selection, setSelection] = useState<{ domain: Domain; page: number }>();
  const domain = selection?.domain;
  const page = selection?.page ?? 1;
  const visible = domain === "refunds" || (domain === "applications" && canReadInvoices);
  const toggle = (value: Domain) => setSelection(domain === value ? undefined : { domain: value, page: 1 });
  return <div className="mt-3">
    <div className="flex flex-wrap gap-2">
      {canReadInvoices && <Button type="button" variant="outline" aria-expanded={domain === "applications"} onClick={() => toggle("applications")}>Invoice payments &amp; reversals</Button>}
      <Button type="button" variant="outline" aria-expanded={domain === "refunds"} onClick={() => toggle("refunds")}>Refund requests</Button>
    </div>
    {visible && domain && <ActivityPage key={JSON.stringify([customerId, domain, page])}
      customerId={customerId} domain={domain} page={page} go={next => setSelection({domain, page:next})} />}
  </div>;
}

function ActivityPage({customerId, domain, page, go}: {
  customerId: string; domain: Domain; page: number; go: (next: number) => void;
}) {
  const [result, setResult] = useState<Result>();
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setFailed(false);
    void apiClient.get<Result>(`/api/v1/customers/${encodeURIComponent(customerId)}/payment-activity/${domain}`,
      { params: { page }, signal }).then(({ data }) => {
      if (signal.aborted) return;
      if (data.customer_id !== customerId || !Array.isArray(data.items)) throw new Error();
      setResult(data);
    }).catch(() => { if (!signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [customerId, domain, page, attempt]);

  const refunds = domain === "refunds";
  return <section className="mt-3 space-y-2 text-sm" aria-label={refunds ? "Refund history" : "Invoice payment history"}>
    <p className="text-content-muted">{refunds
      ? "Amounts requested, newest first. Only successful refunds count toward the refunded total."
      : "Includes cash, checks and other manual payments. Applications show where money went. A reversal releases an application and does not issue a refund."}</p>
    {failed ? <div role="alert">History unavailable. <Button type="button" variant="outline" onClick={() => setAttempt(n => n + 1)}>Retry history</Button></div>
      : !result ? <p role="status">Loading history…</p>
      : !result.items.length ? <p>{page > 1 ? "No more entries." : refunds ? "No refund requests found." : "No invoice applications found."}</p>
      : result.items.map(item => <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-surface-subtle p-3">
          <div><p className="font-medium">{item.currency} {item.amount} · {refunds ? humanizeCommercialState(item.status)
            : item.status === "application_reversal" ? "Application reversed" : "Applied to invoice"}
            {!refunds && item.payment_method && ` · ${humanizeCommercialState(item.payment_method)}`}</p>
            <p className="text-content-muted">{new Date(item.occurred_at).toLocaleString()}</p></div>
          {item.needs_review && <span>Needs review</span>}
          {!refunds && item.invoice_id && <Link className="text-action-primary underline" to={`/invoices/${encodeURIComponent(item.invoice_id)}`}>{item.invoice_number}</Link>}
          {item.receipt_id && <Link className="text-action-primary underline" to={`/payments/${encodeURIComponent(item.receipt_id)}`}>View receipt</Link>}
        </div>)}
    <div className="flex flex-wrap gap-2">
      {page > 1 && <Button type="button" variant="outline" onClick={() => go(page - 1)}>Previous entries</Button>}
      {result?.has_more && <Button type="button" variant="outline" onClick={() => go(page + 1)}>More entries</Button>}
    </div>
  </section>;
}
