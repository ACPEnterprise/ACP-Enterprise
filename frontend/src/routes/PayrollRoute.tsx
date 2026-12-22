import { useEffect, useState, type FormEvent, type MouseEvent } from "react";
import { useHasPermission } from "../auth";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { useAdministrativePayStatements, useComplianceSchemas, useHistoricalPayroll, usePayrollOperatingRegisters, usePayrollOperationsSummary, usePayrollPaperChecks, usePayrollPeriodOperations, usePayrollPolicy, usePayrollReports, usePayrollRunActions } from "../hooks/usePayroll";
import { useCreatePayPeriod, useCurrentPayPeriod, usePayPeriods } from "../hooks/useWorkdayTime";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Spinner } from "../ui";
import { PayrollEmployeeSetup } from "../components/payroll/PayrollEmployeeSetup";
import { PayrollCutoverReview } from "../components/payroll/PayrollCutoverReview";
import { PayrollPolicySetup } from "../components/payroll/PayrollPolicySetup";
import { HistoricalPayrollImport } from "../components/payroll/HistoricalPayrollImport";
import { PayrollWorkflowPanel } from "../components/payroll/PayrollWorkflowPanel";
import { NativePayrollWorkspace } from "../components/payroll/NativePayrollWorkspace";
import { PayrollHomeWorkspace } from "../components/payroll/PayrollHomeWorkspace";
import { PayrollHistoryWorkspace } from "../components/payroll/PayrollHistoryWorkspace";

const label = (value: string | null | undefined) => (value ?? "Not available").replaceAll("_", " ").replaceAll(":", " · ");

const earningDetail = (earning: Record<string, unknown>) => {
  const category = typeof earning.category === "string"
    ? earning.category
    : typeof earning.kind === "string"
      ? earning.kind
      : typeof earning.component_type === "string"
        ? earning.component_type
        : "earning";
  const amount = [earning.amount, earning.calculated_amount, earning.total].find(
    (value) => typeof value === "string" || typeof value === "number",
  );
  return amount === undefined ? label(category) : `${label(category)} · ${String(amount)}`;
};

const PRECALCULATION_STATES = new Set([
  "GROSS_PAY_NOT_CALCULATED",
  "WITHHOLDING_NOT_CALCULATED",
]);

const blocksPayrollAssembly = (code: string) => !PRECALCULATION_STATES.has(code);

const addDays = (value: string, days: number) => {
  const result = new Date(`${value}T00:00:00Z`);
  result.setUTCDate(result.getUTCDate() + days);
  return result.toISOString().slice(0, 10);
};

const dayDifference = (later: string, earlier: string) => {
  const laterDate = new Date(`${later}T00:00:00Z`).getTime();
  const earlierDate = new Date(`${earlier}T00:00:00Z`).getTime();
  return Math.round((laterDate - earlierDate) / 86400000);
};

// The approved All County schedule is weekly/biweekly. Semimonthly and monthly
// calendars need an explicit calendar anchor and are deliberately not inferred
// from a prior period here.
const periodLength = (frequency: string) => ({ weekly: 7, biweekly: 14 }[frequency] ?? 0);

const periodIsUsed = (period: { period_start: string; period_end: string }, registers: Array<{ period_start: string; period_end: string }>) =>
  registers.some((register) => register.period_start === period.period_start && register.period_end === period.period_end);

type PayrollWorkspace = "home" | "weekly" | "history" | "policy" | "employee" | "administration";

const workspaceFor = (hash: string, employeeId: string | null): PayrollWorkspace => {
  if (employeeId) return "employee";
  switch (hash) {
    case "this-weeks-payroll":
    case "payroll-review":
      return "weekly";
    case "historical-payroll":
      return "history";
    case "payroll-policy-setup":
      return "policy";
    case "":
      return "home";
    default:
      return "administration";
  }
};

const scheduleHashScroll = (targetId: string) => {
  let frame: number | null = null;
  let attempts = 0;
  const attempt = () => {
    const target = document.getElementById(targetId);
    if (target && typeof target.scrollIntoView === "function") {
      target.scrollIntoView({ behavior: "smooth", block: "start" });
      frame = null;
      return;
    }
    if (attempts++ >= 120) {
      frame = null;
      return;
    }
    frame = window.requestAnimationFrame(attempt);
  };
  frame = window.requestAnimationFrame(attempt);
  return () => {
    if (frame !== null) window.cancelAnimationFrame(frame);
  };
};

const employeeRequirement = (code: string) => {
  if (code === "TIME_EVIDENCE_MISSING") return { requirement: "Accepted time", owner: "OWNER", blocks: "ASSEMBLE · CALCULATE · APPROVE · CLOSE", next: "Open the linked Timecard, resolve the period exception, and accept the time." };
  if (code.includes("COMPENSATION") || code.includes("PAY_RATE") || code.includes("SALARY")) return { requirement: "Compensation", owner: "OWNER", blocks: "CALCULATE · APPROVE · CLOSE", next: "Open Payroll setup and enter or approve the effective pay rate." };
  if (code.includes("W4") || code.includes("WITHHOLDING")) return { requirement: "W-4 / withholding election", owner: "EMPLOYEE", blocks: "CALCULATE · APPROVE · CLOSE", next: "Provide the employee's withholding election through Payroll setup." };
  if (code.includes("JURISDICTION") || code.includes("TAX")) return { requirement: "Tax jurisdiction", owner: "ACCOUNTANT", blocks: "CALCULATE · APPROVE · CLOSE", next: "Provide and approve the employee's work/residence jurisdiction and tax authority." };
  if (code.includes("DEDUCTION")) return { requirement: "Deductions", owner: "ACCOUNTANT", blocks: "CALCULATE · APPROVE · CLOSE", next: "Enter or approve the applicable deduction authority in Payroll setup." };
  if (code.includes("YTD") || code.includes("OPENING") || code.includes("HISTORY")) return { requirement: "Verified opening YTD baseline", owner: "ACCOUNTANT", blocks: "CALCULATE · APPROVE · CLOSE", next: "Enter or approve this Employee's opening and year-to-date evidence in Payroll setup. Do not enter zero unless the protected source verifies zero." };
  return { requirement: label(code), owner: "SYSTEM", blocks: "ASSEMBLE · CALCULATE · APPROVE · CLOSE", next: "Review the linked Payroll setup blocker and contact Operations if it cannot be resolved." };
};

function StateList({ values, empty }: { values: Record<string, number>; empty: string }) {
  const entries = Object.entries(values).sort(([left], [right]) => left.localeCompare(right));
  if (!entries.length) return <p className="text-sm text-content-muted">{empty}</p>;
  return (
    <dl className="grid gap-2">
      {entries.map(([state, count]) => (
        <div className="flex justify-between gap-4 border-b border-stroke py-2" key={state}>
          <dt className="capitalize">{label(state)}</dt>
          <dd className="font-semibold tabular-nums">{count}</dd>
        </div>
      ))}
    </dl>
  );
}

