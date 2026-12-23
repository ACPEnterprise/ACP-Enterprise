import { Link } from "react-router";
import { useState, type FormEvent } from "react";

import { useHasPermission } from "../../auth";
import { usePayrollRunActions } from "../../hooks/usePayroll";
import type { PayrollOperatingRegister, PayrollPeriodEmployee, PayrollPeriodEmployeeSelectionResponse, PayrollPeriodOperations } from "../../api/payroll";
import type { PayrollEmployeeSourceRegister } from "../../api/payroll";
import { PayrollEmployeeRegister } from "./PayrollEmployeeRegister";
import type { PayPeriod } from "../../api/timekeeping";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle } from "../../ui";

type Props = {
  period: PayrollPeriodOperations | undefined;
  registers: PayrollOperatingRegister[];
  payPeriods: PayPeriod[];
  selectedPayPeriodId: string | null;
  onSelectPayPeriod: (id: string) => void;
  historyReady?: boolean;
  issuedPaperChecks?: number;
  suggestedPeriod?: {
    period_start: string;
    period_end: string;
    processing_date: string;
    payday: string;
    pay_frequency: string;
  } | null;
  sourceRegister?: PayrollEmployeeSourceRegister;
  employeeSelection?: PayrollPeriodEmployeeSelectionResponse;
  onEmployeeSelectionChange?: (body: { employee_id: string; included: boolean; reason: string }) => void;
};

const money = (value: string | number | null | undefined) => value == null ? "—" : new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(Number(value));
const amount = (value: string | null | undefined) => Number(value ?? 0);
const hours = (minutes: number | null | undefined) => minutes == null ? "—" : (minutes / 60).toFixed(2);
const earningValue = (employee: PayrollOperatingRegister["members"][number] | undefined, terms: string[]) => {
  const item = employee?.earnings?.find((earning) => {
    const category = [earning.category, earning.kind, earning.component_type].filter(Boolean).join(" ").toLowerCase();
    return terms.some((term) => category.includes(term));
  });
  return item ? money(String(item.amount ?? item.calculated_amount ?? item.total ?? "")) : "—";
};
const earningRate = (employee: PayrollOperatingRegister["members"][number] | undefined) => {
  const item = employee?.earnings?.find((earning) => earning.rate != null && ["regular", "overtime_premium"].includes(String(earning.component_type ?? earning.kind ?? "").toLowerCase()));
  return item?.rate == null ? "—" : `${money(String(item.rate))} / hour`;
};

function SetupStatus({ employee }: { employee: PayrollPeriodEmployee }) {
  const missing = employee.exception_codes.length > 0 || employee.compensation_readiness !== "READY" || employee.withholding_readiness !== "READY";
  return <span className={missing ? "font-semibold text-red-700" : "font-semibold text-emerald-700"}>{missing ? "Needs information" : "Ready"}</span>;
}

