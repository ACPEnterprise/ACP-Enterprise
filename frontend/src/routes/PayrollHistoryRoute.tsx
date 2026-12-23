import { useState } from "react";
import { Link } from "react-router";
import { useHasPermission } from "../auth";
import { useHistoricalPayroll } from "../hooks/usePayroll";
import { PayrollCutoverReview } from "../components/payroll/PayrollCutoverReview";
import { PayrollHistoryWorkspace } from "../components/payroll/PayrollHistoryWorkspace";
import { Alert, Spinner } from "../ui";

export function PayrollHistoryRoute() {
  const [offset, setOffset] = useState(0);
  const canRead = useHasPermission("COMPANY_PAYROLL_REPORTING_READ");
  const canRecordPreviouslyPaid = useHasPermission("COMPANY_PAYROLL_CUTOVER_READ");
  const history = useHistoricalPayroll(canRead, offset);
  if (!canRead) return <Alert variant="danger">You are not authorized to view Payroll History.</Alert>;
  if (history.isPending) return <Spinner label="Loading Payroll History" />;
  if (history.isError || !history.data) return <Alert variant="danger">Payroll History is unavailable. No payroll value was inferred or changed.</Alert>;
  return <div className="mx-auto max-w-7xl space-y-6 pb-12">
    <header>
      <h1 className="text-2xl font-bold sm:text-3xl">Payroll History</h1>
      <Link className="mt-2 inline-block font-semibold text-action-primary underline" to="/payroll">← Payroll home</Link>
    </header>
    <PayrollHistoryWorkspace
      data={history.data}
      isPending={history.isPending}
      isError={history.isError}
      canRecordPreviouslyPaid={canRecordPreviouslyPaid}
      onPrevious={() => setOffset(Math.max(0, offset - history.data!.limit))}
      onNext={() => setOffset(offset + history.data!.limit)}
    />
    {canRecordPreviouslyPaid && <PayrollCutoverReview />}
  </div>;
}
