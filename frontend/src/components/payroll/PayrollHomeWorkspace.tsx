import { Link } from "react-router";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../../ui";

type Props = {
  attentionCount: number;
  historyReady: boolean;
};

export function PayrollHomeWorkspace({ attentionCount, historyReady }: Props) {
  const attention = attentionCount === 0
    ? "Beacon: payroll information is on file"
    : `Beacon: ${attentionCount} employee${attentionCount === 1 ? " needs" : "s need"} payroll information`;
  const history = historyReady
    ? "Luminary: historical payroll is reconciled"
    : "Luminary: historical payroll can be reviewed when ready";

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
          {attentionCount > 0 && <Link className="font-semibold text-action-primary underline" to="/payroll#this-weeks-payroll">Review missing information</Link>}
        </CardContent>
      </Card>
    </div>
  );
}
