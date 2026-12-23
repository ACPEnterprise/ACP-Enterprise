import { Link } from "react-router";
import { PayrollPolicySetup } from "../components/payroll/PayrollPolicySetup";

export function PayrollPolicyRoute() {
  return <div className="mx-auto max-w-7xl space-y-6 pb-12">
    <header>
      <h1 className="text-2xl font-bold sm:text-3xl">Payroll Policy</h1>
      <Link className="mt-2 inline-block font-semibold text-action-primary underline" to="/payroll">← Payroll home</Link>
    </header>
    <PayrollPolicySetup />
  </div>;
}
