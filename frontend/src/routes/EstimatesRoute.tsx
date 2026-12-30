import { useMemo, useState, type FormEvent } from "react";
import axios from "axios";
import { Link, useSearchParams } from "react-router";

import { useAuth, useHasPermission } from "../auth";
import { useEstimateLia } from "../hooks/useLia";
import { useLuminaryPlanning } from "../hooks/useLuminary";
import { useCustomerDetail, useCustomerSearch } from "../hooks/useCustomers";
import { useEstimate, useEstimateMutations } from "../hooks/useEstimates";
import { usePriceBook, usePriceBookMutations } from "../hooks/usePriceBook";
import { EstimateDecisionControls } from "../components/estimates/EstimateDecisionControls";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Field,
  Input,
  Spinner,
  Textarea,
} from "../ui";

function money(value: string | number, currency = "USD") {
  return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(Number(value));
}

type DraftLine = {
  key: string;
  itemId?: string;
  title: string;
  description: string;
  quantity: string;
  unitPrice: string;
  unit: string;
  pricingMethod?: "flat_rate" | "custom";
  pricingMode?: "enter" | "calculate";
  materialCostTotal?: string;
  materialMarkupPercent?: string;
  materialMarkupMethod?: "fixed_percentage" | "tiered_cost";
  materialMarkupTiers?: Array<{ cost_from: string; cost_to: string | null; multiplier: string }>;
  materialKey?: string;
  materialCategory?: string;
  materialSpecificMarkupPercent?: string;
  materialCategoryMarkupPercent?: string;
  minimumMaterialSellingPrice?: string;
  estimatedLaborHours?: string;
  laborRecoveryRate?: string;
  otherDirectCost?: string;
  minimumServiceCharge?: string;
  roundingMethod?: "nearest_cent" | "nearest_dollar" | "nearest_five_dollars";
  pricingPolicyReference?: string;
  pricingStatus?: "READY" | "PENDING_PRICING" | "CALCULATED" | "ENTERED";
  proposalLineId?: string;
  pricingResult?: {
    gross_profit_before_unentered_labor_burden: string;
    contribution_toward_overhead: string;
  };
  source: "price_book" | "custom";
};

type EstimateLiaProposal = {
  interpretation: string;
  lines: Array<{
    proposal_line_id: string;
    title: string;
    customer_description: string;
    quantity: string;
    material_cost_total: string | null;
    estimated_labor_hours: string | null;
    pricing_status: "READY" | "PENDING_PRICING";
    missing_inputs: string[];
    recommended_selling_price: string | null;
    material_selling_price: string | null;
    labor_recovery: string | null;
    pricing_policy_reference: string | null;
    pricing_explanation: string | null;
    material_markup_percent: string | null;
    material_markup_method: "fixed_percentage" | "tiered_cost";
    material_markup_tiers: Array<{ cost_from: string; cost_to: string | null; multiplier: string }>;
    material_key: string | null;
    material_category: string | null;
    material_specific_markup_percent: string | null;
    material_category_markup_percent: string | null;
    minimum_material_selling_price: string | null;
    labor_recovery_rate: string | null;
    minimum_service_charge: string | null;
    rounding_method: string | null;
  }>;
  questions: string[];
  pricing_policy_status: "active" | "missing" | "incomplete";
  pricing_policy_message: string | null;
};

function recoveryMessage(error: unknown) {
  if (axios.isAxiosError(error)) {
    const recovery = (error.response?.data as { detail?: { recovery?: string } })?.detail?.recovery;
    if (recovery === "RETRY_AFTER_REFRESH") return "Estimate authority changed. Refresh and try again.";
    if (recovery === "USER_CORRECTION_REQUIRED") return "Review the highlighted estimate information and try again.";
    if (recovery === "OWNER_ADMIN_ACTION_REQUIRED") return "An owner or administrator must approve this estimate action.";
  }
  return "The estimate was not saved. Your work remains on screen.";
}

function customerName(customer: { display_name?: string; business_name?: string | null }) {
  return customer.display_name || customer.business_name || "Unnamed customer";
}

type SearchItem = { id: string; name: string; description: string; unitPrice: string; unit: string; pricingMethod: "flat_rate" | "custom" };

function proposalDraftLine(proposalLine: EstimateLiaProposal["lines"][number], policy?: { assessment_id: string | null; inputs: Record<string, string | null> }): DraftLine {
  return {
    key: crypto.randomUUID(),
    title: proposalLine.title,
    description: proposalLine.customer_description,
    quantity: proposalLine.quantity,
    unitPrice: proposalLine.recommended_selling_price ?? "",
    unit: "each",
    pricingMethod: "custom",
    pricingMode: "calculate",
    materialCostTotal: proposalLine.material_cost_total ?? "",
    materialMarkupPercent: proposalLine.material_markup_percent ?? policy?.inputs.material_markup_percent ?? "",
    materialMarkupMethod: proposalLine.material_markup_method,
    materialMarkupTiers: proposalLine.material_markup_tiers,
    materialKey: proposalLine.material_key ?? undefined,
    materialCategory: proposalLine.material_category ?? undefined,
    materialSpecificMarkupPercent: proposalLine.material_specific_markup_percent ?? undefined,
    materialCategoryMarkupPercent: proposalLine.material_category_markup_percent ?? undefined,
    estimatedLaborHours: proposalLine.estimated_labor_hours ?? "",
    laborRecoveryRate: proposalLine.labor_recovery_rate ?? policy?.inputs.labor_recovery_rate ?? "",
    otherDirectCost: "",
    minimumServiceCharge: proposalLine.minimum_service_charge ?? "",
    minimumMaterialSellingPrice: proposalLine.minimum_material_selling_price ?? "",
    roundingMethod: proposalLine.rounding_method as DraftLine["roundingMethod"],
    pricingPolicyReference: proposalLine.pricing_policy_reference ?? policy?.assessment_id ?? "",
    pricingStatus: proposalLine.pricing_status === "READY" ? "CALCULATED" : "PENDING_PRICING",
    proposalLineId: proposalLine.proposal_line_id,
    source: "custom",
  };
}

