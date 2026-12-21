import { Link } from "react-router";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../../ui";

type Props = {
  attentionCount: number;
  historyReady: boolean;
  populationLoaded: boolean;
  historyRecordCount: number | null;
};

export function PayrollHomeWorkspace({ attentionCount, historyReady, populationLoaded, historyRecordCount }: Props) {
  const attention = !populationLoaded
    ? "Beacon: employee payroll population is unavailable"
    : attentionCount === 0
    ? "Beacon: payroll information is on file"
    : `Beacon: ${attentionCount} employee${attentionCount === 1 ? " needs" : "s need"} payroll information`;
  const history = historyReady
    ? "Luminary: historical payroll is reconciled"
    : historyRecordCount === null
      ? "Luminary: historical payroll availability is unknown"
      : historyRecordCount > 0
        ? "Luminary: historical payroll is preserved for reconciliation"
        : "Luminary: no historical payroll has been admitted; recovery review is required";

  return (
    <div className="space-y-4" aria-label="Payroll home">
      <section className="grid gap-4 md:grid-cols-3" aria-label="Payroll primary functions">
        <Card className="h-full !border-2 !border-[#C01529]">
          <CardHeader><CardTitle>Company Payroll Policy</CardTitle><CardDescription>Review the approved rules for this company.</CardDescription></CardHeader>
          <CardContent><Link className="font-semibold text-action-primary underline" to="/payroll#payroll-policy-setup">Open policy</Link></CardContent>
        </Card>
        <Card className="h-full !border-2 !border-[#C01529]">
          <CardHeader><CardTitle>This Week&apos;s Payroll</CardTitle><CardDescription>Prepare, review and approve the current pay period.</CardDescription></CardHeader>
          <CardContent><Link className="font-semibold text-action-primary underline" to="/payroll#this-weeks-payroll">Open payroll</Link></CardContent>
        </Card>
        <Card className="h-full !border-2 !border-[#C01529]">
          <CardHeader><CardTitle>Payroll History</CardTitle><CardDescription>Review checks already paid or record manual payroll.</CardDescription></CardHeader>
          <CardContent><Link className="font-semibold text-action-primary underline" to="/payroll#historical-payroll">Open history</Link></CardContent>
        </Card>
      </section>
      <Card className="!border-2 !border-[#C01529]" id="lia-payroll-summary">
        <CardContent className="flex flex-wrap items-center justify-between gap-3 py-3">
          <p className="font-semibold">LIA | {attention} | {history}</p>
          {!populationLoaded || attentionCount > 0
            ? <Link className="font-semibold text-action-primary underline" to="/payroll#this-weeks-payroll">Review payroll information</Link>
            : !historyReady && <Link className="font-semibold text-action-primary underline" to="/payroll#historical-payroll">Review historical recovery</Link>}
        </CardContent>
      </Card>
    </div>
  );
}
