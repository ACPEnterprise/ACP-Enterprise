import { Link } from "react-router";
import { useState, type FormEvent } from "react";

import { useHasPermission } from "../../auth";
import { usePayrollRunActions } from "../../hooks/usePayroll";
import type { PayrollOperatingRegister, PayrollPeriodEmployee, PayrollPeriodOperations } from "../../api/payroll";
import type { PayPeriod } from "../../api/timekeeping";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle } from "../../ui";

type Props = {
  period: PayrollPeriodOperations | undefined;
  registers: PayrollOperatingRegister[];
  payPeriods: PayPeriod[];
  selectedPayPeriodId: string | null;
  onSelectPayPeriod: (id: string) => void;
  onOpenAdministration: (id: string) => void;
  historyReady?: boolean;
};

const money = (value: string | null | undefined) => value == null ? "—" : `$${value}`;
const hours = (minutes: number | null | undefined) => minutes == null ? "—" : (minutes / 60).toFixed(2);
const earningValue = (employee: PayrollOperatingRegister["members"][number] | undefined, terms: string[]) => {
  const item = employee?.earnings?.find((earning) => {
    const category = String(earning.category ?? earning.kind ?? earning.component_type ?? "").toLowerCase();
    return terms.some((term) => category.includes(term));
  });
  return item ? money(String(item.amount ?? item.calculated_amount ?? item.total ?? "")) : "—";
};

function SetupStatus({ employee }: { employee: PayrollPeriodEmployee }) {
  const missing = employee.exception_codes.length > 0 || employee.compensation_readiness !== "READY" || employee.withholding_readiness !== "READY";
  return <span className={missing ? "font-semibold text-red-700" : "font-semibold text-emerald-700"}>{missing ? "Needs information" : "Ready"}</span>;
}

