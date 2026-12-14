import { Link } from "react-router";

import type { PayrollPeriodEmployee } from "../../api/payroll";
import { useHasPermission } from "../../auth";
import { useAdminTimecardOperations, useSealPayrollTimeInput } from "../../hooks/useWorkdayTime";
import { Alert, Button, Card, CardContent, CardDescription, CardHeader, CardTitle, Spinner } from "../../ui";

type Props = {
  payPeriodId: string;
  employees: PayrollPeriodEmployee[];
};

const formatHours = (minutes: number) => `${(minutes / 60).toFixed(2)} h`;

/** The operator-facing handoff from approved Time & Attendance into Payroll. */
export function PayrollWorkflowPanel({ payPeriodId, employees }: Props) {
  const canReadTime = useHasPermission("COMPANY_TIMEKEEPING_ADMIN_READ");
  const canApproveTime = useHasPermission("COMPANY_TIMEKEEPING_APPROVE");
  const timecards = useAdminTimecardOperations(payPeriodId, canReadTime);
  const seal = useSealPayrollTimeInput();

  if (!canReadTime) {
    return (
      <Card id="payroll-time-to-payroll">
        <CardHeader><CardTitle>Timecard → Payroll handoff</CardTitle></CardHeader>
        <CardContent><Alert variant="warning">Timecard-to-payroll review requires Timekeeping Administration read authority. No payroll input can be sealed from this screen.</Alert></CardContent>
      </Card>
    );
  }
  if (timecards.isPending) return <Card id="payroll-time-to-payroll"><CardContent><Spinner label="Loading accepted time for payroll" /></CardContent></Card>;
  if (timecards.isError || !timecards.data) {
    return (
      <Card id="payroll-time-to-payroll">
        <CardHeader><CardTitle>Timecard → Payroll handoff</CardTitle></CardHeader>
        <CardContent><Alert variant="danger">The selected period’s timecard review could not be loaded. Payroll input remains unchanged.</Alert></CardContent>
      </Card>
    );
  }

  const timecardByEmployee = new Map(timecards.data.employees.map((item) => [item.employee_id, item]));
  const acceptedCount = employees.filter((employee) => {
    const timecard = timecardByEmployee.get(employee.employee_id);
    return (
      timecard?.review_state === "ACCEPTED" &&
      timecard.accepted_minutes > 0 &&
      timecard.exception_codes.length === 0 &&
      !employee.exception_codes.some((code) => code.startsWith("TIME_"))
    );
  }).length;

  return (
    <Card id="payroll-time-to-payroll">
      <CardHeader>
        <CardTitle>Timecard → Payroll handoff</CardTitle>
        <CardDescription>Review the selected period’s accepted time, then seal the exact approved revisions into the payroll input snapshot. Sealing does not calculate or pay payroll.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-3" aria-label="Timecard payroll handoff summary">
          <div><span className="block text-sm text-content-muted">Employees in period</span><strong className="text-xl">{employees.length}</strong></div>
          <div><span className="block text-sm text-content-muted">Accepted time</span><strong className="text-xl">{acceptedCount} / {employees.length}</strong></div>
          <div><span className="block text-sm text-content-muted">Payroll input</span><strong className="text-xl">{canApproveTime ? "Sealing available" : "Approval authority required"}</strong></div>
        </div>
        {timecards.data.limitations.length > 0 && <Alert variant="information">{timecards.data.limitations.join(" ")}</Alert>}
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-left text-sm">
            <thead><tr className="text-content-muted"><th className="pb-2">Employee</th><th>Accepted time</th><th>Review state</th><th>Payroll readiness</th><th>Next action</th></tr></thead>
            <tbody>
              {employees.map((employee) => {
                const timecard = timecardByEmployee.get(employee.employee_id);
                const accepted = Boolean(
                  timecard?.review_state === "ACCEPTED" &&
                    timecard.accepted_minutes > 0 &&
                    timecard.exception_codes.length === 0 &&
                    !employee.exception_codes.some((code) => code.startsWith("TIME_")),
                );
                const payrollReady = accepted;
                return (
                  <tr className="border-t border-stroke align-top" key={employee.employee_id}>
                    <td className="py-3 font-semibold">{employee.display_name}<span className="block text-xs font-normal text-content-muted">{employee.employee_number}</span></td>
                    <td>{timecard ? formatHours(timecard.accepted_minutes) : "Unavailable"}</td>
                    <td>{timecard?.review_state ?? "Unavailable"}{timecard?.exception_codes.length ? <span className="block text-xs text-content-muted">{timecard.exception_codes.join(", ")}</span> : null}</td>
                    <td>{payrollReady ? "Payroll input present" : "Snapshot required"}</td>
                    <td>
                      {accepted && !payrollReady && canApproveTime ? (
                        <Button size="small" variant="outline" disabled={seal.isPending} onClick={() => void seal.mutateAsync({ payPeriodId, employeeId: employee.employee_id })}>Seal accepted time</Button>
                      ) : accepted && payrollReady ? (
                        "Ready for payroll"
                      ) : (
                        <Link className="font-semibold text-action-primary underline" to={`/employees?employee=${employee.employee_id}&period=${payPeriodId}#timecard-${employee.employee_id}`}>
                          {accepted ? "Request approval authority" : "Review timecard"}
                        </Link>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="text-xs text-content-muted">The handoff is company-scoped and permission-checked by the server. Missing, unapproved, overlapping, or corrected time remains an explicit blocker; it is never converted to zero hours.</p>
      </CardContent>
    </Card>
  );
}