function EstimateHome({
  canReadCustomers,
  canReadPriceBook,
  branchId,
  onBuild,
  onBuildWithLia,
  onChooseCustomer,
  onChoosePriceBook,
}: {
  canReadCustomers: boolean;
  canReadPriceBook: boolean;
  branchId: string;
  onBuild: () => void;
  onBuildWithLia: (proposal: EstimateLiaProposal) => void;
  onChooseCustomer: (id: string) => void;
  onChoosePriceBook: (item: SearchItem) => void;
}) {
  const [customerInput, setCustomerInput] = useState("");
  const [customerQuery, setCustomerQuery] = useState("");
  const [priceBookInput, setPriceBookInput] = useState("");
  const [priceBookQuery, setPriceBookQuery] = useState("");
  const [liaQuestion, setLiaQuestion] = useState("");
  const lia = useEstimateLia();
  const customers = useCustomerSearch({ query: customerQuery || undefined, sort_by: "display_name", sort_direction: "asc", record_state: "current", page: 1, page_size: 8 }, canReadCustomers && Boolean(customerQuery));
  const priceBook = usePriceBook(branchId || undefined, canReadPriceBook && Boolean(branchId) && Boolean(priceBookQuery), { search: priceBookQuery || undefined, itemStatus: "active", sellableOnly: true, limit: 12 });
  const services = priceBook.data?.service_items.filter((item) => item.current_version_id) ?? [];
  const currentPrice = (itemId: string) => {
    const item = priceBook.data?.service_items.find((candidate) => candidate.id === itemId);
    return priceBook.data?.versions.find((version) => version.id === item?.current_version_id)?.unit_price ?? "0";
  };
  const ask = async (event: FormEvent) => {
    event.preventDefault();
    if (!liaQuestion.trim()) return;
    await lia.mutateAsync({ branch_id: branchId, job_description: liaQuestion.trim() });
  };
  return (
    <div className="mx-auto max-w-6xl space-y-6 pb-12">
      <header><p className="text-sm font-semibold text-action-primary">Sales</p><h1 className="mt-1 text-2xl font-bold sm:text-3xl">Estimates</h1><p className="mt-2 text-content-muted">Find the customer, choose the work, and prepare a clear customer estimate.</p></header>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="primary-work-panel"><CardHeader><CardTitle>Search Customer</CardTitle><CardDescription>Find a customer by name, phone, email, or address.</CardDescription></CardHeader><CardContent>
          <form className="flex gap-2" onSubmit={(event) => { event.preventDefault(); setCustomerQuery(customerInput.trim()); }}><Input aria-label="Search Customer" value={customerInput} onChange={(event) => setCustomerInput(event.target.value)} placeholder="Customer name or phone" disabled={!canReadCustomers} /><Button type="submit" disabled={!canReadCustomers || !customerInput.trim()}>Search</Button></form>
          {customers.data?.items.length ? <div className="mt-3 space-y-2">{customers.data.items.map((customer) => <button className="block w-full rounded-lg border border-stroke p-3 text-left hover:border-action-primary" type="button" key={customer.id} onClick={() => onChooseCustomer(customer.id)}><span className="font-semibold">{customerName(customer)}</span><span className="ml-2 text-sm text-content-muted">{customer.primary_phone || customer.email || ""}</span></button>)}</div> : null}
          {customerQuery && !customers.isPending && customers.data && !customers.data.items.length ? <p className="mt-3 text-sm text-content-muted">No matching customer found.</p> : null}<Link className="mt-3 inline-block text-sm text-action-primary hover:underline" to="/customers?create=1">Add New Customer</Link>
        </CardContent></Card>
        <Card className="primary-work-panel"><CardHeader><CardTitle>Search Price Book</CardTitle><CardDescription>Find approved services and materials without browsing the whole catalog.</CardDescription></CardHeader><CardContent>
          <form className="flex gap-2" onSubmit={(event) => { event.preventDefault(); setPriceBookQuery(priceBookInput.trim()); }}><Input aria-label="Search Price Book" value={priceBookInput} onChange={(event) => setPriceBookInput(event.target.value)} placeholder="Sink, faucet, repair, material" disabled={!canReadPriceBook || !branchId} /><Button type="submit" disabled={!canReadPriceBook || !branchId || !priceBookInput.trim()}>Search</Button></form>
          {services.length ? <div className="mt-3 space-y-2">{services.slice(0, 6).map((item) => <button className="block w-full rounded-lg border border-stroke p-3 text-left hover:border-action-primary" type="button" key={item.id} onClick={() => onChoosePriceBook({ id: item.id, name: item.name, description: item.customer_description, unitPrice: currentPrice(item.id), unit: item.unit_of_measure, pricingMethod: item.pricing_method })}><span className="font-semibold">{item.name}</span><span className="ml-2 text-sm text-content-muted">{item.item_type} · {money(currentPrice(item.id))}</span></button>)}</div> : null}
          {priceBookQuery && !priceBook.isPending && !services.length ? <p className="mt-3 text-sm text-content-muted">No matching approved Price Book item found.</p> : null}
        </CardContent></Card>
        <Card className="primary-work-panel"><CardHeader><CardTitle>ASK LIA</CardTitle><CardDescription>Describe requested work in ordinary language. LIA helps clarify scope, materials, labor, and pricing evidence.</CardDescription></CardHeader><CardContent>
          <form className="space-y-3" onSubmit={ask}><Textarea aria-label="Ask LIA about requested work" value={liaQuestion} onChange={(event) => setLiaQuestion(event.target.value)} placeholder="Supply and replace a utility sink, faucet, and hot water line" /><Button type="submit" disabled={lia.isPending || !liaQuestion.trim()} loading={lia.isPending}>Ask LIA</Button></form>
          {lia.data ? <div className="mt-4 space-y-2"><Alert variant={lia.data.pricing_policy_status === "active" ? "success" : "warning"} title="LIA estimate plan">{lia.data.interpretation}</Alert>{lia.data.pricing_policy_status !== "active" && lia.data.pricing_policy_message ? <p className="rounded-lg border border-status-warning/40 bg-status-warning/10 p-3 text-sm">{lia.data.pricing_policy_message}</p> : null}{lia.data.lines.map((line) => <div className="rounded-lg border border-stroke p-3" key={line.proposal_line_id}><strong>{line.title}</strong><p className="text-sm text-content-muted">{line.customer_description}</p><Badge variant={line.pricing_status === "READY" ? "success" : "warning"}>{line.pricing_status === "READY" ? "Ready for pricing" : "Needs pricing inputs"}</Badge></div>)}<Button type="button" variant="outline" onClick={() => onBuildWithLia(lia.data!)}>Build Estimate with these services</Button></div> : null}
        </CardContent></Card>
        <Card className="primary-work-panel"><CardHeader><CardTitle>Build Estimate</CardTitle><CardDescription>Start with a customer, a Price Book item, LIA guidance, or your own line items.</CardDescription></CardHeader><CardContent><Button fullWidth onClick={onBuild}>Build Estimate</Button><p className="mt-3 text-sm text-content-muted">Add, edit, and remove lines before saving the draft.</p></CardContent></Card>
      </div>
    </div>
  );
}

