import { accountingDate } from "../presentation/accountingDate";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { getPaymentReceiptDocument } from "../api/invoices";
import { useAuth, useHasPermission } from "../auth";
import { InvoiceSummary } from "../components/invoices/InvoiceSummary";
import {
  useCustomerBalance,
  useInvoice,
  useInvoiceMutations,
  useInvoiceOfficeDetail,
  useManualPaymentHistory,
  usePostingPreview,
  useRevenueDocument,
} from "../hooks/useInvoices";
import {
  useCreateHostedCheckout,
  useMerchantReadiness,
} from "../hooks/useMerchantPayments";
import type {
  ManualPaymentMethod,
  PaymentReceiptDocument,
} from "../types/invoices";
import {
  Alert,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Input,
  Spinner,
} from "../ui";
import {
  accountingReadbackLabel,
  humanizeCommercialState,
} from "../presentation/commercialLabels";

export function InvoiceDetailRoute() {
  const { activeCompany } = useAuth();
  const today = accountingDate(activeCompany?.timezone);
  const { invoiceId = "" } = useParams();
  const canRead = useHasPermission("COMPANY_INVOICE_READ");
  const invoice = useInvoice(invoiceId, canRead);
  const officeDetail = useInvoiceOfficeDetail(invoiceId, today, canRead);
  const customerBalance = useCustomerBalance(
    officeDetail.data?.customer_id ?? "",
    today,
    canRead && Boolean(officeDetail.data),
  );
  const canIssue = useHasPermission("COMPANY_INVOICE_ISSUE");
  const canAdjust = useHasPermission("COMPANY_INVOICE_ADJUST");
  const canRecordManualPayment = useHasPermission(
    "COMPANY_INVOICE_MANUAL_PAYMENT_RECORD",
  );
  const canReadPayments = useHasPermission("COMPANY_PAYMENT_READ");
  const canCollectPayments = useHasPermission("COMPANY_PAYMENT_COLLECT");
  const merchantReadiness = useMerchantReadiness(canCollectPayments);
  const hostedCheckout = useCreateHostedCheckout();
  const [checkoutUrl, setCheckoutUrl] = useState<string | null>(null);
  const [hostedAmount, setHostedAmount] = useState("");
  const mutations = useInvoiceMutations();
  const [adjustment, setAdjustment] = useState({ amount: "", reason: "" });
  const [manualPayment, setManualPayment] = useState({
    amount: "",
    method: "check" as ManualPaymentMethod,
    reference: "",
  });
  const [paymentReceipt, setPaymentReceipt] =
    useState<PaymentReceiptDocument | null>(null);
  const [paymentReceiptError, setPaymentReceiptError] = useState(false);
  const paymentHistory = useManualPaymentHistory(
    invoiceId,
    canRead && canReadPayments,
  );
  const customerDocument = useRevenueDocument(invoiceId, canRead);
  const postingPreview = usePostingPreview(invoiceId, canRead);
  const mutationError =
    mutations.issue.error ??
    mutations.credit.error ??
    mutations.writeOff.error ??
    mutations.void.error ??
    mutations.manualPayment.error;
  if (!canRead)
    return (
      <Alert variant="danger">
        You are not authorized to view this Invoice.
      </Alert>
    );
  if (invoice.isPending) return <Spinner label="Loading Invoice" />;
  if (invoice.isError || !invoice.data)
    return <Alert variant="danger">Invoice could not be loaded.</Alert>;
  return (
    <div className="mx-auto max-w-3xl space-y-5">
      {officeDetail.data && (
        <Link
          className="inline-flex min-h-11 items-center font-semibold text-action-primary hover:underline"
          to={`/customers/${officeDetail.data.customer_id}`}
        >
          ← Back to Customer
        </Link>
      )}
      <InvoiceSummary invoice={invoice.data} />
      {(officeDetail.isError || customerBalance.isError) && (
        <Alert variant="warning">
          Some receivable evidence is unavailable or stale. The Invoice remains
          authoritative; refresh before relying on Customer balance or AR
          activity.
        </Alert>
      )}
      {officeDetail.data && (
        <Card>
          <CardHeader>
            <CardTitle>Commercial context</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-content-muted">Customer</dt>
                <dd>
                  <Link
                    className="font-semibold text-action-primary"
                    to={`/customers/${officeDetail.data.customer_id}`}
                  >
                    {officeDetail.data.customer_display_name}
                  </Link>{" "}
                  · {officeDetail.data.customer_number}
                </dd>
              </div>
              <div>
                <dt className="text-content-muted">Service location</dt>
                <dd>{officeDetail.data.service_location_label}</dd>
              </div>
              <div>
                <dt className="text-content-muted">Authorized work</dt>
                <dd>
                  {officeDetail.data.job_id ? (
                    <Link
                      className="font-semibold text-action-primary"
                      to={`/jobs/${officeDetail.data.job_id}`}
                    >
                      {officeDetail.data.job_number}
                    </Link>
                  ) : (
                    <span>{officeDetail.data.job_number}</span>
                  )}
                  {officeDetail.data.estimate_id
                    ? " · accepted Estimate snapshot retained"
                    : " · direct billing evidence retained"}
                </dd>
              </div>
              <div>
                <dt className="text-content-muted">Terms and due state</dt>
                <dd>
                  {officeDetail.data.terms} · due {officeDetail.data.due_date}
                  {officeDetail.data.age_days > 0
                    ? ` · ${officeDetail.data.age_days} days overdue`
                    : ""}
                </dd>
              </div>
              <div>
                <dt className="text-content-muted">Last balance activity</dt>
                <dd>
                  {humanizeCommercialState(
                    officeDetail.data.last_ar_activity_type,
                  )}
                </dd>
              </div>
              <div>
                <dt className="text-content-muted">Delivery</dt>
                <dd>Not asserted by Invoice authority</dd>
              </div>
            </dl>
          </CardContent>
        </Card>
      )}
      {customerDocument.data && (
        <Card>
          <CardHeader>
            <CardTitle>Customer-facing Invoice document</CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <p className="text-xl font-bold">
                  {customerDocument.data.document_number}
                </p>
                <p>{customerDocument.data.customer_name}</p>
                <p className="text-sm text-content-muted">
                  {customerDocument.data.service_location}
                </p>
              </div>
              <Button variant="secondary" onClick={() => window.print()}>
                Print / save document
              </Button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[560px] text-sm">
                <thead>
                  <tr className="border-b border-stroke text-left">
                    <th>Description</th>
                    <th>Quantity</th>
                    <th>Unit price</th>
                    <th>Total</th>
                  </tr>
                </thead>
                <tbody>
                  {customerDocument.data.lines.map((line) => (
                    <tr className="border-b border-stroke" key={line.position}>
                      <td className="py-2">
                        <strong>{line.title}</strong>
                        <span className="block text-content-muted">
                          {line.description}
                        </span>
                      </td>
                      <td>{line.quantity}</td>
                      <td>{line.unit_price}</td>
                      <td>
                        {line.line_total} {customerDocument.data.currency}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <dl className="ml-auto grid max-w-xs grid-cols-2 gap-2 text-right text-sm">
              <dt>Subtotal</dt>
              <dd>{customerDocument.data.subtotal_amount}</dd>
              <dt>Discount</dt>
              <dd>−{customerDocument.data.discount_amount}</dd>
              <dt>Tax</dt>
              <dd>{customerDocument.data.tax_amount}</dd>
              <dt className="font-bold">Total</dt>
              <dd className="font-bold">
                {customerDocument.data.total_amount}{" "}
                {customerDocument.data.currency}
              </dd>
              <dt>Open</dt>
              <dd>{customerDocument.data.open_amount}</dd>
            </dl>
            <p className="text-xs text-content-muted">
              Document SHA-256 {customerDocument.data.document_digest} ·{" "}
              {customerDocument.data.evidence_notice}
            </p>
          </CardContent>
        </Card>
      )}
      {postingPreview.data && (
        <Card>
          <CardHeader>
            <CardTitle>Accounting posting preview</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <Alert
              variant={postingPreview.data.balanced ? "success" : "danger"}
            >
              {postingPreview.data.balanced
                ? "Preview debits and credits balance."
                : "Preview is not balanced and cannot proceed."}{" "}
              No journal has been posted.
            </Alert>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[540px] text-sm">
                <thead>
                  <tr className="text-left">
                    <th>Account role</th>
                    <th>Debit</th>
                    <th>Credit</th>
                    <th>Source</th>
                  </tr>
                </thead>
                <tbody>
                  {postingPreview.data.lines.map((line, index) => (
                    <tr
                      className="border-t border-stroke"
                      key={`${line.account_role}-${index}`}
                    >
                      <td className="py-2">
                        {line.account_role.replaceAll("_", " ")}
                      </td>
                      <td>{line.debit}</td>
                      <td>{line.credit}</td>
                      <td>{line.source.replaceAll("_", " ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <ul className="text-xs text-content-muted">
              {postingPreview.data.reconciliation_exceptions.map((item) => (
                <li key={item}>• {item}</li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}
      {customerBalance.data && (
        <Card>
          <CardHeader>
            <CardTitle>Customer receivable position</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="grid gap-3 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-content-muted">Open balance</dt>
                <dd className="font-bold">
                  {customerBalance.data.open_balance}{" "}
                  {customerBalance.data.currency}
                </dd>
              </div>
              <div>
                <dt className="text-content-muted">Applied Payment evidence</dt>
                <dd>
                  {customerBalance.data.applied_payment_total}{" "}
                  {customerBalance.data.currency}
                </dd>
              </div>
              <div>
                <dt className="text-content-muted">
                  Unapplied receipt evidence
                </dt>
                <dd>
                  {customerBalance.data.unapplied_receipt_total}{" "}
                  {customerBalance.data.currency}
                </dd>
              </div>
            </dl>
            <p className="mt-3 text-xs text-content-muted">
              Payment evidence is not bank settlement or cash. This projection
              includes admitted native ACP authority only.
            </p>
          </CardContent>
        </Card>
      )}
      <Card>
        <CardHeader>
          <CardTitle>Where this transaction appears</CardTitle>
        </CardHeader>
        <CardContent>
          <dl className="grid gap-3 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-content-muted">Invoice balance</dt>
              <dd>
                {invoice.data.open_amount} {invoice.data.currency} remains due.
              </dd>
            </div>
            <div>
              <dt className="text-content-muted">Applied receipt</dt>
              <dd>
                {customerBalance.data
                  ? `${customerBalance.data.applied_payment_total} ${customerBalance.data.currency} is applied in the Customer view.`
                  : "Refresh the Customer balance to read applied receipt evidence."}
              </dd>
            </div>
            <div>
              <dt className="text-content-muted">Bank or cash</dt>
              <dd>Not confirmed by this office record.</dd>
            </div>
            <div>
              <dt className="text-content-muted">Job revenue</dt>
              <dd>
                Linked to the authorized work shown above; no external
                accounting posting is claimed here.
              </dd>
            </div>
            <div>
              <dt className="text-content-muted">Job cost</dt>
              <dd>
                Review materials and labor on the linked Job; this Invoice does
                not invent cost data.
              </dd>
            </div>
          </dl>
          <p className="mt-3 text-xs text-content-muted">
            This readback explains the operational effect without requiring
            journal-entry knowledge.
          </p>
        </CardContent>
      </Card>
      {canReadPayments && (
        <Card>
          <CardHeader>
            <CardTitle>Office payment history</CardTitle>
          </CardHeader>
          <CardContent>
            {paymentHistory.isError ? (
              <Alert variant="warning">
                Payment history is unavailable. Do not treat this as no
                payments.
              </Alert>
            ) : paymentHistory.isPending ? (
              <Spinner label="Loading payment history" />
            ) : paymentHistory.data?.length ? (
              <ul className="space-y-2 text-sm">
                {paymentHistory.data.map((payment) => (
                  <li
                    key={payment.id}
                    className="rounded-lg border border-stroke p-3"
                  >
                    <strong>
                      {payment.amount} {payment.currency}
                    </strong>{" "}
                    · {humanizeCommercialState(payment.payment_method)} ·
                    reference {payment.reference_label}
                    <span className="block text-xs text-content-muted">
                      Recorded {new Date(payment.occurred_at).toLocaleString()}{" "}
                      · settlement not confirmed · Accounting readback:{" "}
                      {accountingReadbackLabel(
                        payment.accounting_state === "not_posted"
                          ? "pending"
                          : payment.accounting_state,
                      )}
                    </span>
                    <Button
                      className="mt-2 print:hidden"
                      type="button"
                      variant="outline"
                      onClick={() => {
                        setPaymentReceiptError(false);
                        void getPaymentReceiptDocument(invoiceId, payment.id)
                          .then(setPaymentReceipt)
                          .catch(() => setPaymentReceiptError(true));
                      }}
                    >
                      Open customer receipt
                    </Button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-content-muted">
                No office payment evidence recorded.
              </p>
            )}
            {paymentReceiptError && (
              <Alert variant="warning">
                The payment receipt could not be loaded. Refresh before
                retrying.
              </Alert>
            )}
            {paymentReceipt && (
              <section className="mt-4 space-y-3 rounded-lg border-2 border-red-600 bg-surface p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <p className="text-xs uppercase tracking-wide text-content-muted">
                      Customer payment receipt
                    </p>
                    <h2 className="text-xl font-semibold">
                      {paymentReceipt.document_number}
                    </h2>
                  </div>
                  <Button
                    className="print:hidden"
                    type="button"
                    variant="outline"
                    onClick={() => window.print()}
                  >
                    Print receipt
                  </Button>
                </div>
                <dl className="grid gap-2 text-sm sm:grid-cols-2">
                  <div>
                    <dt className="text-content-muted">Customer</dt>
                    <dd>{paymentReceipt.customer_name}</dd>
                  </div>
                  <div>
                    <dt className="text-content-muted">Invoice</dt>
                    <dd>{paymentReceipt.invoice_number}</dd>
                  </div>
                  <div>
                    <dt className="text-content-muted">Amount</dt>
                    <dd>
                      {paymentReceipt.amount} {paymentReceipt.currency}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-content-muted">Reference</dt>
                    <dd>{paymentReceipt.reference_label}</dd>
                  </div>
                </dl>
                <p className="text-xs text-content-muted">
                  {paymentReceipt.evidence_notice}
                </p>
                <p className="break-all text-xs text-content-muted">
                  Receipt evidence digest: {paymentReceipt.document_digest}
                </p>
              </section>
            )}
          </CardContent>
        </Card>
      )}
      <Link
        className="inline-flex min-h-11 items-center justify-center rounded-md bg-action-secondary px-ui-4 text-sm font-semibold text-content hover:brightness-110"
        to={`/lia?contextDomain=invoicing&contextId=${encodeURIComponent(invoice.data.id)}`}
      >
        Ask LIA about this Invoice
      </Link>
      {mutationError && (
        <Alert variant="danger">
          The Invoice could not be updated. Refresh and verify its current state
          before retrying.
        </Alert>
      )}
      {invoice.data.status === "draft" && canIssue && (
        <Button
          loading={mutations.issue.isPending}
          onClick={() =>
            void mutations.issue.mutateAsync({
              id: invoice.data.id,
              input: {
                branch_id: invoice.data.branch_id,
                expected_version: invoice.data.version,
                idempotency_key: crypto.randomUUID(),
                occurred_at: new Date().toISOString(),
              },
            })
          }
        >
          Issue Invoice
        </Button>
      )}
      {canRecordManualPayment &&
        ["issued", "partially_paid", "adjusted"].includes(
          invoice.data.status,
        ) && (
          <Card>
            <CardHeader>
              <CardTitle>Record manual payment</CardTitle>
            </CardHeader>
            <CardContent>
              <form
                className="grid gap-3 sm:grid-cols-2"
                onSubmit={(event) => {
                  event.preventDefault();
                  void mutations.manualPayment
                    .mutateAsync({
                      id: invoice.data.id,
                      input: {
                        branch_id: invoice.data.branch_id,
                        expected_version: invoice.data.version,
                        idempotency_key: crypto.randomUUID(),
                        occurred_at: new Date().toISOString(),
                        amount: manualPayment.amount,
                        payment_method: manualPayment.method,
                        reference: manualPayment.reference,
                      },
                    })
                    .then(() =>
                      setManualPayment({
                        amount: "",
                        method: "check",
                        reference: "",
                      }),
                    );
                }}
              >
                <Input
                  aria-label="Manual payment amount"
                  required
                  type="number"
                  min="0.01"
                  step="0.01"
                  max={invoice.data.open_amount}
                  value={manualPayment.amount}
                  onChange={(event) =>
                    setManualPayment({
                      ...manualPayment,
                      amount: event.target.value,
                    })
                  }
                />
                <label className="grid gap-1 text-sm">
                  <span>Payment method</span>
                  <select
                    aria-label="Manual payment method"
                    className="rounded-lg border border-stroke bg-surface px-3 py-2"
                    value={manualPayment.method}
                    onChange={(event) =>
                      setManualPayment({
                        ...manualPayment,
                        method: event.target.value as ManualPaymentMethod,
                      })
                    }
                  >
                    <option value="cash">Cash</option>
                    <option value="check">Check</option>
                    <option value="ach_external">
                      Externally verified ACH evidence
                    </option>
                    <option value="card_external">
                      Externally verified card evidence
                    </option>
                    <option value="other_manual">Other manual evidence</option>
                  </select>
                </label>
                <Input
                  aria-label="Payment reference"
                  required
                  maxLength={80}
                  value={manualPayment.reference}
                  onChange={(event) =>
                    setManualPayment({
                      ...manualPayment,
                      reference: event.target.value,
                    })
                  }
                />
                <Button
                  type="submit"
                  loading={mutations.manualPayment.isPending}
                >
                  Record and apply payment
                </Button>
                <p className="text-xs text-content-muted sm:col-span-2">
                  This records office-observed payment evidence and reduces the
                  Invoice balance. ACH and card choices require evidence from an
                  independently authorized processor. No choice charges a card,
                  debits a bank, or claims settlement, QBO posting, or
                  Accounting treatment.
                </p>
              </form>
            </CardContent>
          </Card>
        )}
      {canCollectPayments &&
        ["issued", "partially_paid", "adjusted"].includes(
          invoice.data.status,
        ) && (
          <Card>
            <CardHeader>
              <CardTitle>Secure card or ACH payment</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              {merchantReadiness.isPending ? (
                <Spinner label="Checking merchant readiness" />
              ) : !merchantReadiness.data?.credentials_ready ? (
                <Alert variant="warning">
                  A tenant merchant account and protected sandbox credentials
                  must be admitted before a secure payment link can be created.
                </Alert>
              ) : (
                <>
                  <p className="text-sm text-content-muted">
                    The customer enters card or bank details only on the
                    processor-hosted page. TwelveHats never receives or stores
                    a card number, CVV, or bank account number.
                  </p>
                  <Input
                    aria-label="Secure payment amount"
                    type="number"
                    min="0.01"
                    max={invoice.data.open_amount}
                    step="0.01"
                    placeholder={`Up to ${invoice.data.open_amount} ${invoice.data.currency}`}
                    value={hostedAmount}
                    onChange={(event) => setHostedAmount(event.target.value)}
                  />
                  <Button
                    loading={hostedCheckout.isPending}
                    disabled={
                      Boolean(hostedAmount) &&
                      (!Number.isFinite(Number(hostedAmount)) ||
                        Number(hostedAmount) <= 0 ||
                        Number(hostedAmount) > Number(invoice.data.open_amount))
                    }
                    onClick={() => {
                      setCheckoutUrl(null);
                      void hostedCheckout
                        .mutateAsync({
                          branch_id: invoice.data.branch_id,
                          customer_id: invoice.data.customer_id,
                          invoice_id: invoice.data.id,
                          amount: hostedAmount || invoice.data.open_amount,
                          currency: invoice.data.currency,
                          accepted_methods:
                            merchantReadiness.data?.accepted_methods.includes(
                              "ach",
                            )
                              ? ["card", "ach"]
                              : ["card"],
                          idempotency_key: crypto.randomUUID(),
                        })
                        .then((checkout) =>
                          setCheckoutUrl(checkout.checkout_url),
                        );
                    }}
                  >
                    Create one-time secure payment link
                  </Button>
                  {checkoutUrl && (
                    <a
                      className="inline-flex min-h-11 items-center rounded-md bg-action-primary px-4 text-sm font-semibold text-content-inverse"
                      href={checkoutUrl}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Open processor-hosted checkout
                    </a>
                  )}
                  {hostedCheckout.isError && (
                    <Alert variant="danger">
                      The processor did not confirm the payment link. Do not
                      retry with a new key until reconciliation is reviewed.
                    </Alert>
                  )}
                </>
              )}
            </CardContent>
          </Card>
        )}
      {canAdjust &&
        !["paid", "voided", "cancelled"].includes(invoice.data.status) && (
          <Card>
            <CardHeader>
              <CardTitle>Governed adjustment</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <p className="text-sm text-content-muted">
                Credits and write-offs append AR evidence; they never rewrite
                the issued Invoice.
              </p>
              <div className="grid gap-3 sm:grid-cols-2">
                <Input
                  aria-label="Adjustment amount"
                  type="number"
                  min="0.01"
                  step="0.01"
                  value={adjustment.amount}
                  onChange={(event) =>
                    setAdjustment({ ...adjustment, amount: event.target.value })
                  }
                />
                <Input
                  aria-label="Adjustment reason"
                  value={adjustment.reason}
                  onChange={(event) =>
                    setAdjustment({ ...adjustment, reason: event.target.value })
                  }
                />
              </div>
              <div className="flex flex-wrap gap-2">
                <Button
                  disabled={
                    !adjustment.amount ||
                    !adjustment.reason ||
                    mutations.credit.isPending
                  }
                  onClick={() =>
                    void mutations.credit.mutateAsync({
                      id: invoice.data.id,
                      input: {
                        branch_id: invoice.data.branch_id,
                        expected_version: invoice.data.version,
                        idempotency_key: crypto.randomUUID(),
                        occurred_at: new Date().toISOString(),
                        amount: adjustment.amount,
                        reason_code: adjustment.reason,
                      },
                    })
                  }
                >
                  Apply credit
                </Button>
                <Button
                  variant="secondary"
                  disabled={
                    !adjustment.amount ||
                    !adjustment.reason ||
                    mutations.writeOff.isPending
                  }
                  onClick={() =>
                    void mutations.writeOff.mutateAsync({
                      id: invoice.data.id,
                      input: {
                        branch_id: invoice.data.branch_id,
                        expected_version: invoice.data.version,
                        idempotency_key: crypto.randomUUID(),
                        occurred_at: new Date().toISOString(),
                        amount: adjustment.amount,
                        reason_code: adjustment.reason,
                      },
                    })
                  }
                >
                  Record write-off
                </Button>
              </div>
            </CardContent>
          </Card>
        )}
    </div>
  );
}