function RunReview({ register, issuedPaperChecks = 0 }: { register: PayrollOperatingRegister; issuedPaperChecks?: number }) {
  const actions = usePayrollRunActions();
  const canCalculate = useHasPermission("COMPANY_PAYROLL_CALCULATION_EXECUTE");
  const canReview = useHasPermission("COMPANY_PAYROLL_RUN_REVIEW");
  const canApprove = useHasPermission("COMPANY_PAYROLL_RUN_APPROVE");
  const canClose = canApprove;
  const canManagePaperChecks = useHasPermission("COMPANY_PAYROLL_PAYMENT_INSTRUCTION_MANAGE");
  const [paperCheckMessage, setPaperCheckMessage] = useState("");
  const hasCalculatedMember = register.members.some((member) => member.calculation_digest != null);
  const totals = register.members.reduce((summary, member) => ({
    gross: summary.gross + amount(member.gross),
    taxes: summary.taxes + amount(member.employee_taxes),
    deductions: summary.deductions + amount(member.deductions),
    net: summary.net + amount(member.net_pay),
    employerTaxes: summary.employerTaxes + amount(member.employer_liabilities),
  }), { gross: 0, taxes: 0, deductions: 0, net: 0, employerTaxes: 0 });
  const payrollState = register.lifecycle === "closed" ? "COMPLETED" : register.lifecycle === "approved" ? "APPROVED" : register.lifecycle === "reviewed" ? "REVIEWED" : register.lifecycle === "under_review" ? "IN REVIEW" : register.lifecycle === "calculated" ? "CALCULATED" : "PREPARED";
  const checksRemaining = Math.max(0, register.members.length - issuedPaperChecks);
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
    <Card className="!border-2 !border-[#C01529]" id="payroll-review">
      <CardHeader>
        <CardTitle>Review this payroll</CardTitle>
        <CardDescription>{register.period_start} – {register.period_end} · pay date {register.payday} · Status: <strong>{payrollState}</strong></CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap gap-2">
          {canCalculate && <Button size="small" variant="outline" disabled={actions.calculate.isPending || register.lifecycle === "approved" || register.lifecycle === "closed"} onClick={() => void actions.calculate.mutateAsync({ runId: register.run_id, idempotencyKey: crypto.randomUUID() })}>Calculate payroll</Button>}
          {canReview && <Button size="small" variant="outline" disabled={actions.review.isPending || !(register.lifecycle === "assembled" && hasCalculatedMember)} onClick={() => void actions.review.mutateAsync({ runId: register.run_id, reason: "Payroll preparer reviewed the worksheet" })}>Send for review</Button>}
          {canReview && register.lifecycle === "under_review" && <Button size="small" variant="outline" disabled={actions.acceptReview.isPending} onClick={() => void actions.acceptReview.mutateAsync({ runId: register.run_id, reason: "Payroll review accepted" })}>Accept review</Button>}
          {canApprove && <Button size="small" disabled={actions.approve.isPending || register.lifecycle !== "reviewed" || register.review_state !== "accepted"} onClick={() => void actions.approve.mutateAsync({ runId: register.run_id, reason: "Approver approved payroll" })}>Approve payroll</Button>}
          {canClose && <Button size="small" variant="outline" disabled={actions.close.isPending || register.lifecycle !== "approved"} onClick={() => void actions.close.mutateAsync({ runId: register.run_id, reason: "Payroll review completed", idempotencyKey: crypto.randomUUID() })}>Complete payroll</Button>}
        </div>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-7" aria-label="Payroll totals">
          {[["Gross wages", totals.gross], ["Employee withholding", totals.taxes], ["Employee deductions", totals.deductions], ["Net pay", totals.net], ["Employer taxes", totals.employerTaxes], ["Total employer payroll cost", totals.gross + totals.employerTaxes], ["Checks remaining to be issued", checksRemaining]].map(([metric, value]) => <div className="rounded-lg border-2 border-[#C01529] p-3" key={String(metric)}><span className="block text-xs text-content-muted">{metric}</span><strong className="text-lg tabular-nums">{metric === "Checks remaining to be issued" ? String(value) : money(Number(value))}</strong></div>)}
        </div>
        <div className="overflow-x-auto rounded-lg border border-stroke">
            <table className="w-full min-w-[1260px] table-auto text-left text-sm">
            <thead><tr className="border-b border-stroke"><th className="whitespace-nowrap py-2">Employee</th><th className="whitespace-nowrap">Rate / basis</th><th className="whitespace-nowrap">Hours (regular / OT)</th><th className="whitespace-nowrap">Regular earnings</th><th className="whitespace-nowrap">OT earnings</th><th className="whitespace-nowrap">Salary</th><th className="whitespace-nowrap">Commission</th><th className="whitespace-nowrap">Bonus</th><th className="whitespace-nowrap">Gross pay</th><th className="whitespace-nowrap">Withholding</th><th className="whitespace-nowrap">Deductions</th><th className="whitespace-nowrap">Net pay</th><th className="whitespace-nowrap">Employer taxes</th><th className="whitespace-nowrap">Status</th></tr></thead>
            <tbody>{register.members.map((member) => <tr className="border-b border-stroke align-top" key={member.employee_id}>
              <td className="py-3 font-semibold">{member.employee_name}<span className="block text-xs font-normal text-content-muted">{member.employee_number}</span>{member.blockers?.length ? <span className="block text-xs font-semibold text-red-700">Needs information</span> : <span className="block text-xs font-semibold text-emerald-700">Ready</span>}</td>
              <td>{earningRate(member)}</td><td>{hours(member.regular_minutes)} / {hours(member.overtime_minutes)}</td><td>{earningValue(member, ["regular"])}</td><td>{earningValue(member, ["overtime"])}</td><td>{earningValue(member, ["salary"])}</td><td>{earningValue(member, ["commission"])}</td><td>{earningValue(member, ["bonus"])}</td>
              <td>{money(member.gross)}</td><td>{money(member.employee_taxes)}</td><td>{money(member.deductions)}</td><td className="font-semibold">{money(member.net_pay)}</td><td>{money(member.employer_liabilities)}</td><td>{member.blockers?.length ? "Needs information" : payrollState}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <p className="text-sm text-content-muted">The register is {payrollState.toLowerCase()}; totals above reflect the same admitted payroll calculation.</p>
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

export function NativePayrollWorkspace({ period, registers, payPeriods, selectedPayPeriodId, onSelectPayPeriod, historyReady = false, issuedPaperChecks = 0, suggestedPeriod = null, sourceRegister, employeeSelection, onEmployeeSelectionChange }: Props) {
  const canAssemble = useHasPermission("COMPANY_PAYROLL_RUN_ASSEMBLE");
  const actions = usePayrollRunActions();
  const employees = (period?.employees ?? []).filter((employee) => employee.employment_eligible_as_of);
  const includedEmployeeIds = employeeSelection?.employees.filter((employee) => employee.included).map((employee) => employee.employee_id) ?? undefined;
  const register = registers[0];
  const populationLoaded = Boolean(period && employees.length > 0);
  const attention = employees.filter((employee) => employee.exception_codes.length > 0 || employee.compensation_readiness !== "READY" || employee.withholding_readiness !== "READY");
  const beaconMessage = !populationLoaded
    ? "employee payroll information has not been loaded"
    : attention.length
      ? `${attention.length} employee${attention.length === 1 ? "" : "s"} need payroll information`
      : "employee payroll information is ready for review";
  const luminaryMessage = historyReady
    ? "history reconciled"
    : "historical payroll remains available for separate reconciliation";
  const liaMessage = `Payroll assistant · ${beaconMessage} · ${luminaryMessage}`;
  const assemble = () => {
    if (!period || !selectedPayPeriodId) return;
    void actions.assemble.mutateAsync({
      pay_period_id: selectedPayPeriodId,
      employee_ids: employees.map((employee) => employee.employee_id),
      members: employees.map((employee) => ({ employee_id: employee.employee_id, disposition: "pending_calculation" as const })),
      currency: "USD",
    });
  };
  return <div className="space-y-5" aria-label="This week's payroll workspace">
    <PayrollEmployeeRegister register={sourceRegister} includedEmployeeIds={includedEmployeeIds} />
    <Card className="!border-2 !border-[#C01529]" id="lia-payroll-summary"><CardContent className="flex flex-wrap items-center justify-between gap-3 py-3"><p className="font-semibold">{liaMessage}</p>{attention.length > 0 && <Link className="font-semibold text-action-primary underline" to="#this-weeks-payroll">Review missing information</Link>}</CardContent></Card>
    <Card className="!border-2 !border-[#C01529]" id="this-weeks-payroll">
      <CardHeader><div className="flex flex-wrap items-center justify-between gap-3"><div><CardTitle>This Week&apos;s Payroll</CardTitle><CardDescription>Use the information already on file, fill only what is missing, then review every paycheck.</CardDescription></div><label className="text-sm font-semibold">Pay period<select aria-label="This week payroll period" className="ml-2 min-h-10 rounded-lg border border-stroke bg-surface px-2 font-normal" value={selectedPayPeriodId ?? ""} onChange={(event) => onSelectPayPeriod(event.target.value)}>{payPeriods.map((payPeriod) => <option key={payPeriod.id} value={payPeriod.id}>{payPeriod.period_start} – {payPeriod.period_end}</option>)}</select></label></div></CardHeader>
      <CardContent className="space-y-4">
        {employeeSelection && <Card className="!border border-stroke"><CardHeader><CardTitle>Employees for this payroll</CardTitle><CardDescription>Choose Include or Exclude for this pay period. Excluding an employee changes this payroll only and preserves historical records and year-end reporting.</CardDescription></CardHeader><CardContent className="space-y-2"><div className="grid gap-2 sm:grid-cols-2">{employeeSelection.employees.map((employee) => <div className="flex items-center justify-between gap-3 rounded-lg border border-stroke px-3 py-2" key={employee.employee_id}><div><span className="font-semibold">{employee.employee_name}</span><span className="block text-xs text-content-muted">{employee.employee_number}</span></div><Button size="small" variant={employee.included ? "primary" : "outline"} disabled={!canAssemble} onClick={() => onEmployeeSelectionChange?.({ employee_id: employee.employee_id, included: !employee.included, reason: !employee.included ? "Included in current payroll cycle by payroll preparer." : "Excluded from current payroll cycle; preserve historical and year-end records." })}>{employee.included ? "Included" : "Excluded"}</Button></div>)}</div><p className="text-sm text-content-muted">Current cycle: {employeeSelection.included_count} registered employee{employeeSelection.included_count === 1 ? "" : "s"} included{employeeSelection.unregistered_current_roster.length ? ` plus ${employeeSelection.unregistered_current_roster.map((employee) => employee.display_name).join(", ")} awaiting onboarding` : ""}.</p></CardContent></Card>}
        {(employeeSelection?.unregistered_current_roster ?? []).map((employee) => <Card className="!border border-stroke" key={employee.display_name}><CardHeader><CardTitle>{employee.display_name} needs employee setup</CardTitle><CardDescription>No existing employee record matched “{employee.display_name}”. No duplicate was created.</CardDescription></CardHeader><CardContent className="space-y-2"><p className="text-sm">Lianne must first add {employee.display_name} through the ordinary Employee onboarding form, then enter only the missing payroll information below.</p><ul className="list-disc pl-5 text-sm">{employee.missing_information.map((item) => <li key={item}>{item}</li>)}</ul><Link className="font-semibold text-action-primary underline" to={`/administration/identity-onboarding?name=${encodeURIComponent(employee.display_name)}`}>Open employee onboarding</Link></CardContent></Card>)}
        {!period && <Alert variant="warning" title={suggestedPeriod ? "No unpaid pay period is recorded" : "Pay period unavailable"}>
          {suggestedPeriod
            ? <>The next unpaid {suggestedPeriod.pay_frequency} period is {suggestedPeriod.period_start} – {suggestedPeriod.period_end}. Create it from the approved schedule before preparing the employee worksheet. <Link className="ml-1 font-semibold text-action-primary underline" to="#pay-periods">Create Pay Period</Link></>
            : <>An approved policy and pay-period authority are required before an employee worksheet can be populated. <Link className="ml-1 font-semibold text-action-primary underline" to="#pay-periods">Open pay-period setup</Link></>}
        </Alert>}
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
    {register && <RunReview register={register} issuedPaperChecks={issuedPaperChecks} />}
  </div>;
}
