import { useState, type FormEvent } from "react";
import { useAuth, useHasPermission } from "../auth";
import { ProcurementMatchWorkbench } from "../components/purchasing/ProcurementMatchWorkbench";
import {
  useAccountingAccounts,
} from "../hooks/useAccountingOperations";
import {
  useAPAging,
  useAPBills,
  useAPMappings,
  useAPMutations,
  useAPVendors,
} from "../hooks/useAccountsPayable";
import type { APBill } from "../types/accountsPayable";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Input,
  Select,
  Spinner,
} from "../ui";

const today = () => new Date().toISOString().slice(0, 10);

async function sha256(value: string): Promise<string> {
  const bytes = new TextEncoder().encode(value);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)]
    .map((item) => item.toString(16).padStart(2, "0"))
    .join("");
}

export function AccountsPayableRoute() {
  const { activeCompany } = useAuth();
  const canReadAP = useHasPermission("COMPANY_ACCOUNTS_PAYABLE_READ");
  const canReadReports = useHasPermission("COMPANY_ACCOUNTS_PAYABLE_REPORT_READ");
  const canManageVendors = useHasPermission("COMPANY_ACCOUNTS_PAYABLE_VENDOR_MANAGE");
  const canPrepare = useHasPermission("COMPANY_ACCOUNTS_PAYABLE_BILL_PREPARE");
  const canApprove = useHasPermission("COMPANY_ACCOUNTS_PAYABLE_BILL_APPROVE");
  const canReviewMatches = useHasPermission("COMPANY_ACCOUNTS_PAYABLE_MATCH_REVIEW");
  const canRead = canReadAP || canReadReports;
  const [asOf, setAsOf] = useState(today());
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [vendor, setVendor] = useState({
    code: "",
    legal_name: "",
    display_name: "",
    provenance: "manual",
    default_terms: "Net 30",
  });
  const [mapping, setMapping] = useState({
    mapping_key: "",
    classification: "expense",
    account_id: "",
    effective_from: today(),
    policy_version: "operator-approved-v1",
  });
  const [bill, setBill] = useState({
    branch_id: activeCompany?.default_branch_id ?? activeCompany?.branches[0]?.id ?? "",
    vendor_id: "",
    mapping_id: "",
    vendor_document_number: "",
    bill_date: today(),
    received_date: today(),
    due_date: today(),
    terms_snapshot: "Net 30",
    description: "",
    amount: "",
    evidence_reference: "",
  });
  const aging = useAPAging(asOf, canReadReports);
  const vendors = useAPVendors(canReadAP);
  const mappings = useAPMappings(canReadAP);
  const bills = useAPBills(canReadAP);
  const accounts = useAccountingAccounts();
  const mutations = useAPMutations();

  if (!activeCompany) {
    return <Alert variant="danger">Select an accessible Company before opening Accounts Payable.</Alert>;
  }
  if (!canRead) {
    return <Alert variant="danger">You are not authorized to view Accounts Payable.</Alert>;
  }

  const run = async (operation: () => Promise<unknown>, message: string) => {
    setError("");
    setNotice("");
    try {
      await operation();
      setNotice(message);
    } catch {
      setError("The AP change was not accepted. Refresh authoritative state and review the retained inputs.");
    }
  };

  const submitVendor = async (event: FormEvent) => {
    event.preventDefault();
    await run(async () => {
      await mutations.createVendor.mutateAsync(vendor);
      setVendor({ code: "", legal_name: "", display_name: "", provenance: "manual", default_terms: "Net 30" });
    }, "Vendor saved with a distinct accounting identity.");
  };

  const submitMapping = async (event: FormEvent) => {
    event.preventDefault();
    await run(async () => {
      await mutations.createMapping.mutateAsync(mapping);
      setMapping({ ...mapping, mapping_key: "" });
    }, "Finance-approved account mapping saved.");
  };

  const submitBill = async (event: FormEvent) => {
    event.preventDefault();
    const sourceIdentity = `operator:${crypto.randomUUID()}`;
    const evidence = {
      vendor_id: bill.vendor_id,
      vendor_document_number: bill.vendor_document_number,
      bill_date: bill.bill_date,
      amount: bill.amount,
      evidence_reference: bill.evidence_reference,
    };
    await run(async () => {
      await mutations.createBill.mutateAsync({
        branch_id: bill.branch_id,
        vendor_id: bill.vendor_id,
        vendor_document_number: bill.vendor_document_number,
        bill_date: bill.bill_date,
        received_date: bill.received_date,
        due_date: bill.due_date,
        terms_snapshot: bill.terms_snapshot,
        currency: "USD",
        source_system: "operator_entry",
        source_identity: sourceIdentity,
        source_digest: await sha256(JSON.stringify(evidence)),
        evidence_reference: bill.evidence_reference,
        idempotency_key: sourceIdentity,
        lines: [{
          description: bill.description,
          quantity: "1",
          unit: "each",
          net_amount: bill.amount,
          tax_amount: "0",
          mapping_id: bill.mapping_id,
          branch_id: bill.branch_id,
        }],
      });
      setBill({ ...bill, vendor_document_number: "", description: "", amount: "", evidence_reference: "" });
    }, "Draft bill saved. It has not been approved, posted, or paid.");
  };

  const transition = async (value: APBill, action: "submit" | "approve") => {
    await run(
      () => action === "submit"
        ? mutations.submitBill.mutateAsync(value)
        : mutations.approveBill.mutateAsync(value),
      action === "submit"
        ? "Bill submitted for independent approval."
        : "Bill approved. No disbursement or money movement occurred.",
    );
  };

  return (
    <div className="mx-auto max-w-6xl space-y-6 pb-12">
      <header>
        <p className="text-sm font-semibold text-action-primary">Financial Operations</p>
        <h1 className="mt-1 text-2xl font-bold sm:text-3xl">Accounts Payable</h1>
        <p className="mt-2 text-content-muted">Enter vendor liabilities, review approvals, and inspect aging without initiating payment.</p>
      </header>
      <Alert>AP is fail-closed: missing mappings, closed periods, duplicate evidence, and missing posting receipts remain explicit exceptions.</Alert>
      {notice && <Alert variant="success">{notice}</Alert>}
      {error && <Alert variant="danger">{error}</Alert>}

      {canReadAP && (
        <Card>
          <CardHeader>
            <CardTitle>Bill review queue</CardTitle>
            <CardDescription>Submission and approval are separate actions. Approval never releases payment.</CardDescription>
          </CardHeader>
          <CardContent>
            {bills.isPending ? <Spinner label="Loading AP bills" /> : bills.isError ? <Alert variant="danger">Bills could not be loaded.</Alert> : bills.data?.length ? (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[52rem] text-left text-sm">
                  <thead><tr><th>Bill</th><th>Vendor document</th><th>Due</th><th>Amount</th><th>Status</th><th>Accounting</th><th>Action</th></tr></thead>
                  <tbody>{bills.data.map((row) => (
                    <tr className="border-t border-stroke" key={row.id}>
                      <td className="py-3 font-medium">{row.bill_number} · {vendors.data?.find((vendorRow) => vendorRow.id === row.vendor_id)?.display_name ?? "Vendor identity unavailable"}</td>
                      <td>{row.vendor_document_number}</td><td>{row.due_date}</td>
                      <td>{row.open_amount} {row.currency}</td>
                      <td><Badge variant="neutral">{row.status}</Badge></td>
                      <td>{row.accounting_status}</td>
                      <td>{row.status === "draft" && canPrepare ? <Button variant="secondary" onClick={() => void transition(row, "submit")}>Submit for approval</Button> : row.status === "submitted" && canApprove ? <Button onClick={() => void transition(row, "approve")}>Approve bill</Button> : <span className="text-content-muted">No action</span>}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            ) : <p className="text-content-muted">No conventional vendor bills are recorded. Missing evidence is never reported as zero.</p>}
          </CardContent>
        </Card>
      )}

      {canPrepare && (
        <Card>
          <CardHeader><CardTitle>Enter vendor bill</CardTitle><CardDescription>Creates a draft with immutable source evidence. A separate approver is required.</CardDescription></CardHeader>
          <CardContent><form className="grid gap-3 sm:grid-cols-2" onSubmit={(event) => void submitBill(event)}>
            <label>Branch<Select required value={bill.branch_id} onChange={(event) => setBill({ ...bill, branch_id: event.target.value })}><option value="">Select Branch</option>{activeCompany.branches.map((branch) => <option key={branch.id} value={branch.id}>{branch.name}</option>)}</Select></label>
            <label>Vendor<Select aria-label="Bill vendor" required value={bill.vendor_id} onChange={(event) => setBill({ ...bill, vendor_id: event.target.value })}><option value="">Select vendor</option>{vendors.data?.filter((item) => item.status === "active").map((item) => <option key={item.id} value={item.id}>{item.display_name}</option>)}</Select></label>
            <label>Expense mapping<Select aria-label="Bill account mapping" required value={bill.mapping_id} onChange={(event) => setBill({ ...bill, mapping_id: event.target.value })}><option value="">Select approved mapping</option>{mappings.data?.map((item) => <option key={item.id} value={item.id}>{item.mapping_key} · {item.classification}</option>)}</Select></label>
            <Input aria-label="Vendor document number" required placeholder="Vendor invoice number" value={bill.vendor_document_number} onChange={(event) => setBill({ ...bill, vendor_document_number: event.target.value })} />
            <Input aria-label="Bill date" required type="date" value={bill.bill_date} onChange={(event) => setBill({ ...bill, bill_date: event.target.value })} />
            <Input aria-label="Received date" required type="date" value={bill.received_date} onChange={(event) => setBill({ ...bill, received_date: event.target.value })} />
            <Input aria-label="Due date" required type="date" value={bill.due_date} onChange={(event) => setBill({ ...bill, due_date: event.target.value })} />
            <Input aria-label="Payment terms" required value={bill.terms_snapshot} onChange={(event) => setBill({ ...bill, terms_snapshot: event.target.value })} />
            <Input aria-label="Bill description" required placeholder="What was purchased" value={bill.description} onChange={(event) => setBill({ ...bill, description: event.target.value })} />
            <Input aria-label="Bill amount" required min="0.01" step="0.01" type="number" value={bill.amount} onChange={(event) => setBill({ ...bill, amount: event.target.value })} />
            <Input aria-label="Bill evidence reference" required placeholder="Document or receipt reference" value={bill.evidence_reference} onChange={(event) => setBill({ ...bill, evidence_reference: event.target.value })} />
            <Button type="submit" loading={mutations.createBill.isPending}>Save draft bill</Button>
          </form></CardContent>
        </Card>
      )}

      {canReadReports && (
        <Card><CardHeader><CardTitle>Open-item aging inputs</CardTitle><CardDescription>Rows preserve bill and due-date evidence; missing evidence is not zero.</CardDescription></CardHeader><CardContent><label className="mb-3 block text-sm">As of <Input aria-label="Aging as of" type="date" value={asOf} onChange={(event) => setAsOf(event.target.value)} /></label>{aging.isPending ? <Spinner label="Loading AP aging" /> : aging.isError ? <Alert variant="danger">AP aging could not be loaded.</Alert> : aging.data?.length ? <ul className="space-y-2">{aging.data.map((row) => <li className="flex flex-wrap justify-between gap-2 rounded-lg border border-stroke p-3" key={row.bill_id}><span>{row.bill_number}</span><span>{row.open_amount} {row.currency} · {row.days_past_due} days past due · {row.status}</span></li>)}</ul> : <p className="text-content-muted">No conventional AP open items are recorded for this date. Missing evidence is never reported as zero.</p>}</CardContent></Card>
      )}

      {canReadAP && <ProcurementMatchWorkbench canReview={canReviewMatches} />}

      <div className="grid gap-6 lg:grid-cols-2">
        {canManageVendors && <Card><CardHeader><CardTitle>Create accounting vendor</CardTitle><CardDescription>Banking and tax credentials are not collected here.</CardDescription></CardHeader><CardContent><form className="grid gap-3" onSubmit={(event) => void submitVendor(event)}><Input aria-label="Vendor code" required value={vendor.code} onChange={(event) => setVendor({ ...vendor, code: event.target.value })} /><Input aria-label="Legal name" required value={vendor.legal_name} onChange={(event) => setVendor({ ...vendor, legal_name: event.target.value })} /><Input aria-label="Display name" required value={vendor.display_name} onChange={(event) => setVendor({ ...vendor, display_name: event.target.value })} /><Input aria-label="Default terms" value={vendor.default_terms} onChange={(event) => setVendor({ ...vendor, default_terms: event.target.value })} /><Button type="submit" loading={mutations.createVendor.isPending}>Create vendor</Button></form></CardContent></Card>}
        {canApprove && <Card><CardHeader><CardTitle>Create account mapping</CardTitle><CardDescription>Finance approval binds bill lines to an active native ledger account.</CardDescription></CardHeader><CardContent><form className="grid gap-3" onSubmit={(event) => void submitMapping(event)}><Input aria-label="Mapping key" required value={mapping.mapping_key} onChange={(event) => setMapping({ ...mapping, mapping_key: event.target.value })} /><label>Classification<Select aria-label="Mapping classification" value={mapping.classification} onChange={(event) => setMapping({ ...mapping, classification: event.target.value })}>{["expense", "prepaid", "fixed_asset", "inventory_asset", "tax", "freight", "discount", "cash", "clearing", "other"].map((value) => <option key={value}>{value}</option>)}</Select></label><label>Ledger account<Select aria-label="Mapping ledger account" required value={mapping.account_id} onChange={(event) => setMapping({ ...mapping, account_id: event.target.value })}><option value="">Select account</option>{accounts.data?.map((item) => <option key={item.id} value={item.id}>{item.code} · {item.name}</option>)}</Select></label><Input aria-label="Mapping effective date" required type="date" value={mapping.effective_from} onChange={(event) => setMapping({ ...mapping, effective_from: event.target.value })} /><Input aria-label="Mapping policy version" required value={mapping.policy_version} onChange={(event) => setMapping({ ...mapping, policy_version: event.target.value })} /><Button type="submit" loading={mutations.createMapping.isPending}>Approve mapping</Button></form></CardContent></Card>}
      </div>
    </div>
  );
}