export function PayrollRoute() {
  const [historyOffset, setHistoryOffset] = useState(0);
  const [showAdministration, setShowAdministration] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const setupEmployeeId = searchParams.get("employee");
  const canReadReporting = useHasPermission("COMPANY_PAYROLL_REPORTING_READ");
  const canRead = canReadReporting;
  const canReadCutover = useHasPermission("COMPANY_PAYROLL_CUTOVER_READ");
  const operations = usePayrollOperationsSummary(canRead);
  const policy = usePayrollPolicy(canRead);
  const historicalPayroll = useHistoricalPayroll(canRead, historyOffset);
  const reports = usePayrollReports(canRead);
  const schemas = useComplianceSchemas(canRead);
  const canReadTime = useHasPermission("COMPANY_TIMEKEEPING_ADMIN_READ");
  const canManagePayPeriods = useHasPermission("COMPANY_PAYROLL_POLICY_MANAGE");
  const canAssembleRuns = useHasPermission("COMPANY_PAYROLL_RUN_ASSEMBLE");
  const canCalculateRuns = useHasPermission("COMPANY_PAYROLL_CALCULATION_EXECUTE");
  const canReviewRuns = useHasPermission("COMPANY_PAYROLL_RUN_REVIEW");
  const canApproveRuns = useHasPermission("COMPANY_PAYROLL_RUN_APPROVE");
  const canCloseRuns = useHasPermission("COMPANY_PAYROLL_RUN_APPROVE");
  const canManagePaperChecks = useHasPermission("COMPANY_PAYROLL_PAYMENT_INSTRUCTION_MANAGE");
  const canReadPaperChecks = useHasPermission("COMPANY_PAYROLL_PAYMENT_INSTRUCTION_READ");
  const canReadStatements = useHasPermission("COMPANY_PAYROLL_STATEMENT_READ");
  const createPeriod = useCreatePayPeriod();
  const [periodMessage, setPeriodMessage] = useState("");
  const [paperChecks, setPaperChecks] = useState<Record<string, { checkId: string; employeeId: string; lifecycle: string }>>({});
  const canReadPayPeriods = canRead && (canReadTime || canManagePayPeriods);
  const currentPeriod = useCurrentPayPeriod(canReadPayPeriods);
  const payPeriods = usePayPeriods(canReadPayPeriods);
  const registers = usePayrollOperatingRegisters(canRead);
  const [selectedPayPeriodId, setSelectedPayPeriodId] = useState(searchParams.get("period") ?? "");
  const orderedPayPeriods = [...(payPeriods.data ?? [])].sort((left, right) => left.period_start.localeCompare(right.period_start));
  const nextUnpaidPeriod = orderedPayPeriods.find((period) => !periodIsUsed(period, registers.data ?? [])) ?? null;
  const currentPeriodIsUsed = currentPeriod.data ? periodIsUsed(currentPeriod.data, registers.data ?? []) : false;
  const effectivePayPeriodId = selectedPayPeriodId || nextUnpaidPeriod?.id || (!currentPeriodIsUsed ? currentPeriod.data?.id : null) || null;
  const approvedPolicyDefinition = policy.data?.policy?.definition ?? null;
  const payFrequency = typeof approvedPolicyDefinition?.pay_frequency === "string" ? approvedPolicyDefinition.pay_frequency : null;
  const latestPeriod = orderedPayPeriods.at(-1) ?? null;
  const nextPeriodLength = payFrequency ? periodLength(payFrequency) : 0;
  const suggestedPeriod = payFrequency && latestPeriod && nextPeriodLength > 0
    ? (() => {
        const periodStart = addDays(latestPeriod.period_end, 1);
        const periodEnd = addDays(periodStart, nextPeriodLength - 1);
        const processingLag = dayDifference(latestPeriod.processing_date, latestPeriod.period_end);
        const paydayLag = dayDifference(latestPeriod.payday, latestPeriod.processing_date);
        return {
          period_start: periodStart,
          period_end: periodEnd,
          processing_date: addDays(periodEnd, processingLag),
          payday: addDays(addDays(periodEnd, processingLag), paydayLag),
          pay_frequency: payFrequency,
        };
      })()
    : null;
  const periodOperations = usePayrollPeriodOperations(effectivePayPeriodId, canRead && canReadTime);
  const persistedPaperChecks = usePayrollPaperChecks(canReadPaperChecks);
  const administrativeStatements = useAdministrativePayStatements(canReadStatements);
  const runActions = usePayrollRunActions();
  const handleSectionLinkClick = (event: MouseEvent<HTMLAnchorElement>) => {
    const href = event.currentTarget.getAttribute("href");
    if (!href?.startsWith("/payroll#") || location.pathname !== "/payroll") return;
    event.preventDefault();
    setShowAdministration(true);
    const target = document.getElementById(decodeURIComponent(href.slice("/payroll#".length)));
    navigate(href);
    if (target) {
      target.scrollIntoView({ behavior: "smooth", block: "start" });
    } else {
      scheduleHashScroll(decodeURIComponent(href.slice("/payroll#".length)));
    }
  };
  useEffect(() => {
    const targetId = location.hash.slice(1);
    if (!targetId) return;
    return scheduleHashScroll(decodeURIComponent(targetId));
  }, [location.hash]);
  if (!canRead) return <Alert variant="danger">You are not authorized to view Payroll.</Alert>;
  if (operations.isPending || reports.isPending || schemas.isPending || registers.isPending) return <Spinner label="Loading Payroll" />;
  if (operations.isError || reports.isError || schemas.isError || registers.isError || !operations.data)
    return (
      <Alert variant="danger" title="Payroll unavailable">
        Payroll readiness could not be loaded. No payroll action was taken.
      </Alert>
    );
  const value = operations.data;
  const approvedRunCount = value.run_counts.approved ?? 0;
  const calculatedRunCount = value.run_counts.calculated ?? 0;
  const nativeReady = calculatedRunCount > 0 || approvedRunCount > 0 || (value.run_counts.closed ?? 0) > 0;
  const periodCanBeAssembled = Boolean(
    effectivePayPeriodId
      && periodOperations.data
      && periodOperations.data.policy_readiness === "READY"
      && periodOperations.data.employees.length > 0
      && !periodOperations.data.employees.some((employee) =>
        employee.exception_codes.some(blocksPayrollAssembly),
      ),
  );
  const workflowStatus = (value.run_counts.closed ?? 0) > 0
    ? "CLOSED"
    : approvedRunCount > 0
      ? "APPROVED"
      : calculatedRunCount > 0
        ? "CALCULATED"
        : periodOperations.isPending
          ? "CHECKING READINESS"
          : periodCanBeAssembled
            ? canAssembleRuns ? "READY TO ASSEMBLE" : "AUTHORITY REQUIRED"
            : "SETUP REQUIRED";
  const selectPayPeriod = (payPeriodId: string) => {
    setSelectedPayPeriodId(payPeriodId);
    const next = new URLSearchParams(searchParams);
    if (payPeriodId) next.set("period", payPeriodId);
    else next.delete("period");
    setSearchParams(next, { replace: true });
  };
  const submitPayPeriod = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setPeriodMessage("");
    const form = event.currentTarget;
    const data = new FormData(form);
    try {
      await createPeriod.mutateAsync({
        pay_frequency: String(data.get("pay_frequency")) as "weekly" | "biweekly" | "semimonthly" | "monthly",
        period_start: String(data.get("period_start")),
        period_end: String(data.get("period_end")),
        processing_date: String(data.get("processing_date")),
        payday: String(data.get("payday")),
      });
      setPeriodMessage("Pay period created. Payroll and Timecard readiness have been refreshed.");
      form.reset();
    } catch {
      setPeriodMessage("Pay period was not created. Review dates, overlap, authority, and current Company context.");
    }
  };
  const workspace = workspaceFor(location.hash.slice(1), setupEmployeeId);
  const attentionCount = periodOperations.data?.employees.filter((employee) => employee.exception_codes.length > 0 || employee.compensation_readiness !== "READY" || employee.withholding_readiness !== "READY").length ?? 0;
  return (
    <div className="mx-auto max-w-7xl space-y-6 pb-12">
      <header>
        <h1 className="text-2xl font-bold sm:text-3xl">Payroll</h1>
        {workspace !== "home" && <Link className="mt-2 inline-block font-semibold text-action-primary underline" to="/payroll">← Payroll home</Link>}
      </header>
      {workspace === "home" && <PayrollHomeWorkspace attentionCount={attentionCount} historyReady={value.history_ready} populationLoaded={Boolean(periodOperations.data && periodOperations.data.employees.length > 0)} historyRecordCount={historicalPayroll.data?.total ?? null} />}
      {workspace === "weekly" && <NativePayrollWorkspace
        period={periodOperations.data}
        registers={registers.data ?? []}
        payPeriods={payPeriods.data ?? []}
        selectedPayPeriodId={effectivePayPeriodId}
        onSelectPayPeriod={selectPayPeriod}
        historyReady={value.history_ready}
        issuedPaperChecks={(persistedPaperChecks.data ?? []).filter((check) => check.run_id === registers.data?.[0]?.run_id && ["issued", "reissued"].includes(check.lifecycle)).length}
        suggestedPeriod={suggestedPeriod}
      />}
      {workspace === "history" && <PayrollHistoryWorkspace data={historicalPayroll.data} isPending={historicalPayroll.isPending} isError={historicalPayroll.isError} canRecordPreviouslyPaid={canReadCutover} onPrevious={() => setHistoryOffset(Math.max(0, historyOffset - (historicalPayroll.data?.limit ?? 100)))} onNext={() => setHistoryOffset(historyOffset + (historicalPayroll.data?.limit ?? 100))} />}
      {workspace === "policy" && <PayrollPolicySetup />}
      {workspace === "employee" && setupEmployeeId && <PayrollEmployeeSetup employeeId={setupEmployeeId} payPeriodId={effectivePayPeriodId} />}
      {workspace === "administration" && <details className="mt-6" open={showAdministration || workspace === "administration"} onToggle={(event) => setShowAdministration(event.currentTarget.open)}>
        <summary className="cursor-pointer text-sm font-semibold text-content-muted">Payroll records and administration</summary>
        <div className="mt-5 space-y-6">
      <Alert variant={nativeReady ? "success" : "warning"} title={nativeReady ? "Payroll evidence available" : "Payroll setup needed"}>
        {nativeReady ? "Native Payroll results are available for the reported run state." : "Complete the approved policy, employee, time, compensation, and tax evidence before native calculation can proceed."} {canReadCutover && <><Link className="ml-1 font-semibold underline" onClick={handleSectionLinkClick} to="/payroll#manual-bridge-payroll">Record reviewed manual payroll</Link> is available for an owner-reviewed external calculation.</>}
      </Alert>
      <Card id="payroll-first-run-start">
          <CardHeader>
            <CardTitle>{effectivePayPeriodId ? "Prepare the next payroll" : "First Payroll: start here"}</CardTitle>
            <CardDescription>Follow the next ordinary payroll step. Historical paycheck reconciliation can be completed later and does not prevent preparing this pay period. No Payroll is calculated or paid from setup.</CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="grid gap-3 text-sm md:grid-cols-2">
              <li className="rounded-lg border border-stroke p-3"><strong>1. Company payroll policy</strong><p className="mt-1 text-content-muted">Use the approved policy already on file, or open policy setup if an authorized change is needed.</p><Link className="mt-2 inline-block font-semibold text-action-primary underline" onClick={handleSectionLinkClick} to="/payroll#payroll-policy-setup">Open Payroll policy setup</Link></li>
              <li className="rounded-lg border border-stroke p-3"><strong>2. Pay period</strong><p className="mt-1 text-content-muted">Use the current pay period, or enter the next period dates, processing date, and payday.</p><Link className="mt-2 inline-block font-semibold text-action-primary underline" onClick={handleSectionLinkClick} to="/payroll#pay-periods">Open pay-period setup</Link></li>
              <li className="rounded-lg border border-stroke p-3"><strong>3. Employee pay and tax setup</strong><p className="mt-1 text-content-muted">For each included Employee, enter approved pay, W-4 and tax jurisdictions, deductions or approved N/A, and a verified opening YTD baseline.</p><Link className="mt-2 inline-block font-semibold text-action-primary underline" onClick={handleSectionLinkClick} to="/payroll#payroll-period-review">Open Employee payroll setup</Link></li>
              <li className="rounded-lg border border-stroke p-3"><strong>4. Review and accept time</strong><p className="mt-1 text-content-muted">Resolve the selected period’s timecards and accept the final time before calculation.</p><Link className="mt-2 inline-block font-semibold text-action-primary underline" to="/employees#timecard-operations">Open Time &amp; Attendance</Link></li>
              <li className="rounded-lg border border-stroke p-3 md:col-span-2"><strong>5. Calculate → review → approve → close</strong><p className="mt-1 text-content-muted">Calculation remains fail-closed until every Employee has the required verified information. Review gross pay, taxes, deductions, employer liabilities, net pay, and YTD before any separate owner authorization for final payroll action.</p></li>
            </ol>
          </CardContent>
        </Card>
      <section aria-label="Payroll status" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card><CardHeader><CardTitle>Status</CardTitle><CardDescription>Current governed Payroll state</CardDescription></CardHeader><CardContent className="text-xl font-bold">{workflowStatus}</CardContent></Card>
        <Card><CardHeader><CardTitle>Employees</CardTitle><CardDescription>Included and requiring attention</CardDescription></CardHeader><CardContent className="text-xl font-bold">{Object.values(value.member_dispositions).reduce((sum, count) => sum + count, 0)} <span className="text-sm font-normal text-content-muted">({value.blocker_count} attention)</span></CardContent></Card>
        <Card><CardHeader><CardTitle>Payroll totals</CardTitle><CardDescription>Gross · taxes/deductions · net</CardDescription></CardHeader><CardContent>{approvedRunCount ? `${value.aggregate_approved_gross} · ${value.aggregate_approved_net}` : "Not calculated"}</CardContent></Card>
        <Card><CardHeader><CardTitle>Checks to write</CardTitle><CardDescription>Paper-check evidence only</CardDescription></CardHeader><CardContent className="text-xl font-bold">{value.payment_counts.issued ?? 0}</CardContent></Card>
      </section>
      <Card id="historical-payroll">
        <CardHeader>
          <CardTitle>Historical Payroll</CardTitle>
          <CardDescription>Recovered paycheck history with Employee-level source identity. This history cannot execute Payroll or post Accounting entries.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {historicalPayroll.isPending && <Spinner label="Loading historical Payroll" />}
          {historicalPayroll.isError && <Alert variant="danger">Historical Payroll could not be loaded. No Payroll value was inferred or changed.</Alert>}
          {historicalPayroll.data && (
            <>
              <div className="grid gap-3 sm:grid-cols-3">
                <div><span className="block text-sm text-content-muted">Recovered checks</span><strong className="text-xl">{historicalPayroll.data.total}</strong></div>
                <div><span className="block text-sm text-content-muted">Source gross</span><strong className="text-xl">${historicalPayroll.data.aggregate_gross}</strong></div>
                <div><span className="block text-sm text-content-muted">Source net</span><strong className="text-xl">${historicalPayroll.data.aggregate_net}</strong></div>
              </div>
              {historicalPayroll.data.records.length ? (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead><tr className="border-b border-stroke"><th className="py-2">Pay date</th><th>Employee</th><th>Gross</th><th>Net</th><th>Identity</th></tr></thead>
                    <tbody>{historicalPayroll.data.records.map((record) => (
                      <tr className="border-b border-stroke" key={record.id}>
                        <td className="py-2">{record.pay_date ?? "Date unavailable"}</td>
                        <td>{record.employee_name}<span className="block text-content-muted">{record.employee_number ?? "Historical identity only"}</span></td>
                        <td>{record.gross_wages === null ? "Unavailable" : `$${record.gross_wages}`}</td>
                        <td>{record.net_wages === null ? "Unavailable" : `$${record.net_wages}`}</td>
                        <td className="capitalize">{label(record.identity_state)}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
              ) : <p className="text-content-muted">No historical paycheck rows have been admitted for this Company.</p>}
              {historicalPayroll.data.total > historicalPayroll.data.limit && (
                <div className="flex items-center justify-between gap-3">
                  <Button
                    disabled={historicalPayroll.data.offset === 0}
                    onClick={() => setHistoryOffset(Math.max(0, historicalPayroll.data.offset - historicalPayroll.data.limit))}
                    type="button"
                    variant="secondary"
                  >Previous</Button>
                  <span className="text-sm text-content-muted">
                    {historicalPayroll.data.offset + 1}–{Math.min(historicalPayroll.data.offset + historicalPayroll.data.records.length, historicalPayroll.data.total)} of {historicalPayroll.data.total}
                  </span>
                  <Button
                    disabled={historicalPayroll.data.offset + historicalPayroll.data.records.length >= historicalPayroll.data.total}
                    onClick={() => setHistoryOffset(historicalPayroll.data.offset + historicalPayroll.data.limit)}
                    type="button"
                    variant="secondary"
                  >Next</Button>
                </div>
              )}
              <details>
                <summary className="cursor-pointer font-semibold">Employee reconciliation ({historicalPayroll.data.identity_reconciliation.length} historical identities)</summary>
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead><tr className="border-b border-stroke"><th className="py-2">Historical identity</th><th>Employee association</th><th>Checks</th><th>Gross</th><th>Net</th><th>2026 gross</th><th>Taxes / deductions</th></tr></thead>
                    <tbody>{historicalPayroll.data.identity_reconciliation.map((identity) => (
                      <tr className="border-b border-stroke" key={identity.source_identity}>
                        <td className="py-2">{identity.source_name}<span className="block text-content-muted capitalize">{label(identity.identity_state)}</span></td>
                        <td>{identity.employee_name ?? "Unmatched — preserved"}<span className="block text-content-muted">{identity.employee_number ?? identity.resolution_reason.replaceAll("_", " ")}</span></td>
                        <td>{identity.paycheck_count}</td>
                        <td>${identity.gross_wages}</td>
                        <td>${identity.net_wages}</td>
                        <td>${identity.gross_wages_2026}</td>
                        <td>
                          {identity.employee_taxes === null && identity.employer_taxes === null && identity.deductions === null
                            ? "Unavailable in labeled source"
                            : `Employee tax ${identity.employee_taxes ?? "—"} · Employer tax ${identity.employer_taxes ?? "—"} · Deductions ${identity.deductions ?? "—"}`}
                        </td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
              </details>
              <Alert variant="information">Tax, deduction, and YTD values are shown only when a labeled protected source supports the Employee identity. Commission, timecard, and compensation-basis details remain unavailable unless separately supported.</Alert>
            </>
          )}
        </CardContent>
      </Card>
      {setupEmployeeId && <PayrollEmployeeSetup employeeId={setupEmployeeId} payPeriodId={effectivePayPeriodId} />}
      <PayrollPolicySetup />
      {canReadCutover && <PayrollCutoverReview />}
      {canReadCutover && <HistoricalPayrollImport />}
      <Alert variant={value.blocker_count ? "warning" : "information"} title={value.blocker_count ? "Payroll attention required" : "Payroll evidence reconciled"}>
        {value.blocker_count ? `${value.blocker_count} Employee disposition blocker(s) remain explicit.` : "No unexplained Employee blocker is present in the admitted run population."} Historical reconciliation: {value.history_ready ? "complete" : "deferred; current Payroll uses only verified Employee opening baselines"}.
      </Alert>
      <Card id="pay-periods">
        <CardHeader>
          <CardTitle>Pay Periods</CardTitle>
          <CardDescription>Company-scoped, immutable Payroll calendar authority. Creating a period does not calculate or execute Payroll.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {(payPeriods.data ?? []).length > 0 ? (
            <ul className="space-y-2 text-sm">
              {(payPeriods.data ?? []).map((period) => (
                <li className="rounded-lg border border-stroke p-3" key={period.id}>
                  <strong>{period.period_start} – {period.period_end}</strong>
                  <span className="block text-content-muted">Processing {period.processing_date} · Pay date {period.payday} · {label(period.schedule_definition_id)}</span>
                </li>
              ))}
            </ul>
          ) : <p className="text-sm text-content-muted">No pay periods configured for this Company.</p>}
          {periodMessage && <Alert variant={periodMessage.startsWith("Pay period created") ? "success" : "danger"}>{periodMessage}</Alert>}
          {canManagePayPeriods ? (
            <form className="grid gap-3 rounded-lg border border-stroke p-4 md:grid-cols-2" onSubmit={submitPayPeriod}>
              <h3 className="font-semibold md:col-span-2">Create Pay Period</h3>
              <label>Pay frequency<select className="block w-full" name="pay_frequency" defaultValue={suggestedPeriod?.pay_frequency ?? "weekly"} required><option value="weekly">Weekly</option><option value="biweekly">Biweekly</option><option value="semimonthly">Semimonthly</option><option value="monthly">Monthly</option></select></label>
              <label>Period start<input className="block w-full" name="period_start" type="date" defaultValue={suggestedPeriod?.period_start} required /></label>
              <label>Period end<input className="block w-full" name="period_end" type="date" defaultValue={suggestedPeriod?.period_end} required /></label>
              <label>Processing date<input className="block w-full" name="processing_date" type="date" defaultValue={suggestedPeriod?.processing_date} required /></label>
              <label>Pay date<input className="block w-full" name="payday" type="date" defaultValue={suggestedPeriod?.payday} required /></label>
              <Button disabled={createPeriod.isPending} type="submit">{createPeriod.isPending ? "Creating…" : "Create Pay Period"}</Button>
            </form>
          ) : <Alert variant="information">Pay-period administration requires Payroll policy management authority.</Alert>}
        </CardContent>
      </Card>
      <Card id="payroll-period-review">
        <CardHeader>
          <CardTitle>Current pay-period review</CardTitle>
          <CardDescription>Accepted time through compensation, withholding, and gross-pay readiness. This view does not calculate or transmit Payroll.</CardDescription>
        </CardHeader>
        <CardContent>
          {!canReadTime && (
            <Alert variant="warning" title="Time evidence permission required">
              Payroll reporting is available, but detailed Employee time requires Timekeeping Administration read authority.
            </Alert>
          )}
          {canReadTime && currentPeriod.isLoading && <Spinner label="Loading current pay period" />}
          {canReadTime && currentPeriod.isError && (
            <Alert variant="danger" title="Pay period unavailable">
              No Payroll value was inferred or changed.
            </Alert>
          )}
          {canReadTime && currentPeriod.data === null && !effectivePayPeriodId && (
            <Alert variant="warning" title="No current pay period">
              Configure authoritative pay-period dates before office review.
            </Alert>
          )}
          {periodOperations.isLoading && <Spinner label="Loading Payroll period readiness" />}
          {periodOperations.isError && (
            <Alert variant="danger" title="Payroll period readiness unavailable">
              Supporting evidence could not be composed safely. No Payroll action was taken.
            </Alert>
          )}
          {periodOperations.data && (
            <div className="space-y-4">
              {(() => {
                const employees = periodOperations.data.employees;
                const policyReady = periodOperations.data.policy_readiness === "READY";
                const compensationReady = employees.length > 0 && employees.every((employee) => employee.compensation_readiness === "READY");
                const withholdingReady = employees.length > 0 && employees.every((employee) => employee.withholding_readiness === "READY");
                const timeReady = employees.length > 0 && employees.every((employee) => !employee.exception_codes.includes("TIME_EVIDENCE_MISSING"));
                const assemblyReady = employees.length > 0 && employees.every((employee) => employee.exception_codes.every((code) => !blocksPayrollAssembly(code)));
                const checklist = [
                  { label: "Approved Payroll policy", state: policyReady, owner: "Owner / Payroll admin", blocks: "ASSEMBLE · CALCULATE · APPROVE · CLOSE", detail: policyReady ? "Approved policy governs this period." : `Policy is ${label(periodOperations.data.policy_readiness)}. Configure or approve it in Pay Period administration.`, href: "/payroll#payroll-policy-setup" },
                  { label: "Employees in this pay period", state: employees.length > 0, owner: "Workforce admin", blocks: "ASSEMBLE · CALCULATE · APPROVE · CLOSE", detail: employees.length > 0 ? `${employees.length} Employee(s) are in the selected period.` : "No Employees are available; do not create a synthetic payroll population.", href: "/payroll#payroll-period-review" },
                  { label: "Compensation authority", state: compensationReady, owner: "Owner / Payroll admin", blocks: "CALCULATE · APPROVE · CLOSE", detail: compensationReady ? "Every included Employee has effective compensation." : "Open each Employee’s Payroll setup to enter and approve compensation.", href: "/payroll#payroll-period-review" },
                  { label: "Employee tax information", state: withholdingReady, owner: "Employee / accountant", blocks: "CALCULATE · APPROVE · CLOSE", detail: withholdingReady ? "Required withholding and jurisdiction authority is approved." : "Provide W-4, work/residence jurisdiction, and withholding information for each included Employee.", href: "/payroll#payroll-period-review" },
                  { label: "Opening balances and deductions", state: withholdingReady, owner: "Accountant", blocks: "CALCULATE · APPROVE · CLOSE", detail: withholdingReady ? "Current withholding inputs are present. Each Employee's verified opening YTD baseline is checked again before calculation can finalize; historical paycheck reconciliation is separate." : "Enter deductions or approved N/A and provide a verified opening YTD baseline for each Employee; no value is inferred.", href: "/payroll#payroll-period-review" },
                  { label: "Accepted time", state: timeReady, owner: "Manager / Timekeeper", blocks: "ASSEMBLE · CALCULATE · APPROVE · CLOSE", detail: timeReady ? "Accepted time is present for the selected period." : "Resolve missing or unaccepted time in the linked Timecard before assembly.", href: "/payroll#payroll-period-review" },
                  { label: "Ready to prepare payroll", state: assemblyReady && policyReady, owner: "Payroll operator", blocks: "ASSEMBLE", detail: assemblyReady && policyReady ? "Current-period policy, Employees, compensation, and time steps pass; payroll preparation is available. Calculation still fails closed for any missing Employee opening baseline or other protected input." : "Resolve the current-period rows above before preparing payroll. Payroll will fail closed while any blocker remains.", href: "/payroll#payroll-period-review" },
                ];
                return (
                  <Card id="payroll-readiness-checklist">
                    <CardHeader>
                      <CardTitle>Next payroll steps</CardTitle>
                      <CardDescription>These statuses use All County’s existing records. Missing Employee information must be entered from an authoritative source; nothing is inferred.</CardDescription>
                    </CardHeader>
                    <CardContent>
                      <div className="overflow-x-auto">
                        <table className="w-full min-w-[900px] text-left text-sm">
                          <thead><tr className="text-content-muted"><th className="pb-2">Payroll step</th><th>State</th><th>Who provides it</th><th>Next action</th></tr></thead>
                          <tbody>
                            {checklist.map((item) => (
                              <tr className="border-t border-stroke align-top" key={item.label}>
                                <td className="py-3 font-semibold">{item.label}</td>
                                <td className="py-3">{item.state ? "READY" : "ACTION REQUIRED"}</td>
                                <td className="py-3">{item.owner}</td>
                                <td className="py-3"><span>{item.detail}</span>{!item.state && <Link className="ml-2 font-semibold text-action-primary underline" to={item.href}>Open setup</Link>}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <div className="mt-6 space-y-3" id="payroll-owner-action-queue">
                        <h3 className="font-semibold">Employee action queue</h3>
                        <p className="text-sm text-content-muted">Every unresolved Employee requirement is listed with the person responsible and the next normal UI action.</p>
                        <div className="overflow-x-auto">
                          <table className="w-full min-w-[860px] text-left text-sm">
                            <thead><tr className="text-content-muted"><th className="pb-2">Employee</th><th>Requirement</th><th>State</th><th>Responsible</th><th>Blocks</th><th>Next action</th></tr></thead>
                            <tbody>
                              {employees.flatMap((employee) => {
                                const blockers = [...employee.exception_codes];
                                if (employee.compensation_readiness !== "READY" && !blockers.some((code) => code.includes("COMPENSATION") || code.includes("PAY_RATE") || code.includes("SALARY"))) blockers.push("COMPENSATION_AUTHORITY_MISSING");
                                if (employee.withholding_readiness !== "READY" && !blockers.some((code) => code.includes("WITHHOLDING") || code.includes("W4") || code.includes("JURISDICTION") || code.includes("TAX"))) blockers.push("WITHHOLDING_AUTHORITY_MISSING");
                                const rows = blockers.length ? blockers : [null];
                                return rows.map((code) => {
                                  const item = code ? employeeRequirement(code) : { requirement: "Payroll prerequisites", owner: "SYSTEM", blocks: "None", next: "No Employee blocker is reported; continue with the next Payroll step." };
                                  const ready = !code;
                                  const setupHref = `/payroll?employee=${employee.employee_id}&period=${effectivePayPeriodId}#payroll-employee-${employee.employee_id}`;
                                  const href = code === "TIME_EVIDENCE_MISSING"
                                    ? `/employees?employee=${employee.employee_id}&period=${effectivePayPeriodId}#timecard-${employee.employee_id}`
                                    : setupHref;
                                  return (
                                    <tr className="border-t border-stroke align-top" key={`${employee.employee_id}-${code ?? "ready"}`}>
                                      <td className="py-3 font-semibold">{employee.display_name}</td>
                                      <td className="py-3">{item.requirement}</td>
                                      <td className="py-3">{ready ? "READY" : "ACTION REQUIRED"}</td>
                                      <td className="py-3">{item.owner}</td>
                                      <td className="py-3">{item.blocks}</td>
                                <td className="py-3">{item.next}{!ready && <Link className="ml-2 font-semibold text-action-primary underline" onClick={handleSectionLinkClick} to={href}>Open next step</Link>}</td>
                                    </tr>
                                  );
                                });
                              })}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    </CardContent>
                  </Card>
                );
              })()}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="font-semibold">
                  Pay period
                  <select aria-label="Payroll pay period" className="ml-2 min-h-10 rounded-lg border border-stroke bg-surface px-2 font-normal" value={effectivePayPeriodId ?? ""} onChange={(event) => selectPayPeriod(event.target.value)}>
                    {(payPeriods.data ?? []).map((period) => (
                      <option key={period.id} value={period.id}>
                        {period.period_start} – {period.period_end}
                      </option>
                    ))}
                  </select>
                </label>
                <span className="text-sm">
                  Payroll policy: <strong>{label(periodOperations.data.policy_readiness)}</strong>
                </span>
                {canAssembleRuns && <Button size="small" variant="outline" disabled={runActions.assemble.isPending || !effectivePayPeriodId || periodOperations.data.employees.length === 0 || periodOperations.data.employees.some((employee) => employee.exception_codes.some(blocksPayrollAssembly))} onClick={() => { void runActions.assemble.mutateAsync({ pay_period_id: effectivePayPeriodId!, employee_ids: periodOperations.data!.employees.map((employee) => employee.employee_id), members: periodOperations.data!.employees.map((employee) => ({ employee_id: employee.employee_id, disposition: "pending_calculation" as const })), currency: "USD" }); }}>Assemble Payroll</Button>}
              </div>
              {periodOperations.data.employees.some((employee) => employee.exception_codes.some(blocksPayrollAssembly)) && <p className="text-sm text-content-muted">Assembly is unavailable until every setup, employment, policy, and accepted-time blocker above is resolved. Expected pre-calculation states do not prevent creating the projection.</p>}
              <div className="overflow-x-auto">
                <table className="w-full min-w-[1050px] text-left text-sm">
                  <thead>
                    <tr className="text-content-muted">
                      <th className="pb-2">Employee</th>
                      <th>Employment as of period</th>
                      <th>Accepted hours</th>
                      <th>Regular-rate candidate</th>
                      <th>Overtime premium candidate</th>
                      <th>Compensation</th>
                      <th>Withholding</th>
                      <th>Gross pay</th>
                      <th>Review</th>
                      <th>Exceptions</th>
                      <th>Evidence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {periodOperations.data.employees.map((employee) => (
                      <tr
                        id={`payroll-employee-${employee.employee_id}`}
                        className={`scroll-mt-4 border-t border-stroke align-top ${setupEmployeeId === employee.employee_id ? "bg-action-primary/5" : ""}`}
                        key={employee.employee_id}
                      >
                        <td className="py-3">
                          <strong>{employee.display_name}</strong>
                          <p className="text-xs text-content-muted">{employee.employee_number}</p>
                        </td>
                        <td>
                          <span className={employee.employment_eligible_as_of ? "text-content" : "text-content-muted"}>{label(employee.employment_status_as_of)}</span>
                          <span className="block text-xs text-content-muted">{employee.hire_date ?? "Hire date unavailable"} – {employee.termination_date ?? "present"}</span>
                        </td>
                        <td>{(employee.accepted_minutes / 60).toFixed(2)}</td>
                        <td>{employee.regular_candidate_minutes === null ? "Not calculated" : (employee.regular_candidate_minutes / 60).toFixed(2)}</td>
                        <td>{employee.overtime_candidate_minutes === null ? "Not calculated" : (employee.overtime_candidate_minutes / 60).toFixed(2)}</td>
                        <td>{label(employee.compensation_readiness)}</td>
                        <td>{label(employee.withholding_readiness)}</td>
                        <td>{label(employee.gross_pay_readiness)}</td>
                        <td>{label(employee.payroll_review_status)}</td>
                        <td>
                          {employee.exception_codes.length ? (
                            <ul className="space-y-1">
                              {employee.exception_codes.map((item) => (
                                <li key={item}>{label(item)}</li>
                              ))}
                            </ul>
                          ) : (
                            "None"
                          )}
                        </td>
                        <td>
                          <Link className="mr-3 font-semibold text-action-primary underline" to={`/payroll?employee=${employee.employee_id}&period=${effectivePayPeriodId}#payroll-employee-${employee.employee_id}`}>
                            Payroll setup
                          </Link>
                          <Link className="font-semibold text-action-primary underline" to={`/employees?employee=${employee.employee_id}&period=${effectivePayPeriodId}#timecard-${employee.employee_id}`}>
                            View timecard
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="text-xs text-content-muted">Regular-rate and overtime-premium candidates appear only after the accepted Payroll engine persists them. Missing configuration is never treated as zero.</p>
            </div>
          )}
        </CardContent>
      </Card>
      {effectivePayPeriodId && periodOperations.data && (
        <PayrollWorkflowPanel payPeriodId={effectivePayPeriodId} employees={periodOperations.data.employees} />
      )}
      <section aria-label="Payroll readiness" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardHeader>
            <CardTitle>Approved gross</CardTitle>
            <CardDescription>Accepted Payroll runs only</CardDescription>
          </CardHeader>
          <CardContent className="text-2xl font-bold tabular-nums">{approvedRunCount ? value.aggregate_approved_gross : "Unavailable"}</CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Approved net</CardTitle>
            <CardDescription>Before payment execution</CardDescription>
          </CardHeader>
          <CardContent className="text-2xl font-bold tabular-nums">{approvedRunCount ? value.aggregate_approved_net : "Unavailable"}</CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Reconciliation</CardTitle>
            <CardDescription>All known dispositions</CardDescription>
          </CardHeader>
          <CardContent className="capitalize">{label(value.reconciliation_state)}</CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Provider boundary</CardTitle>
            <CardDescription>No provider selected</CardDescription>
          </CardHeader>
          <CardContent className="text-sm capitalize">
            Filing · {label(value.provider_readiness.filing)}
            <br />
            Payment · {label(value.provider_readiness.payment)}
            <br />
            Remittance · {label(value.provider_readiness.remittance)}
          </CardContent>
        </Card>
      </section>
      <section className="grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader>
            <CardTitle>Payroll runs</CardTitle>
            <CardDescription>Assembly, review, and final approval</CardDescription>
          </CardHeader>
          <CardContent>
            <StateList values={value.run_counts} empty="No synthetic or operational runs." />
            <h3 className="mt-5 font-semibold">Employee dispositions</h3>
            <StateList values={value.member_dispositions} empty="No run population assembled." />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Payments</CardTitle>
            <CardDescription>Release and settlement evidence</CardDescription>
          </CardHeader>
          <CardContent>
            <StateList values={value.payment_counts} empty="No payment authority prepared." />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Remittance</CardTitle>
            <CardDescription>Tax, deduction, and benefit obligations</CardDescription>
          </CardHeader>
          <CardContent>
            <StateList values={value.remittance_counts} empty="No remittance obligations identified." />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Reporting & compliance</CardTitle>
            <CardDescription>Period, quarter, annual, and prepared packages</CardDescription>
          </CardHeader>
          <CardContent>
            <StateList values={value.reporting_counts} empty="No reporting snapshot prepared." />
            <p className="mt-4 text-sm">
              Configured schemas: <strong>{schemas.data?.length ?? 0}</strong>
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Pay statements</CardTitle>
            <CardDescription>Issued history and protected artifacts</CardDescription>
          </CardHeader>
          <CardContent>
            <StateList values={value.statement_counts} empty="No statement issued." />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Adjustments</CardTitle>
            <CardDescription>Correction and off-cycle authority</CardDescription>
          </CardHeader>
          <CardContent>
            <StateList values={value.adjustment_counts} empty="No open adjustment authority." />
          </CardContent>
        </Card>
      </section>
      <Card>
        <CardHeader>
          <CardTitle>Operating payroll register</CardTitle>
          <CardDescription>Accepted evidence and exact blockers. Approval does not move money, file taxes, or post Accounting.</CardDescription>
        </CardHeader>
        <CardContent>
          {registers.data?.length ? (
            <div className="space-y-5">
              {registers.data.map((register) => {
                const hasCalculatedMember = register.members.some((member) => member.calculation_digest != null);
                return (
                  <section key={register.run_id} className="space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold">
                      {register.period_start} – {register.period_end} · {label(register.lifecycle)} / {label(register.review_state)}
                    </h3><div className="flex flex-wrap gap-2">{canCalculateRuns && <Button size="small" variant="outline" disabled={runActions.calculate.isPending || register.lifecycle === "approved" || register.lifecycle === "closed"} onClick={() => void runActions.calculate.mutateAsync({ runId: register.run_id, idempotencyKey: crypto.randomUUID() })}>Calculate</Button>}{canReviewRuns && <Button size="small" variant="outline" disabled={runActions.review.isPending || !(register.lifecycle === "assembled" && hasCalculatedMember)} onClick={() => void runActions.review.mutateAsync({ runId: register.run_id, reason: "Operator reviewed Payroll register" })}>Review Payroll</Button>}{canReviewRuns && register.lifecycle === "under_review" && <Button size="small" variant="outline" disabled={runActions.acceptReview.isPending} onClick={() => void runActions.acceptReview.mutateAsync({ runId: register.run_id, reason: "Operator accepted reviewed Payroll register" })}>Accept Review</Button>}{canApproveRuns && <Button size="small" disabled={runActions.approve.isPending || register.lifecycle !== "reviewed" || register.review_state !== "accepted"} onClick={() => void runActions.approve.mutateAsync({ runId: register.run_id, reason: "Owner approved Payroll register" })}>Approve Payroll</Button>}{canCloseRuns && <Button size="small" disabled={runActions.close.isPending || register.lifecycle !== "approved"} onClick={() => void runActions.close.mutateAsync({ runId: register.run_id, reason: "Operator confirmed Payroll register review", idempotencyKey: crypto.randomUUID() })}>Close Payroll</Button>}</div></div>
                    <div className="overflow-x-auto">
                      <table className="w-full text-sm">
                        <thead>
                          <tr className="text-left">
                            <th>Employee</th>
                            <th>Accepted</th>
                            <th>Regular / OT</th>
                            <th>Gross</th>
                            <th>Withholding</th>
                            <th>Deductions</th>
                            <th>Net</th>
                            <th>Employer liability</th>
                            <th>Status / exceptions</th>
                          </tr>
                        </thead>
                        <tbody>
                          {register.members.map((member) => (
                            <tr className="border-b border-stroke" key={member.employee_id}>
                              <td className="py-3">
                                {member.employee_name}
                                <br />
                                <span className="text-content-muted">{member.employee_number}</span>
                              </td>
                              <td>{member.accepted_minutes === null ? "Unavailable" : `${member.accepted_minutes / 60} h`}</td>
                              <td>{member.regular_minutes === null ? "Unavailable" : `${member.regular_minutes / 60} / ${(member.overtime_minutes ?? 0) / 60} h`}</td>
                              <td>
                                {member.gross ?? "Unavailable"}
                                {(member.earnings ?? []).length > 0 && (
                                  <ul className="mt-1 text-xs text-content-muted" aria-label={`${member.employee_name} earnings detail`}>
                                    {(member.earnings ?? []).map((earning, index) => (
                                      <li key={`${earningDetail(earning)}-${index}`}>{earningDetail(earning)}</li>
                                    ))}
                                  </ul>
                                )}
                              </td>
                              <td>{member.employee_taxes ?? "Unavailable"}</td>
                              <td>{member.deductions ?? "Unavailable"}</td>
                              <td>{member.net_pay ?? "Unavailable"}</td>
                              <td>{member.employer_liabilities ?? "Unavailable"}</td>
                              <td>
                                {label(member.status)}
                                {member.blockers.length ? (
                                  <ul>
                                    {member.blockers.map((blocker) => (
                                      <li key={blocker}>{label(blocker)}</li>
                                    ))}
                                  </ul>
                                ) : null}
                                {canManagePaperChecks && (register.lifecycle === "approved" || register.lifecycle === "closed") ? (
                                  <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={(event) => { event.preventDefault(); const data = new FormData(event.currentTarget); void runActions.issuePaperCheck.mutateAsync({ runId: register.run_id, body: { employee_id: member.employee_id, check_number: String(data.get("check_number")), issue_date: String(data.get("issue_date")), idempotency_key: crypto.randomUUID() } }).then((result) => { const checkId = typeof result.check_id === "string" ? result.check_id : null; if (checkId) setPaperChecks((current) => ({ ...current, [checkId]: { checkId, employeeId: member.employee_id, lifecycle: "issued" } })); }); }}>
                                    <label className="text-xs">Check number<input className="block w-28" name="check_number" required /></label>
                                    <label className="text-xs">Issue date<input className="block" name="issue_date" type="date" required /></label>
                                    <Button size="small" type="submit" disabled={runActions.issuePaperCheck.isPending}>Issue Paper Check</Button>
                                  </form>
                                ) : null}
                                {Object.values(paperChecks).filter((check) => check.employeeId === member.employee_id).map((check) => (
                                  <div className="mt-2 flex flex-wrap gap-2" key={check.checkId}>
                                    <span className="text-xs text-content-muted">Paper check · {check.lifecycle}</span>
                                    {check.lifecycle === "issued" && <Button size="small" variant="outline" onClick={() => void runActions.voidPaperCheck.mutateAsync({ checkId: check.checkId, reason: "Operator voided paper check", idempotencyKey: crypto.randomUUID() }).then(() => setPaperChecks((current) => ({ ...current, [check.checkId]: { ...check, lifecycle: "voided" } })))}>Void Paper Check</Button>}
                                    {check.lifecycle === "voided" && <Button size="small" variant="outline" onClick={() => { const number = window.prompt("Replacement check number"); if (!number) return; const date = window.prompt("Replacement issue date (YYYY-MM-DD)"); if (!date) return; void runActions.reissuePaperCheck.mutateAsync({ runId: register.run_id, body: { original_check_id: check.checkId, employee_id: check.employeeId, check_number: number, issue_date: date, idempotency_key: crypto.randomUUID() } }).then((result) => { const checkId = typeof result.check_id === "string" ? result.check_id : null; if (checkId) setPaperChecks((current) => ({ ...current, [checkId]: { checkId, employeeId: check.employeeId, lifecycle: "reissued" } })); }); }}>Reissue Paper Check</Button>}
                                  </div>
                                ))}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <p className="text-sm text-content-muted">
                      {hasCalculatedMember ? (
                        <>
                          Period liabilities: employee withholding {register.liability_totals.employee_taxes} · deductions {register.liability_totals.employee_deductions} · employer liabilities {register.liability_totals.employer_liabilities}.
                        </>
                      ) : (
                        <>Period liabilities unavailable until at least one Employee has an admitted calculation.</>
                      )}{" "}
                      Manual filing/payment required.
                    </p>
                  </section>
                );
              })}
            </div>
          ) : (
            <p className="text-content-muted">No operating Payroll register has been assembled. Missing real Employee inputs remain unaccepted—not zero.</p>
          )}
        </CardContent>
      </Card>
      {canReadPaperChecks && (
        <Card>
          <CardHeader>
            <CardTitle>Issued paper-check evidence</CardTitle>
            <CardDescription>Durable check evidence for this company. Recording evidence does not issue funds or claim bank settlement.</CardDescription>
          </CardHeader>
          <CardContent>
            {persistedPaperChecks.isPending && <Spinner label="Loading paper-check evidence" />}
            {persistedPaperChecks.isError && <Alert variant="danger">Paper-check evidence could not be loaded. No payment status was inferred.</Alert>}
            {persistedPaperChecks.data?.length ? (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead><tr className="border-b border-stroke"><th className="py-2">Issue date</th><th>Employee</th><th>Check</th><th>Amount</th><th>Lifecycle</th><th>Evidence</th></tr></thead>
                  <tbody>{persistedPaperChecks.data.map((check) => (
                    <tr className="border-b border-stroke" key={check.id}>
                      <td className="py-2">{check.issue_date}</td>
                      <td>{check.employee_name}<span className="block text-content-muted">{check.employee_number ?? "Employee number unavailable"}</span></td>
                      <td>{check.check_number}</td>
                      <td>{check.currency} {check.amount}</td>
                      <td className="capitalize">{label(check.lifecycle)}</td>
                      <td><code className="text-xs">{check.evidence_digest.slice(0, 12)}…</code></td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            ) : <p className="text-content-muted">No durable paper-check evidence has been recorded for this company.</p>}
          </CardContent>
        </Card>
      )}
      {canReadStatements && (
        <Card>
          <CardHeader>
            <CardTitle>Issued pay statements</CardTitle>
            <CardDescription>Company-scoped issued statements with protected artifact access. Statement retrieval is read-only.</CardDescription>
          </CardHeader>
          <CardContent>
            {administrativeStatements.isPending && <Spinner label="Loading issued pay statements" />}
            {administrativeStatements.isError && <Alert variant="danger">Issued pay statements could not be loaded. No payroll value was inferred.</Alert>}
            {administrativeStatements.data?.length ? (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead><tr className="border-b border-stroke"><th className="py-2">Employee</th><th>Period</th><th>Gross</th><th>Net</th><th>Payment</th><th>Artifact</th></tr></thead>
                  <tbody>{administrativeStatements.data.map((statement) => {
                    const content = statement.content;
                    const period = `${String(content.period_start ?? "Unavailable")} – ${String(content.period_end ?? "Unavailable")}`;
                    return (
                      <tr className="border-b border-stroke" key={statement.id}>
                        <td className="py-2">{statement.employee_name}<span className="block text-content-muted">{statement.employee_number ?? "Employee number unavailable"}</span></td>
                        <td>{period}</td>
                        <td>{content.gross_pay == null ? "Unavailable" : `${statement.currency} ${String(content.gross_pay)}`}</td>
                        <td>{content.net_pay == null ? "Unavailable" : `${statement.currency} ${String(content.net_pay)}`}</td>
                        <td className="capitalize">{label(statement.payment_status)}</td>
                        <td><a className="font-semibold text-action-primary underline" href={`/api/v1/payroll/pay-statements/${encodeURIComponent(statement.id)}/artifact`} target="_blank" rel="noreferrer">Open statement</a></td>
                      </tr>
                    );
                  })}</tbody>
                </table>
              </div>
            ) : <p className="text-content-muted">No issued pay statements have been recorded for this company.</p>}
          </CardContent>
        </Card>
      )}
      <Card>
        <CardHeader>
          <CardTitle>Reporting history</CardTitle>
          <CardDescription>Authoritative totals remain permission-protected; incomplete history is never presented as YTD.</CardDescription>
        </CardHeader>
        <CardContent>
          {reports.data?.length ? (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left">
                    <th>Period</th>
                    <th>Scope</th>
                    <th>State</th>
                    <th>Blockers</th>
                  </tr>
                </thead>
                <tbody>
                  {reports.data.map((report) => (
                    <tr className="border-b border-stroke" key={report.id}>
                      <td className="py-3">
                        {report.period_start} – {report.period_end}
                      </td>
                      <td className="capitalize">{label(report.period_kind)}</td>
                      <td className="capitalize">{label(report.state)}</td>
                      <td>{report.blockers.length ? report.blockers.map(label).join(", ") : "None"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-content-muted">No Payroll reports have been admitted.</p>
          )}
        </CardContent>
      </Card>
        </div>
      </details>}
    </div>
  );
}
