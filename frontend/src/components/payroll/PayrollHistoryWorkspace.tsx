import { Link } from "react-router";
import type { HistoricalPayrollPage } from "../../api/payroll";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Spinner } from "../../ui";
import { HistoricalPayrollImport } from "./HistoricalPayrollImport";

type Props = {
  data: HistoricalPayrollPage | undefined;
  isPending: boolean;
  isError: boolean;
  canRecordPreviouslyPaid: boolean;
  onPrevious: () => void;
  onNext: () => void;
};

export function PayrollHistoryWorkspace({ data, isPending, isError, canRecordPreviouslyPaid, onPrevious, onNext }: Props) {
  return (
    <div className="space-y-5" aria-label="Payroll history workspace">
      <Card className="!border-2 !border-[#C01529]" id="historical-payroll">
        <CardHeader>
          <CardTitle>Payroll History</CardTitle>
          <CardDescription>Review payroll that was already paid, then reconcile it separately from native TwelveHats payroll.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 rounded-lg border border-stroke p-4 text-sm md:grid-cols-3">
            <div><strong>QuickBooks historical payroll</strong><span className="block text-content-muted">Last workweek ended August 28, 2026; paid September 4, 2026.</span></div>
            <div><strong>Previously paid manual payroll</strong><span className="block text-content-muted">Record checks already issued without creating duplicate payments or wages.</span></div>
            <div><strong>Native TwelveHats payroll</strong><span className="block text-content-muted">Prepare the next pay period separately from historical reconciliation.</span><Link className="mt-1 inline-block font-semibold text-action-primary underline" to="/payroll#this-weeks-payroll">Open this week&apos;s payroll</Link></div>
          </div>
          {canRecordPreviouslyPaid && <Link className="font-semibold text-action-primary underline" to="#historical-payroll-import">Record previously paid payroll</Link>}
          {isPending && <Spinner label="Loading payroll history" />}
          {isError && <Alert variant="danger">Historical payroll could not be loaded. No payroll value was inferred or changed.</Alert>}
          {data && <>
            <div className="grid gap-3 sm:grid-cols-3">
              <div><span className="block text-sm text-content-muted">Recovered checks</span><strong className="text-xl">{data.total}</strong></div>
              <div><span className="block text-sm text-content-muted">Source gross</span><strong className="text-xl">${data.aggregate_gross}</strong></div>
              <div><span className="block text-sm text-content-muted">Source net</span><strong className="text-xl">${data.aggregate_net}</strong></div>
            </div>
            {data.records.length ? <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="border-b border-stroke"><th className="py-2">Pay date</th><th>Employee</th><th>Gross</th><th>Net</th><th>Identity</th></tr></thead><tbody>{data.records.map((record) => <tr className="border-b border-stroke" key={record.id}><td className="py-2">{record.pay_date ?? "Date unavailable"}</td><td>{record.employee_name}<span className="block text-content-muted">{record.employee_number ?? "Historical identity only"}</span></td><td>{record.gross_wages === null ? "Unavailable" : `$${record.gross_wages}`}</td><td>{record.net_wages === null ? "Unavailable" : `$${record.net_wages}`}</td><td className="capitalize">{record.identity_state.toLowerCase().replaceAll("_", " ")}</td></tr>)}</tbody></table></div> : <p className="text-content-muted">No historical paycheck rows have been admitted for this Company.</p>}
            {data.total > data.limit && <div className="flex items-center justify-between gap-3"><Button disabled={data.offset === 0} onClick={onPrevious} type="button" variant="secondary">Previous</Button><span className="text-sm text-content-muted">{data.offset + 1}–{Math.min(data.offset + data.records.length, data.total)} of {data.total}</span><Button disabled={data.offset + data.records.length >= data.total} onClick={onNext} type="button" variant="secondary">Next</Button></div>}
            <details><summary className="cursor-pointer font-semibold">Employee reconciliation ({data.identity_reconciliation.length} historical identities)</summary><div className="mt-3 overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="border-b border-stroke"><th className="py-2">Historical identity</th><th>Employee association</th><th>Checks</th><th>Gross</th><th>Net</th><th>2026 gross</th><th>Taxes / deductions</th></tr></thead><tbody>{data.identity_reconciliation.map((identity) => <tr className="border-b border-stroke" key={identity.source_identity}><td className="py-2">{identity.source_name}<span className="block text-content-muted capitalize">{identity.identity_state.toLowerCase().replaceAll("_", " ")}</span></td><td>{identity.employee_name ?? "Unmatched — preserved"}<span className="block text-content-muted">{identity.employee_number ?? identity.resolution_reason.replaceAll("_", " ")}</span></td><td>{identity.paycheck_count}</td><td>${identity.gross_wages}</td><td>${identity.net_wages}</td><td>${identity.gross_wages_2026}</td><td>{identity.employee_taxes === null && identity.employer_taxes === null && identity.deductions === null ? "Unavailable in labeled source" : `Employee tax ${identity.employee_taxes ?? "—"} · Employer tax ${identity.employer_taxes ?? "—"} · Deductions ${identity.deductions ?? "—"}`}</td></tr>)}</tbody></table></div></details>
            <Alert variant="information">Tax, deduction, and YTD values are shown only when a labeled protected source supports the employee identity. Unknown values remain held for review.</Alert>
          </>}
        </CardContent>
      </Card>
      {canRecordPreviouslyPaid && <HistoricalPayrollImport />}
    </div>
  );
}