function RunReview({ register }: { register: PayrollOperatingRegister }) {
  const actions = usePayrollRunActions();
  const canCalculate = useHasPermission("COMPANY_PAYROLL_CALCULATION_EXECUTE");
  const canReview = useHasPermission("COMPANY_PAYROLL_RUN_REVIEW");
  const canApprove = useHasPermission("COMPANY_PAYROLL_RUN_APPROVE");
  const canClose = canApprove;
  const canManagePaperChecks = useHasPermission("COMPANY_PAYROLL_PAYMENT_INSTRUCTION_MANAGE");
  const [paperCheckMessage, setPaperCheckMessage] = useState("");
  const hasCalculatedMember = register.members.some((member) => member.calculation_digest != null);
  const issuePaperCheck = async (event: FormEvent<HTMLFormElement>, employeeId: string) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setPaperCheckMessage("");
    try {
      await actions.issuePaperCheck.mutateAsync({
        runId: register.run_id,
        body: {
          employee_id: employeeId,
          check_number: String(data.get("check_number")),
          issue_date: String(data.get("issue_date")),
          idempotency_key: crypto.randomUUID(),
        },
      });
      setPaperCheckMessage("Paper-check record saved. No direct deposit, payment, filing, or provider action was performed.");
      event.currentTarget.reset();
    } catch {
      setPaperCheckMessage("The paper-check record was not saved. Confirm approval, check number, date, and payment authority.");
    }
  };
  return (
    <Card className="border-2 border-[#C01529]" id="payroll-review">
      <CardHeader>
        <CardTitle>Review this payroll</CardTitle>
        <CardDescription>{register.period_start} – {register.period_end} · pay date {register.payday}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap gap-2">
          {canCalculate && <Button size="small" variant="outline" disabled={actions.calculate.isPending || register.lifecycle === "approved" || register.lifecycle === "closed"} onClick={() => void actions.calculate.mutateAsync({ runId: register.run_id, idempotencyKey: crypto.randomUUID() })}>Calculate payroll</Button>}
          {canReview && <Button size="small" variant="outline" disabled={actions.review.isPending || !(register.lifecycle === "assembled" && hasCalculatedMember)} onClick={() => void actions.review.mutateAsync({ runId: register.run_id, reason: "Payroll preparer reviewed the worksheet" })}>Send for review</Button>}
          {canReview && register.lifecycle === "under_review" && <Button size="small" variant="outline" disabled={actions.acceptReview.isPending} onClick={() => void actions.acceptReview.mutateAsync({ runId: register.run_id, reason: "Payroll review accepted" })}>Accept review</Button>}
          {canApprove && <Button size="small" disabled={actions.approve.isPending || register.lifecycle !== "reviewed" || register.review_state !== "accepted"} onClick={() => void actions.approve.mutateAsync({ runId: register.run_id, reason: "Approver approved payroll" })}>Approve payroll</Button>}
          {canClose && <Button size="small" variant="outline" disabled={actions.close.isPending || register.lifecycle !== "approved"} onClick={() => void actions.close.mutateAsync({ runId: register.run_id, reason: "Payroll review completed", idempotencyKey: crypto.randomUUID() })}>Complete payroll</Button>}
        </div>
        <div className="overflow-x-auto">
            <table className="w-full min-w-[1120px] text-left text-sm">
            <thead><tr className="border-b border-stroke"><th className="py-2">Employee</th><th>Regular</th><th>Overtime</th><th>Commission</th><th>Bonus</th><th>Gross pay</th><th>Taxes & deductions</th><th>Employer taxes</th><th>Net pay</th><th>Opening YTD</th><th>Preview</th></tr></thead>
            <tbody>{register.members.map((member) => <tr className="border-b border-stroke align-top" key={member.employee_id}>
              <td className="py-3 font-semibold">{member.employee_name}<span className="block text-xs font-normal text-content-muted">{member.employee_number}</span>{member.blockers?.length ? <span className="block text-xs font-semibold text-red-700">Needs information</span> : <span className="block text-xs font-semibold text-emerald-700">Ready</span>}</td>
              <td>{hours(member.regular_minutes)}</td><td>{hours(member.overtime_minutes)}</td><td>{earningValue(member, ["commission"])}</td><td>{earningValue(member, ["bonus"])}</td>
              <td>{money(member.gross)}</td><td>{money(member.employee_taxes)}{member.deductions ? ` · ${money(member.deductions)}` : ""}</td><td>{money(member.employer_liabilities)}</td><td className="font-semibold">{money(member.net_pay)}</td>
              <td><Link className="font-semibold text-action-primary underline" to={`/payroll?employee=${member.employee_id}#payroll-employee-${member.employee_id}`}>Verify in setup</Link></td><td><button type="button" className="font-semibold text-action-primary underline" onClick={() => document.getElementById(`paycheck-preview-${member.employee_id}`)?.scrollIntoView({ behavior: "smooth", block: "center" })}>View preview</button></td>
            </tr>)}</tbody>
          </table>
        </div>
        <p className="text-sm text-content-muted">Company totals · gross {money(register.members.reduce((sum, member) => sum + Number(member.gross ?? 0), 0).toFixed(2))} · net {money(register.members.reduce((sum, member) => sum + Number(member.net_pay ?? 0), 0).toFixed(2))}</p>
        {paperCheckMessage && <Alert variant="information">{paperCheckMessage}</Alert>}
        <div className="grid gap-3 md:grid-cols-2">
          {register.members.map((member) => <div className="rounded-lg border border-stroke p-3" id={`paycheck-preview-${member.employee_id}`} key={`preview-${member.employee_id}`}>
            <h4 className="font-semibold">{member.employee_name} paycheck preview</h4>
            <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-sm"><dt>Gross pay</dt><dd>{money(member.gross)}</dd><dt>Employee taxes</dt><dd>{money(member.employee_taxes)}</dd><dt>Deductions</dt><dd>{money(member.deductions)}</dd><dt>Net pay</dt><dd className="font-semibold">{money(member.net_pay)}</dd><dt>Employer taxes</dt><dd>{money(member.employer_liabilities)}</dd></dl>
            {canManagePaperChecks && register.lifecycle === "approved" && <form className="mt-3 grid gap-2 border-t border-stroke pt-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end" onSubmit={(event) => void issuePaperCheck(event, member.employee_id)}>
              <label>Check number<input className="block w-full" name="check_number" required /></label>
              <label>Issue date<input className="block w-full" name="issue_date" type="date" required /></label>
              <Button size="small" type="submit" disabled={actions.issuePaperCheck.isPending}>Record paper check</Button>
            </form>}
          </div>)}
        </div>
      </CardContent>
    </Card>
  );
}