function EstimateWorkspace({
  initialCustomerId,
  initialLine,
  initialLiaProposal,
  onBack,
  onSaved,
}: {
  initialCustomerId: string;
  initialLine?: DraftLine;
  initialLiaProposal?: EstimateLiaProposal;
  onBack: () => void;
  onSaved: (id: string) => void;
}) {
  const { activeCompany } = useAuth();
  const canManage = useHasPermission("COMPANY_ESTIMATE_MANAGE");
  const canReadCustomers = useHasPermission("COMPANY_CUSTOMER_READ");
  const canReadPriceBook = useHasPermission("COMPANY_PRICE_BOOK_READ");
  const canReadLuminary = useHasPermission("COMPANY_LUMINARY_READ");
  const branches = activeCompany?.branches ?? [];
  const automaticBranch = activeCompany?.default_branch_id ?? (branches.length === 1 ? branches[0].id : "");
  const [branchId, setBranchId] = useState(automaticBranch);
  const [customerId, setCustomerId] = useState(initialCustomerId);
  const [customerInput, setCustomerInput] = useState("");
  const [customerQuery, setCustomerQuery] = useState("");
  const [priceBookInput, setPriceBookInput] = useState("");
  const [priceBookQuery, setPriceBookQuery] = useState("");
  const [lines, setLines] = useState<DraftLine[]>(() => [
    ...(initialLine ? [initialLine] : []),
    ...(initialLiaProposal ? initialLiaProposal.lines.map((line) => proposalDraftLine(line)) : []),
  ]);
  const [title, setTitle] = useState("");
  const [notes, setNotes] = useState("");
  const [terms, setTerms] = useState("");
  const [discountType, setDiscountType] = useState<"" | "fixed" | "percentage">("");
  const [discountValue, setDiscountValue] = useState("");
  const [preview, setPreview] = useState(false);
  const [liaQuestion, setLiaQuestion] = useState("");
  const [liaProposal, setLiaProposal] = useState<EstimateLiaProposal | null>(initialLiaProposal ?? null);
  const [saveError, setSaveError] = useState("");
  const customers = useCustomerSearch({ query: customerQuery || undefined, sort_by: "display_name", sort_direction: "asc", record_state: "current", page: 1, page_size: 8 }, canReadCustomers && Boolean(customerQuery));
  const selectedCustomer = useCustomerDetail(customerId || null, canReadCustomers);
  const priceBook = usePriceBook(branchId || undefined, canReadPriceBook && Boolean(branchId) && Boolean(priceBookQuery), { search: priceBookQuery || undefined, itemStatus: "active", sellableOnly: true, limit: 12 });
  const mutations = useEstimateMutations();
  const snapshots = usePriceBookMutations();
  const lia = useEstimateLia();
  const planning = useLuminaryPlanning(canReadLuminary);
  const approvedPlanningInputs = planning.data?.status === "approved"
    ? planning.data.inputs
    : planning.data?.approved_policy?.inputs;
  const approvedPlanningId = planning.data?.status === "approved"
    ? planning.data.assessment_id
    : planning.data?.approved_policy?.assessment_id;
  const currentPriceFor = (itemId: string) => {
    const item = priceBook.data?.service_items.find((candidate) => candidate.id === itemId);
    return priceBook.data?.versions.find((version) => version.id === item?.current_version_id)?.unit_price ?? "0";
  };
  const addItem = (item: SearchItem) => {
    setLines((current) => [...current, { key: crypto.randomUUID(), itemId: item.id, title: item.name, description: item.description, quantity: "1", unitPrice: item.unitPrice, unit: item.unit, pricingMethod: item.pricingMethod, pricingStatus: "READY", source: "price_book" }]);
    setPriceBookInput("");
    setPriceBookQuery("");
  };
  const updateLine = (key: string, patch: Partial<DraftLine>) => setLines((current) => current.map((line) => line.key === key ? { ...line, ...patch } : line));
  const ask = async (event: FormEvent) => {
    event.preventDefault();
    if (!liaQuestion.trim()) return;
    const result = await lia.mutateAsync({ branch_id: branchId, job_description: liaQuestion.trim() });
    setLiaProposal(result);
  };
  const addProposalLine = (proposalLine: NonNullable<EstimateLiaProposal>["lines"][number]) => {
    if (lines.some((line) => line.proposalLineId === proposalLine.proposal_line_id)) return;
    setLines((current) => [...current, {
      key: crypto.randomUUID(),
      title: proposalLine.title,
      description: proposalLine.customer_description,
      quantity: proposalLine.quantity,
      unitPrice: proposalLine.recommended_selling_price ?? "",
      unit: "each",
      pricingMethod: "custom",
      pricingMode: "calculate",
      materialCostTotal: proposalLine.material_cost_total ?? "",
      materialMarkupPercent: proposalLine.material_markup_percent ?? approvedPlanningInputs?.material_markup_percent ?? "",
      materialMarkupMethod: proposalLine.material_markup_method,
      materialMarkupTiers: proposalLine.material_markup_tiers,
      materialKey: proposalLine.material_key ?? undefined,
      materialCategory: proposalLine.material_category ?? undefined,
      materialSpecificMarkupPercent: proposalLine.material_specific_markup_percent ?? undefined,
      materialCategoryMarkupPercent: proposalLine.material_category_markup_percent ?? undefined,
      estimatedLaborHours: proposalLine.estimated_labor_hours ?? "",
      laborRecoveryRate: proposalLine.labor_recovery_rate ?? approvedPlanningInputs?.labor_recovery_rate ?? "",
      otherDirectCost: "",
      minimumServiceCharge: proposalLine.minimum_service_charge ?? approvedPlanningInputs?.minimum_service_charge ?? "",
      minimumMaterialSellingPrice: proposalLine.minimum_material_selling_price ?? "",
      roundingMethod: proposalLine.rounding_method as DraftLine["roundingMethod"],
      pricingPolicyReference: proposalLine.pricing_policy_reference ?? approvedPlanningId ?? "",
      pricingStatus: proposalLine.pricing_status === "READY" ? "CALCULATED" : "PENDING_PRICING",
      proposalLineId: proposalLine.proposal_line_id,
      source: "custom",
    }]);
  };
  const calculateLine = async (line: DraftLine) => {
    const result = await snapshots.pricing.mutateAsync({
      pricing_method: line.pricingMode ?? "calculate",
      selling_price: line.unitPrice || undefined,
      material_cost_total: line.materialCostTotal || undefined,
      material_markup_percent: line.materialMarkupPercent || undefined,
      material_markup_method: line.materialMarkupMethod,
      material_markup_tiers: line.materialMarkupTiers,
      material_key: line.materialKey,
      material_category: line.materialCategory,
      material_specific_markup_percent: line.materialSpecificMarkupPercent,
      material_category_markup_percent: line.materialCategoryMarkupPercent,
      minimum_material_selling_price: line.minimumMaterialSellingPrice || undefined,
      estimated_labor_hours: line.estimatedLaborHours || undefined,
      labor_recovery_rate: line.laborRecoveryRate || undefined,
      other_direct_cost: line.otherDirectCost || undefined,
      minimum_service_charge: line.minimumServiceCharge || undefined,
      rounding_method: line.roundingMethod,
    });
    updateLine(line.key, {
      unitPrice: result.recommended_selling_price,
      pricingStatus: result.pricing_status as DraftLine["pricingStatus"],
      pricingResult: result,
    });
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSaveError("");
    if (!branchId || !customerId || !lines.length) { setSaveError("Select a customer, branch, and at least one line item."); return; }
    if (lines.some((line) => line.source === "custom" && (!line.unitPrice || line.pricingStatus === "PENDING_PRICING" || (line.pricingMode === "calculate" && Number(line.unitPrice) <= 0)))) { setSaveError("Complete pricing for each custom service before saving the estimate."); return; }
    try {
      const createdSnapshots = await Promise.all(lines.map((line) => line.itemId
        ? snapshots.snapshot.mutateAsync({ itemId: line.itemId, data: { branch_id: branchId, quantity: line.quantity, currency: "USD", effective_at: new Date().toISOString(), idempotency_key: `estimate-${crypto.randomUUID()}`, custom_unit_price: line.pricingMethod === "custom" ? line.unitPrice : undefined, custom_price_reason: line.pricingMethod === "custom" ? "Customer estimate workspace price" : undefined } })
        : snapshots.customSnapshot.mutateAsync({ branch_id: branchId, title: line.title, description: line.description || line.title, quantity: line.quantity, unit_price: line.unitPrice, currency: "USD", effective_at: new Date().toISOString(), idempotency_key: `custom-estimate-${crypto.randomUUID()}`, pricing_method: line.pricingMode ?? "enter", material_cost_total: line.materialCostTotal || "0", material_markup_percent: line.materialMarkupPercent || "0", material_markup_method: line.materialMarkupMethod, material_markup_tiers: line.materialMarkupTiers, material_key: line.materialKey, material_category: line.materialCategory, material_specific_markup_percent: line.materialSpecificMarkupPercent, material_category_markup_percent: line.materialCategoryMarkupPercent, minimum_material_selling_price: line.minimumMaterialSellingPrice || undefined, estimated_labor_hours: line.estimatedLaborHours || "0", labor_recovery_rate: line.laborRecoveryRate || "0", other_direct_cost: line.otherDirectCost || "0", minimum_service_charge: line.minimumServiceCharge || "0", rounding_method: line.roundingMethod, pricing_policy_reference: line.pricingPolicyReference || undefined })));
      const created = await mutations.create.mutateAsync({ branch_id: branchId, customer_id: customerId, service_location_id: selectedCustomer.data?.properties.find((location) => location.is_primary)?.id, proposal_title: title.trim() || lines[0].title, customer_message: notes.trim() || undefined, terms: terms.trim() || undefined, lines: lines.map((line, index) => ({ snapshot_id: createdSnapshots[index].id, title: line.title, description: line.description || undefined })), discount_type: discountType || undefined, discount_value: discountValue || undefined });
      onSaved(created.id);
    } catch (error) { setSaveError(recoveryMessage(error)); }
  };
  const subtotal = useMemo(() => lines.reduce((total, line) => total + Number(line.quantity || 0) * Number(line.unitPrice || 0), 0), [lines]);
  const discount = discountType === "percentage" ? subtotal * Number(discountValue || 0) / 100 : Number(discountValue || 0);
  return (
    <div className="mx-auto max-w-7xl space-y-5 pb-12">
      <div className="flex flex-wrap items-center justify-between gap-3"><div><button className="text-sm text-action-primary hover:underline" type="button" onClick={onBack}>← Back to Estimates</button><h1 className="mt-2 text-2xl font-bold">Build Estimate</h1><p className="mt-1 text-content-muted">Prepare the customer-facing estimate while LIA stays beside you.</p></div><Button variant="outline" onClick={() => setPreview((value) => !value)}>{preview ? "Close Preview" : "Preview Estimate"}</Button></div>
      {!branchId && branches.length > 1 ? <Card><CardContent><Field label="Branch"><select className="w-full rounded-lg border border-stroke bg-surface p-3" aria-label="Estimate branch" value={branchId} onChange={(event) => setBranchId(event.target.value)}><option value="">Select branch</option>{branches.map((branch) => <option key={branch.id} value={branch.id}>{branch.name}</option>)}</select></Field></CardContent></Card> : null}
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_23rem]">
        <form className="space-y-5" onSubmit={(event) => void submit(event)}>
          <Card className="primary-work-panel"><CardHeader><CardTitle>Customer and location</CardTitle><CardDescription>{selectedCustomer.data ? customerName(selectedCustomer.data) : "Search and select the customer for this estimate."}</CardDescription></CardHeader><CardContent className="space-y-3">
            <div className="flex gap-2"><Input aria-label="Find customer in estimate" value={customerInput} onChange={(event) => setCustomerInput(event.target.value)} placeholder="Search customer" /><Button type="button" onClick={() => setCustomerQuery(customerInput.trim())} disabled={!customerInput.trim()}>Search</Button></div>
            {customers.data?.items.length ? <div className="grid gap-2 sm:grid-cols-2">{customers.data.items.map((customer) => <button className="rounded-lg border border-stroke p-3 text-left hover:border-action-primary" type="button" key={customer.id} onClick={() => { setCustomerId(customer.id); setCustomerQuery(""); }}>{customerName(customer)}<span className="block text-sm text-content-muted">{customer.primary_phone || customer.email || ""}</span></button>)}</div> : null}
            {selectedCustomer.data?.properties.length ? <Field label="Service location"><select className="w-full rounded-lg border border-stroke bg-surface p-3" aria-label="Estimate service location" defaultValue={selectedCustomer.data.properties.find((location) => location.is_primary)?.id ?? ""}><option value="">Primary location</option>{selectedCustomer.data.properties.map((location) => <option key={location.id} value={location.id}>{location.address_line_1}, {location.city}</option>)}</select></Field> : null}
          </CardContent></Card>
          <Card className="primary-work-panel"><CardHeader><CardTitle>Estimate details</CardTitle><CardDescription>Add approved services or a custom line for review.</CardDescription></CardHeader><CardContent className="space-y-4">
            <Field label="Estimate title"><Input aria-label="Estimate title" value={title} onChange={(event) => setTitle(event.target.value)} placeholder="Defaults to the first line item" /></Field>
            <div className="flex gap-2"><Input aria-label="Search Price Book in estimate" value={priceBookInput} onChange={(event) => setPriceBookInput(event.target.value)} placeholder="Search services and materials" /><Button type="button" onClick={() => setPriceBookQuery(priceBookInput.trim())} disabled={!priceBookInput.trim() || !branchId}>Search</Button></div>
            {priceBook.data?.service_items.filter((item) => item.current_version_id).slice(0, 8).map((item) => <button className="mr-2 mb-2 rounded-full border border-stroke px-3 py-2 text-left text-sm hover:border-action-primary" type="button" key={item.id} onClick={() => addItem({ id: item.id, name: item.name, description: item.customer_description, unitPrice: currentPriceFor(item.id), unit: item.unit_of_measure, pricingMethod: item.pricing_method })}>{item.name} · {money(currentPriceFor(item.id))}</button>)}
            {!lines.length ? <p className="rounded-lg border border-dashed border-stroke p-4 text-sm text-content-muted">No line items yet. Search the Price Book, ask LIA, or add a custom line.</p> : null}
            {lines.map((line, index) => <div className="rounded-lg border-2 border-[#D62828] bg-surface-subtle p-4" key={line.key}>
              <div className="mb-3 flex items-center justify-between gap-2"><Badge variant={line.source === "price_book" ? "success" : "warning"}>{line.source === "price_book" ? "Price Book" : line.pricingStatus === "PENDING_PRICING" ? "Pending pricing" : "Custom service"}</Badge><Button type="button" variant="ghost" onClick={() => setLines((current) => current.filter((candidate) => candidate.key !== line.key))}>Remove</Button></div>
              <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_7rem_9rem]"><Field label={`Service ${index + 1} name`}><Input aria-label={`Line ${index + 1} title`} value={line.title} onChange={(event) => updateLine(line.key, { title: event.target.value })} /></Field><Field label="Quantity"><Input aria-label={`Line ${index + 1} quantity`} type="number" min="0.01" step="0.01" value={line.quantity} onChange={(event) => updateLine(line.key, { quantity: event.target.value })} /></Field><Field label="Selling price"><Input aria-label={`Line ${index + 1} unit price`} type="number" min="0" step="0.01" value={line.unitPrice} onChange={(event) => updateLine(line.key, { unitPrice: event.target.value, pricingStatus: "ENTERED" })} placeholder="Pending pricing" /></Field></div>
              <Field className="mt-3" label="Customer-facing description"><Textarea aria-label={`Line ${index + 1} customer description`} value={line.description} onChange={(event) => updateLine(line.key, { description: event.target.value })} /></Field>
              {line.source === "custom" ? <div className="mt-4 rounded-lg border border-stroke bg-surface p-4"><p className="font-semibold">Service pricing</p><div className="mt-3 grid gap-3 sm:grid-cols-2"><Field label="Pricing method"><select className="w-full rounded-lg border border-stroke bg-surface p-3" aria-label={`Line ${index + 1} pricing method`} value={line.pricingMode ?? "enter"} onChange={(event) => updateLine(line.key, { pricingMode: event.target.value as "enter" | "calculate", pricingStatus: "PENDING_PRICING" })}><option value="enter">Enter selling price</option><option value="calculate">Calculate selling price</option></select></Field><Field label="Material cost"><Input aria-label={`Line ${index + 1} material cost`} type="number" min="0" step="0.01" value={line.materialCostTotal ?? ""} onChange={(event) => updateLine(line.key, { materialCostTotal: event.target.value, pricingStatus: "PENDING_PRICING" })} /></Field><Field label="Material markup %"><Input aria-label={`Line ${index + 1} material markup`} type="number" min="0" step="0.01" value={line.materialMarkupPercent ?? ""} onChange={(event) => updateLine(line.key, { materialMarkupPercent: event.target.value, pricingStatus: "PENDING_PRICING" })} /></Field><Field label="Estimated labor hours"><Input aria-label={`Line ${index + 1} labor hours`} type="number" min="0" step="0.01" value={line.estimatedLaborHours ?? ""} onChange={(event) => updateLine(line.key, { estimatedLaborHours: event.target.value, pricingStatus: "PENDING_PRICING" })} /></Field><Field label="Labor recovery rate"><Input aria-label={`Line ${index + 1} labor recovery rate`} type="number" min="0" step="0.01" value={line.laborRecoveryRate ?? ""} onChange={(event) => updateLine(line.key, { laborRecoveryRate: event.target.value, pricingStatus: "PENDING_PRICING" })} /></Field><Field label="Other direct costs"><Input aria-label={`Line ${index + 1} other direct cost`} type="number" min="0" step="0.01" value={line.otherDirectCost ?? ""} onChange={(event) => updateLine(line.key, { otherDirectCost: event.target.value, pricingStatus: "PENDING_PRICING" })} /></Field></div><Button className="mt-3" type="button" variant="outline" onClick={() => void calculateLine(line)} disabled={(line.pricingMode ?? "enter") === "enter" || snapshots.pricing.isPending}>Calculate Selling Price</Button>{line.pricingResult ? <p className="mt-3 text-sm text-content-muted">Estimated gross profit before unentered labor burden: {money(line.pricingResult.gross_profit_before_unentered_labor_burden)}. Contribution toward overhead: {money(line.pricingResult.contribution_toward_overhead)}.</p> : null}</div> : null}
            </div>)}
            <Button type="button" variant="outline" onClick={() => setLines((current) => [...current, { key: crypto.randomUUID(), title: "", description: "", quantity: "1", unitPrice: "", unit: "each", pricingMethod: "custom", pricingMode: "calculate", materialMarkupPercent: approvedPlanningInputs?.material_markup_percent ?? "", laborRecoveryRate: approvedPlanningInputs?.labor_recovery_rate ?? "", minimumServiceCharge: approvedPlanningInputs?.minimum_service_charge ?? "", roundingMethod: approvedPlanningInputs?.rounding_method as DraftLine["roundingMethod"], pricingPolicyReference: approvedPlanningId ?? "", pricingStatus: "PENDING_PRICING", source: "custom" }])}>Add Line Item</Button>
          </CardContent></Card>
          <Card><CardHeader><CardTitle>Customer presentation</CardTitle><CardDescription>These notes appear on the customer-facing estimate.</CardDescription></CardHeader><CardContent className="grid gap-3"><Field label="Notes"><Textarea aria-label="Customer-facing notes" value={notes} onChange={(event) => setNotes(event.target.value)} placeholder="Problem and proposed solution" /></Field><Field label="Terms"><Textarea aria-label="Estimate terms" value={terms} onChange={(event) => setTerms(event.target.value)} placeholder="Optional terms" /></Field><div className="grid gap-3 sm:grid-cols-2"><Field label="Discount"><select className="w-full rounded-lg border border-stroke bg-surface p-3" aria-label="Discount type" value={discountType} onChange={(event) => setDiscountType(event.target.value as typeof discountType)}><option value="">No discount</option><option value="fixed">Fixed amount</option><option value="percentage">Percentage</option></select></Field><Field label="Discount amount"><Input aria-label="Discount value" type="number" min="0" step="0.01" value={discountValue} onChange={(event) => setDiscountValue(event.target.value)} disabled={!discountType} /></Field></div></CardContent></Card>
          {saveError ? <Alert variant="danger">{saveError}</Alert> : null}<div className="flex flex-wrap gap-3"><Button type="submit" disabled={!canManage || mutations.create.isPending || snapshots.snapshot.isPending || snapshots.customSnapshot.isPending || !lines.length} loading={mutations.create.isPending || snapshots.snapshot.isPending || snapshots.customSnapshot.isPending}>Save Draft</Button><Button type="button" variant="outline" onClick={() => setPreview(true)} disabled={!lines.length}>Preview Estimate</Button></div>
        </form>
        <aside className="space-y-5"><Card className="primary-work-panel xl:sticky xl:top-5"><CardHeader><CardTitle>ASK LIA</CardTitle><CardDescription>LIA organizes the requested work into reviewable services. Nothing is added until you choose it.</CardDescription></CardHeader><CardContent><form className="space-y-3" onSubmit={ask}><Textarea aria-label="Ask LIA in estimate workspace" value={liaQuestion} onChange={(event) => setLiaQuestion(event.target.value)} placeholder="I need to rebuild a water heater with two elements and a new anode" /><Button type="submit" disabled={lia.isPending || !liaQuestion.trim()} loading={lia.isPending}>Ask LIA</Button></form>{liaProposal ? <div className="mt-4 space-y-3"><Alert variant={liaProposal.pricing_policy_status === "active" ? "success" : "warning"} title="Estimate plan">{liaProposal.interpretation}</Alert>{liaProposal.pricing_policy_status !== "active" && liaProposal.pricing_policy_message ? <p className="rounded-lg border border-status-warning/40 bg-status-warning/10 p-3 text-sm">{liaProposal.pricing_policy_message}</p> : null}{liaProposal.questions.length ? <div className="rounded-lg border border-status-warning/40 bg-status-warning/10 p-3 text-sm"><strong>Still needed:</strong><ul className="mt-2 list-disc pl-5">{liaProposal.questions.map((question) => <li key={question}>{question}</li>)}</ul></div> : null}{liaProposal.lines.map((proposalLine) => <div className="rounded-lg border border-stroke p-3" key={proposalLine.proposal_line_id}><div className="flex items-start justify-between gap-2"><div><strong>{proposalLine.title}</strong><p className="text-sm text-content-muted">{proposalLine.customer_description}</p></div><Badge variant={proposalLine.pricing_status === "READY" ? "success" : "warning"}>{proposalLine.pricing_status === "READY" ? "Ready" : "Pending pricing"}</Badge></div><Button className="mt-3" type="button" variant="outline" onClick={() => addProposalLine(proposalLine)} disabled={lines.some((line) => line.proposalLineId === proposalLine.proposal_line_id)}>Use this service</Button></div>)}</div> : null}</CardContent></Card></aside>
      </div>
      {preview ? <Card className="primary-work-panel"><CardHeader><CardTitle>Customer estimate preview</CardTitle><CardDescription>Internal pricing and profitability guidance stays out of this customer-facing view.</CardDescription></CardHeader><CardContent><div className="rounded-lg bg-white p-5 text-slate-900"><h2 className="text-xl font-bold">{title || lines[0]?.title || "Estimate"}</h2><p className="mt-1 text-sm text-slate-600">{selectedCustomer.data ? customerName(selectedCustomer.data) : "Select a customer"}</p><ul className="mt-5 divide-y divide-slate-200">{lines.map((line) => <li className="flex justify-between gap-4 py-3" key={line.key}><span><strong>{line.title || "Untitled line"}</strong><span className="block text-sm text-slate-600">{line.description}</span></span><span>{money(Number(line.quantity || 0) * Number(line.unitPrice || 0))}</span></li>)}</ul><div className="mt-4 border-t border-slate-300 pt-3 text-right font-bold">Estimated total before tax: {money(Math.max(0, subtotal - discount))}</div></div></CardContent></Card> : null}
    </div>
  );
}

