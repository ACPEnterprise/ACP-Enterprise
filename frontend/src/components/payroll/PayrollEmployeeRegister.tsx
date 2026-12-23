import { Link } from "react-router";
import type { PayrollEmployeeSourceRegister } from "../../api/payroll";
import { Alert, Card, CardContent, CardDescription, CardHeader, CardTitle } from "../../ui";

export function PayrollEmployeeRegister({ register, includedEmployeeIds }: { register: PayrollEmployeeSourceRegister | undefined; includedEmployeeIds?: string[] }) {
  if (!register) return null;
  const visibleEmployees = includedEmployeeIds
    ? register.employees.filter((employee) => includedEmployeeIds.includes(employee.employee_id))
    : register.employees;
  return <Card aria-label="Employee payroll information register">
    <CardHeader>
      <CardTitle>Employee payroll information</CardTitle>
      <CardDescription>Existing QuickBooks and historical information is shown first. Enter only the items listed as still needed.</CardDescription>
    </CardHeader>
    <CardContent className="space-y-4">
      <Alert variant="information">{visibleEmployees.length} employees are in this payroll cycle. Historical checks remain separate from this week&apos;s payroll.</Alert>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[1100px] text-left text-sm">
          <thead><tr className="border-b border-stroke"><th className="py-2">Employee</th><th>Already available</th><th>Recovered</th><th>Still needed from Lianne</th><th>Setup</th></tr></thead>
          <tbody>{visibleEmployees.map((employee) => <tr className="border-b border-stroke align-top" key={employee.employee_id}>
            <td className="py-3 font-semibold">{employee.employee_name}<span className="block text-xs font-normal text-content-muted">{employee.employee_number}</span><span className="block text-xs font-normal text-content-muted">{employee.source_status === "matched" ? `QuickBooks source · ${employee.source_as_of}` : "No unique QuickBooks source record"}</span></td>
            <td><ul className="list-disc pl-5">{employee.available_information.length ? employee.available_information.map((item) => <li key={item}>{item}</li>) : <li>Nothing verified from the source export</li>}</ul></td>
            <td><ul className="list-disc pl-5">{employee.recovered_information.length ? employee.recovered_information.map((item) => <li key={item}>{item}</li>) : <li>No value recovered</li>}</ul></td>
            <td><ul className="list-disc pl-5">{employee.missing_information.map((item) => <li key={item}>{item}</li>)}</ul></td>
            <td><Link className="font-semibold text-action-primary underline" to={`/payroll?employee=${employee.employee_id}#payroll-employee-${employee.employee_id}`}>Open setup</Link></td>
          </tr>)}</tbody>
        </table>
      </div>
    </CardContent>
  </Card>;
}