export function NativePayrollWorkspace({ period, registers, payPeriods, selectedPayPeriodId, onSelectPayPeriod, onOpenAdministration, historyReady = false }: Props) {
  const canAssemble = useHasPermission("COMPANY_PAYROLL_RUN_ASSEMBLE");
  const actions = usePayrollRunActions();
  const employees = period?.employees ?? [];
  const register = registers[0];
  const attention = employees.filter((employee) => employee.exception_codes.length > 0 || employee.compensation_readiness !== "READY" || employee.withholding_readiness !== "READY");
  const liaMessage = `LIA | Beacon: ${attention.length ? `${attention.length} employee${attention.length === 1 ? "" : "s"} need payroll information` : "no missing employee information"} | Luminary: ${historyReady ? "history reconciled" : "historical weeks can be reconciled later"}`;
  const assemble = () => {
    if (!period || !selectedPayPeriodId) return;
    void actions.assemble.mutateAsync({
      pay_period_id: selectedPayPeriodId,
      employee_ids: employees.map((employee) => employee.employee_id),
      members: employees.map((employee) => ({ employee_id: employee.employee_id, disposition: "pending_calculation" as const })),
      currency: "USD",
    });
  };
  return <div className="space-y-5" aria-label="Native payroll workspace">
    <section className="grid gap-4 md:grid-cols-3" aria-label="Payroll primary functions">
      <Card className="border-2 border-[#C01529]"><CardHeader><CardTitle>Company Payroll Policy</CardTitle><CardDescription>Review the rules that pay this company.</CardDescription></CardHeader><CardContent><button type="button" className="font-semibold text-action-primary underline" onClick={() => onOpenAdministration("payroll-policy-setup")}>Open policy</button></CardContent></Card>
      <Card className="border-2 border-[#C01529]"><CardHeader><CardTitle>This Week&apos;s Payroll</CardTitle><CardDescription>Prepare, review and approve the current pay period.</CardDescription></CardHeader><CardContent><a className="font-semibold text-action-primary underline" href="#this-weeks-payroll">Open worksheet</a></CardContent></Card>
      <Card className="border-2 border-[#C01529]"><CardHeader><CardTitle>Payroll History</CardTitle><CardDescription>Review prior checks or reconcile manual weeks.</CardDescription></CardHeader><CardContent><button type="button" className="font-semibold text-action-primary underline" onClick={() => onOpenAdministration("historical-payroll")}>Open history</button></CardContent></Card>
    </section>
    <Card className="border-2 border-[#C01529]" id="lia-payroll-summary"><CardContent className="flex flex-wrap items-center justify-between gap-3 py-4"><p className="font-semibold">{liaMessage}</p>{attention.length > 0 && <Link className="font-semibold text-action-primary underline" to="#this-weeks-payroll">Review missing information</Link>}</CardContent></Card>
    <Card className="border-2 border-[#C01529]" id="this-weeks-payroll">
      <CardHeader><div className="flex flex-wrap items-center justify-between gap-3"><div><CardTitle>This Week&apos;s Payroll</CardTitle><CardDescription>Use the information already on file, fill only what is missing, then review every paycheck.</CardDescription></div><label className="text-sm font-semibold">Pay period<select aria-label="This week payroll period" className="ml-2 min-h-10 rounded-lg border border-stroke bg-surface px-2 font-normal" value={selectedPayPeriodId ?? ""} onChange={(event) => onSelectPayPeriod(event.target.value)}>{payPeriods.map((payPeriod) => <option key={payPeriod.id} value={payPeriod.id}>{payPeriod.period_start} – {payPeriod.period_end}</option>)}</select></label></div></CardHeader>
      <CardContent className="space-y-4">
        {!period && <Alert variant="warning">Choose a pay period to prepare payroll.</Alert>}
        {period && <>
          <div className="overflow-x-auto"><table className="w-full min-w-[1320px] text-left text-sm"><thead><tr className="border-b border-stroke"><th className="py-2">Employee</th><th>Pay</th><th>Regular hours</th><th>Overtime hours</th><th>Salary</th><th>Commission</th><th>Bonus</th><th>Gross pay</th><th>Taxes & deductions</th><th>Employer taxes</th><th>Net pay</th><th>Opening YTD</th><th>Setup</th></tr></thead><tbody>{employees.map((employee) => {
            const member = register?.members.find((item) => item.employee_id === employee.employee_id);
            return <tr className="border-b border-stroke align-top" key={employee.employee_id}><td className="py-3 font-semibold">{employee.display_name}<span className="block text-xs font-normal text-content-muted">{employee.employee_number}</span></td><td>{employee.compensation_readiness === "READY" ? "Ready" : "Needs setup"}</td><td>{hours(member?.regular_minutes ?? employee.regular_candidate_minutes)}</td><td>{hours(member?.overtime_minutes ?? employee.overtime_candidate_minutes)}</td><td>{member?.earnings?.some((earning) => String(earning.category ?? earning.kind ?? "").toLowerCase().includes("salary")) ? earningValue(member, ["salary"]) : "—"}</td><td>{earningValue(member, ["commission"])}</td><td>{earningValue(member, ["bonus"])}</td><td>{money(member?.gross)}</td><td>{money(member?.employee_taxes)}{member?.deductions ? ` · ${money(member.deductions)}` : ""}</td><td>{money(member?.employer_liabilities)}</td><td className="font-semibold">{money(member?.net_pay)}</td><td><Link className="font-semibold text-action-primary underline" to={`/payroll?employee=${employee.employee_id}&period=${selectedPayPeriodId}#payroll-employee-${employee.employee_id}`}>Verify in setup</Link></td><td><Link className="font-semibold text-action-primary underline" to={`/payroll?employee=${employee.employee_id}&period=${selectedPayPeriodId}#payroll-employee-${employee.employee_id}`}><SetupStatus employee={employee} /></Link></td></tr>;
          })}</tbody></table></div>
          <div className="flex flex-wrap items-center gap-3"><Button disabled={!canAssemble || actions.assemble.isPending || employees.length === 0 || employees.some((employee) => employee.exception_codes.includes("TIME_EVIDENCE_MISSING"))} onClick={assemble}>Prepare payroll</Button><Link className="font-semibold text-action-primary underline" to="/employees#timecard-operations">Review time</Link><span className="text-sm text-content-muted">Paper checks can be recorded after approval; direct deposit is not required.</span></div>
          {!register && <p className="text-sm text-content-muted">No paycheck preview exists yet. Prepare the worksheet after the missing employee information and approved time are complete.</p>}
        </>}
      </CardContent>
    </Card>
    {register && <RunReview register={register} />}
  </div>;
}