function EstimateDetail({ id, onBack }: { id: string; onBack: () => void }) {
  const canRead = useHasPermission("COMPANY_ESTIMATE_READ");
  const canManage = useHasPermission("COMPANY_ESTIMATE_MANAGE");
  const estimate = useEstimate(id, canRead);
  const customer = useCustomerDetail(estimate.data?.customer_id ?? null, canRead);
  const mutations = useEstimateMutations();
  if (!canRead) return <Alert variant="danger">You are not authorized to view Estimates.</Alert>;
  if (estimate.isPending) return <Spinner label="Loading estimate" />;
  if (estimate.isError || !estimate.data) return <Alert variant="danger">Estimate could not be loaded.</Alert>;
  const revision = estimate.data.current_revision;
  return <div className="mx-auto max-w-4xl space-y-5 pb-12"><button className="text-sm text-action-primary hover:underline" type="button" onClick={onBack}>← Back to Estimates</button><Card className="primary-work-panel"><CardHeader><div className="flex flex-wrap items-center justify-between gap-3"><div><CardTitle>{revision.proposal_title}</CardTitle><CardDescription>{estimate.data.estimate_number} · {customer.data ? customerName(customer.data) : "Customer"}</CardDescription></div><Badge variant="neutral">{estimate.data.status}</Badge></div></CardHeader><CardContent className="space-y-5"><ul className="space-y-3">{revision.lines.map((line) => <li className="rounded-lg border border-stroke p-4" key={line.id}><div className="flex justify-between gap-4"><div><strong>{line.title}</strong>{line.description ? <p className="text-sm text-content-muted">{line.description}</p> : null}<p className="text-xs text-content-muted">{line.quantity} × {money(line.unit_price, line.currency)}</p></div><span>{money(line.line_total, line.currency)}</span></div></li>)}</ul><dl className="ml-auto grid max-w-sm grid-cols-2 gap-2 text-right"><dt>Subtotal</dt><dd>{money(revision.subtotal_amount)}</dd><dt>Discount</dt><dd>−{money(revision.discount_amount)}</dd><dt>Tax</dt><dd>{money(revision.tax_amount)}</dd><dt className="font-bold">Total</dt><dd className="font-bold">{money(revision.total_amount)}</dd></dl>{revision.customer_message ? <p className="rounded-lg bg-surface-subtle p-4">{revision.customer_message}</p> : null}{revision.terms ? <p className="border-t border-stroke pt-4 text-sm text-content-muted"><strong>Terms:</strong> {revision.terms}</p> : null}{canManage ? <EstimateDecisionControls estimate={estimate.data} defaultCustomerName={customer.data ? customerName(customer.data) : ""} mutations={mutations} /> : null}</CardContent></Card></div>;
}

export function EstimatesRoute() {
  const { activeCompany } = useAuth();
  const canReadCustomers = useHasPermission("COMPANY_CUSTOMER_READ");
  const canReadPriceBook = useHasPermission("COMPANY_PRICE_BOOK_READ");
  const [params, setParams] = useSearchParams();
  const [workspace, setWorkspace] = useState(params.get("workspace") === "1");
  const id = params.get("id") ?? "";
  const initialCustomerId = params.get("customerId") ?? "";
  const branchId = activeCompany?.default_branch_id ?? (activeCompany?.branches.length === 1 ? activeCompany.branches[0].id : "");
  const [initialLine, setInitialLine] = useState<DraftLine>();
  const [initialLiaProposal, setInitialLiaProposal] = useState<EstimateLiaProposal>();
  const openHome = () => { setWorkspace(false); setParams({}); };
  const openWorkspace = (line?: DraftLine, customerId = "", proposal?: EstimateLiaProposal) => { setInitialLine(line); setInitialLiaProposal(proposal); setWorkspace(true); setParams({ workspace: "1", ...(customerId ? { customerId } : {}) }); };
  if (id) return <EstimateDetail id={id} onBack={openHome} />;
  if (workspace) return <EstimateWorkspace initialCustomerId={initialCustomerId} initialLine={initialLine} initialLiaProposal={initialLiaProposal} onBack={openHome} onSaved={(estimateId) => setParams({ id: estimateId })} />;
  return <EstimateHome canReadCustomers={canReadCustomers} canReadPriceBook={canReadPriceBook} branchId={branchId} onBuild={() => openWorkspace()} onBuildWithLia={(proposal) => openWorkspace(undefined, "", proposal)} onChooseCustomer={(customerId) => openWorkspace(undefined, customerId)} onChoosePriceBook={(item) => openWorkspace({ key: crypto.randomUUID(), itemId: item.id, title: item.name, description: item.description, quantity: "1", unitPrice: item.unitPrice, unit: item.unit, pricingMethod: item.pricingMethod, source: "price_book" })} />;
}
