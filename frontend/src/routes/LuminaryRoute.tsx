import { useEffect, useState, type FormEvent } from "react";
import { isAxiosError } from "axios";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useHasPermission } from "../auth";
import type {
  LuminaryFinding,
  LuminaryObservation,
  LuminaryPlanningRequest,
  LuminaryPlanningAssessment,
  SourceCompletenessEntry,
} from "../api/luminary";
import {
  useAnalyzeLuminary,
  useLuminaryBriefing,
  useLuminaryOwnerEconomics,
  useLuminarySourceReadiness,
} from "../hooks/useLuminary";
import * as luminaryHooks from "../hooks/useLuminary";
import {
  Alert,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Field,
  Input,
  Spinner,
} from "../ui";

const localDate = (value: Date) =>
  `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, "0")}-${String(value.getDate()).padStart(2, "0")}`;
const today = localDate(new Date());
const monthStart = `${today.slice(0, 7)}-01`;
const rangeFor = (kind: "DAY" | "WEEK" | "MONTH" | "YEAR") => {
  const now = new Date();
  const end = localDate(now);
  if (kind === "DAY") return { start: end, end };
  if (kind === "MONTH") return { start: `${end.slice(0, 7)}-01`, end };
  if (kind === "YEAR") return { start: `${end.slice(0, 4)}-01-01`, end };
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const mondayOffset = (start.getDay() + 6) % 7;
  start.setDate(start.getDate() - mondayOffset);
  return { start: localDate(start), end };
};
const words = (value: string) => value.replaceAll("_", " ");
const ownerStatus = (value: string) => {
  const labels: Record<string, string> = {
    AVAILABLE: "Available",
    AUTHORITATIVE: "Measured",
    COMPLETE: "Complete",
    CONFLICTING: "Conflicting evidence",
    INCOMPLETE: "Incomplete",
    PARTIAL: "Partly measured",
    POLICY_REQUIRED: "Owner policy needed",
    READY: "Ready",
    STALE: "Needs refresh",
    UNAVAILABLE: "Not available",
  };
  return labels[value] ?? words(value);
};
const money = (item: LuminaryObservation) =>
  item.value_minor == null || !item.currency
    ? "Unavailable"
    : new Intl.NumberFormat(undefined, {
        style: "currency",
        currency: item.currency,
      }).format(item.value_minor / 100);

const parseMarkupTiers = (value: string) => value.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
  const [costFrom = "0", costTo = "", multiplier = ""] = line.split(",").map((part) => part.trim());
  return { cost_from: costFrom, cost_to: costTo, multiplier };
}).filter((tier) => tier.multiplier !== "");
const parseMarkupOverrides = (value: string) => Object.fromEntries(value.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
  const [key = "", percent = ""] = line.split(",").map((part) => part.trim());
  return [key, percent] as const;
}).filter(([key, percent]) => key && percent));
const minorMoney = (value: number | null, currency: string | null = "USD") =>
  value == null
    ? "Not yet available"
    : !currency
      ? "Currency unavailable"
      : new Intl.NumberFormat(undefined, {
          style: "currency",
          currency,
        }).format(value / 100);
const signedMinorMoney = (value: number | undefined, currency = "USD") =>
  value == null
    ? "Unavailable"
    : `${value > 0 ? "+" : ""}${new Intl.NumberFormat(undefined, {
        style: "currency",
        currency,
      }).format(value / 100)}`;

const observationDisplay = (item: LuminaryObservation) => {
  if (item.value_minor == null) return "Not available";
  if (item.unit === "minor_currency") return money(item);
  if (item.unit === "count") return `${item.value_minor.toLocaleString()} Jobs`;
  return `${item.value_minor.toLocaleString()} ${words(item.unit)}`;
};

function FindingCard({ finding }: { finding: LuminaryFinding }) {
  const warning = [
    "insufficient_evidence",
    "conflicting_evidence",
    "policy_required",
  ].includes(finding.finding_class) || finding.freshness === "stale";
  return (
    <Card tone={warning ? "warning" : "normal"}>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-semibold uppercase tracking-wide text-content-muted">
            {words(finding.finding_class)}
          </span>
          <span className="rounded-full bg-surface-muted px-2 py-1 text-xs">
            {finding.confidence_percent}% confidence ·{" "}
            {ownerStatus(finding.completeness)} · Evidence{" "}
            {ownerStatus(finding.freshness)}
          </span>
        </div>
        <CardTitle>{finding.title}</CardTitle>
        <CardDescription>{finding.summary}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {finding.observations.length ? (
          <div className="grid gap-2 sm:grid-cols-2">
            {finding.observations.map((item) => (
              <div
                className="rounded-lg bg-surface-muted p-3"
                key={item.metric}
              >
                <p className="text-xs capitalize text-content-muted">
                  {words(item.metric)}
                </p>
                <p className="break-words text-lg font-semibold">
                  {item.unit === "minor_currency"
                    ? money(item)
                    : observationDisplay(item)}
                </p>
              </div>
            ))}
          </div>
        ) : null}
        <div>
          <h3 className="text-sm font-semibold">Why this exists</h3>
          <p className="text-sm text-content-muted">{finding.explanation}</p>
        </div>
        {finding.freshness === "stale" ? (
          <Alert variant="warning" title="Evidence needs refresh">
            This explanation is based on older source records. Refresh the
            source evidence before relying on it for a current decision.
          </Alert>
        ) : null}
        {finding.limitations.length ? (
          <div>
            <h3 className="text-sm font-semibold">What remains uncertain</h3>
            <ul className="list-disc space-y-1 pl-5 text-sm text-content-muted">
              {finding.limitations.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}
        <div>
          <h3 className="text-sm font-semibold">What to inspect next</h3>
          <ul className="list-disc space-y-1 pl-5 text-sm text-content-muted">
            {finding.investigate_next.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
        <details className="text-xs text-content-muted">
          <summary className="cursor-pointer font-medium">
            Evidence provenance
          </summary>
          <ul className="mt-2 space-y-1">
            {finding.evidence.map((item) => (
              <li
                className="break-all"
                key={`${item.source_domain}:${item.record_id}`}
              >
                {item.source_domain} · {item.record_type} · {item.record_id} ·{" "}
                {item.digest}
              </li>
            ))}
          </ul>
        </details>
      </CardContent>
    </Card>
  );
}

function SourceMatrix({ sources }: { sources: SourceCompletenessEntry[] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Can I trust the profitability answer?</CardTitle>
        <CardDescription>
          Each source is classified from admitted evidence. Missing evidence is
          never zero.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {sources.map((item) => (
            <div
              className="rounded-lg border border-stroke p-3"
              key={item.source}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-semibold capitalize">{words(item.source)}</p>
                <span className="rounded-full bg-surface-muted px-2 py-1 text-xs font-semibold">
                  {ownerStatus(item.state)}
                </span>
              </div>
              <p className="mt-2 text-sm text-content-muted">
                {item.explanation}
              </p>
              <p className="mt-2 text-xs text-content-muted">
                {item.evidence_count} admitted reference(s)
              </p>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

const planningMoney = (value: string | null | undefined) =>
  value == null
    ? "Not available"
    : new Intl.NumberFormat(undefined, { style: "currency", currency: "USD" }).format(Number(value));

const optionalLuminaryHook = (name: string): unknown => {
  try {
    return (luminaryHooks as unknown as Record<string, unknown>)[name];
  } catch {
    return undefined;
  }
};

function PlanningDashboard({ canRead, canAnalyze }: { canRead: boolean; canAnalyze: boolean }) {
  // Older isolated route tests and embedded shells may intentionally mock only
  // the read-only Luminary contract. Keep the advisory dashboard additive in
  // those contexts rather than making the whole route fail to render.
  const planningHook = optionalLuminaryHook("useLuminaryPlanning") as ((enabled: boolean) => { data?: LuminaryPlanningAssessment; isPending: boolean }) | undefined;
  const saveHook = optionalLuminaryHook("useSaveLuminaryPlanning") as (() => { isPending: boolean; mutateAsync: (request: LuminaryPlanningRequest) => Promise<LuminaryPlanningAssessment> }) | undefined;
  const approveHook = optionalLuminaryHook("useApproveLuminaryPlanning") as (() => { isPending: boolean; mutateAsync: (assessmentId: string) => Promise<LuminaryPlanningAssessment> }) | undefined;
  const planning = planningHook
    ? planningHook(canRead)
    : { data: undefined, isPending: false };
  const save = saveHook
    ? saveHook()
    : { isPending: false, mutateAsync: async () => { throw new Error("Planning save is unavailable"); } };
  const approve = approveHook
    ? approveHook()
    : { isPending: false, mutateAsync: async (): Promise<LuminaryPlanningAssessment> => { throw new Error("Planning approval is unavailable"); } };
  const [form, setForm] = useState<LuminaryPlanningRequest>({
    desired_annual_owner_compensation: "0",
    desired_annual_net_profit: "0",
    desired_annual_cash_surplus: "0",
    planning_revenue_annual: "1100000",
    technician_count: "3",
    paid_hours_per_technician: "2080",
    efficiency_percent: "70",
    current_billing_rate: "225",
    credit_card_payment_share_percent: "50",
    credit_card_repayment_percent: "18.5",
    labor_recovery_rate: "",
    material_markup_percent: "",
    material_markup_method: "fixed_percentage",
    material_markup_tiers: [],
    material_specific_markup_overrides: {},
    material_category_markup_overrides: {},
    minimum_material_selling_price: "",
    standard_diagnostic_fee: "",
    minimum_service_charge: "",
    rounding_method: "nearest_cent",
    debt_obligations: [],
  });
  const [assessment, setAssessment] = useState<LuminaryPlanningAssessment | null>(null);
  const [markupTiersText, setMarkupTiersText] = useState("");
  const [materialOverridesText, setMaterialOverridesText] = useState("");
  const [categoryOverridesText, setCategoryOverridesText] = useState("");
  const navigate = useNavigate();
  useEffect(() => {
    if (!planning.data || assessment) return;
    // The query is external state; initialize the editable form once it arrives.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setAssessment(planning.data);
    const inputs = planning.data.inputs;
    setForm((current) => ({
      ...current,
      desired_annual_owner_compensation: inputs.desired_annual_owner_compensation ?? current.desired_annual_owner_compensation,
      desired_annual_net_profit: inputs.desired_annual_net_profit ?? current.desired_annual_net_profit,
      desired_annual_cash_surplus: inputs.desired_annual_cash_surplus ?? current.desired_annual_cash_surplus,
      planning_revenue_annual: inputs.planning_revenue_annual ?? current.planning_revenue_annual,
      technician_count: inputs.technician_count ?? current.technician_count,
      paid_hours_per_technician: inputs.paid_hours_per_technician ?? current.paid_hours_per_technician,
      efficiency_percent: inputs.efficiency_percent ?? current.efficiency_percent,
      current_billing_rate: inputs.current_billing_rate ?? current.current_billing_rate,
      credit_card_payment_share_percent: inputs.credit_card_payment_share_percent ?? current.credit_card_payment_share_percent,
      credit_card_repayment_percent: inputs.credit_card_repayment_percent ?? current.credit_card_repayment_percent,
      labor_recovery_rate: inputs.labor_recovery_rate ?? "",
      material_markup_percent: inputs.material_markup_percent ?? "",
      material_markup_method: inputs.material_markup_method ?? "fixed_percentage",
      material_markup_tiers: Array.isArray(inputs.material_markup_tiers) ? inputs.material_markup_tiers as LuminaryPlanningRequest["material_markup_tiers"] : [],
      material_specific_markup_overrides: inputs.material_specific_markup_overrides ?? {},
      material_category_markup_overrides: inputs.material_category_markup_overrides ?? {},
      minimum_material_selling_price: inputs.minimum_material_selling_price ?? "",
      standard_diagnostic_fee: inputs.standard_diagnostic_fee ?? "",
      minimum_service_charge: inputs.minimum_service_charge ?? "",
      rounding_method: inputs.rounding_method ?? "nearest_cent",
      debt_obligations: Array.isArray(inputs.debt_obligations)
        ? inputs.debt_obligations.map((item) => ({
          lender: String(item.lender ?? ""),
          loan_type: String(item.loan_type ?? "other"),
          outstanding_balance: String(item.outstanding_balance ?? ""),
          fixed_monthly_payment: String(item.fixed_monthly_payment ?? ""),
          revenue_based_repayment_percent: String(item.revenue_based_repayment_percent ?? ""),
          payment_source: String(item.payment_source ?? "general revenue"),
          payment_source_share_percent: String(item.payment_source_share_percent ?? "100"),
          interest_and_financing_cost_annual: String(item.interest_and_financing_cost_annual ?? ""),
          expected_payoff_date: String(item.expected_payoff_date ?? ""),
        }))
        : current.debt_obligations,
    }));
    setMarkupTiersText(Array.isArray(inputs.material_markup_tiers)
      ? inputs.material_markup_tiers.map((tier) => `${tier.cost_from ?? "0"},${tier.cost_to ?? ""},${tier.multiplier ?? ""}`).join("\n")
      : "");
    setMaterialOverridesText(Object.entries(inputs.material_specific_markup_overrides ?? {}).map(([key, value]) => `${key},${value ?? ""}`).join("\n"));
    setCategoryOverridesText(Object.entries(inputs.material_category_markup_overrides ?? {}).map(([key, value]) => `${key},${value ?? ""}`).join("\n"));
  }, [planning.data, assessment]);
  const update = (key: keyof LuminaryPlanningRequest, value: string) =>
    setForm((current) => ({ ...current, [key]: value }));
  const updateDebt = (index: number, key: keyof LuminaryPlanningRequest["debt_obligations"][number], value: string) =>
    setForm((current) => ({
      ...current,
      debt_obligations: current.debt_obligations.map((item, itemIndex) => itemIndex === index ? { ...item, [key]: value } : item),
    }));
  const addDebt = () => setForm((current) => ({
    ...current,
    debt_obligations: [...current.debt_obligations, {
      lender: "",
      loan_type: "other",
      outstanding_balance: "",
      fixed_monthly_payment: "",
      revenue_based_repayment_percent: "",
      payment_source: "general revenue",
      payment_source_share_percent: "100",
      interest_and_financing_cost_annual: "",
      expected_payoff_date: "",
    }],
  }));
  const removeDebt = (index: number) => setForm((current) => ({
    ...current,
    debt_obligations: current.debt_obligations.filter((_, itemIndex) => itemIndex !== index),
  }));
  const runAssessment = async (event: FormEvent) => {
    event.preventDefault();
    if (!canAnalyze) return;
    const value = await save.mutateAsync({
      ...form,
      labor_recovery_rate: form.labor_recovery_rate || null,
      material_markup_percent: form.material_markup_method === "tiered_cost" ? null : form.material_markup_percent || null,
      material_markup_tiers: form.material_markup_method === "tiered_cost" ? parseMarkupTiers(markupTiersText) : [],
      material_specific_markup_overrides: parseMarkupOverrides(materialOverridesText),
      material_category_markup_overrides: parseMarkupOverrides(categoryOverridesText),
      minimum_material_selling_price: form.minimum_material_selling_price || null,
    });
    setAssessment(value);
  };
  const current = assessment ?? planning.data;
  if (planning.isPending && !current) return <Spinner label="Preparing the financial assessment" />;
  if (!current) return <Alert variant="warning">The financial assessment could not be prepared.</Alert>;
  const results = current.results;
  const pricingPolicy = (results.pricing_policy ?? {}) as Record<string, string | boolean | null>;
  const explanationFor = (key: string) => current.calculation_explanations?.[key] ?? [];
  const askAboutAssessment = () => {
    const params = new URLSearchParams({ contextDomain: "luminary" });
    if (results.revenue_annualized) params.append("contextMetric", `source_annualized_revenue:${results.revenue_annualized}:USD`);
    if (results.planning_revenue_annual) params.append("contextMetric", `planning_revenue:${results.planning_revenue_annual}:USD`);
    if (results.source_revenue_period_total) params.append("contextMetric", `source_period_revenue:${results.source_revenue_period_total}:USD`);
    navigate(`/lia?${params.toString()}`);
  };
  return (
    <Card className="primary-work-panel">
      <CardHeader>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <CardTitle>Financial assessment</CardTitle>
            <CardDescription>
              Best available planning view first. QuickBooks evidence is annualized for planning; owner decisions remain separate from accounting records.
            </CardDescription>
          </div>
          <Button type="button" variant="secondary" onClick={askAboutAssessment}>Ask LIA about this assessment</Button>
          <BadgeLike value={current.status === "approved" ? "Approved planning inputs" : "Preliminary planning view"} />
        </div>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {[
            ["revenue_annualized", "Annualized source revenue", results.revenue_annualized],
            ["planning_revenue_annual", "Planning revenue", results.planning_revenue_annual],
            ["operating_cost_annualized", "Annual operating cost", results.operating_cost_annualized],
            ["break_even_revenue_annual", "Operating break-even", results.break_even_revenue_annual],
            ["economic_break_even_revenue_annual", "Economic break-even", results.economic_break_even_revenue_annual],
            ["cash_flow_break_even_revenue_annual", "Cash-flow break-even", results.cash_flow_break_even_revenue_annual],
            ["required_recovery_per_productive_hour", "Recovery per productive hour", results.required_recovery_per_productive_hour],
            ["material_cogs_annualized", "Material cost", results.material_cogs_annualized],
            ["direct_labor_annualized", "Labor cost", results.direct_labor_annualized],
            ["employer_burden_annualized", "Employer burden", results.employer_burden_annualized],
            ["projected_cash_surplus_annual", "Projected cash surplus", results.projected_cash_surplus_annual],
          ].map(([key, label, value]) => (
            <details className="rounded-lg bg-surface-muted p-3" key={key}>
              <summary className="cursor-pointer list-none">
                <p className="text-xs font-semibold uppercase tracking-wide text-content-muted">{label}</p>
                <p className="mt-1 text-xl font-semibold">{planningMoney(value)}</p>
                <p className="mt-1 text-xs text-action-primary">How was this calculated?</p>
              </summary>
              <ul className="mt-3 list-disc space-y-1 pl-5 text-xs text-content-muted">
                {explanationFor(String(key)).map((item) => <li key={item}>{item}</li>)}
              </ul>
            </details>
          ))}
        </div>
        <form className="grid gap-4 md:grid-cols-2" onSubmit={runAssessment}>
          <Field label="Planning annual revenue">
            <Input type="number" min="0" step="0.01" value={form.planning_revenue_annual} onChange={(event) => update("planning_revenue_annual", event.target.value)} />
          </Field>
          <Field label="Desired annual owner compensation">
            <Input type="number" min="0" step="0.01" value={form.desired_annual_owner_compensation} onChange={(event) => update("desired_annual_owner_compensation", event.target.value)} />
          </Field>
          <Field label="Desired annual net profit after compensation">
            <Input type="number" min="0" step="0.01" value={form.desired_annual_net_profit} onChange={(event) => update("desired_annual_net_profit", event.target.value)} />
          </Field>
          <Field label="Desired annual cash surplus after debt service">
            <Input type="number" min="0" step="0.01" value={form.desired_annual_cash_surplus} onChange={(event) => update("desired_annual_cash_surplus", event.target.value)} />
          </Field>
          <Field label="Technicians included in planning">
            <Input type="number" min="0.1" step="0.1" value={form.technician_count} onChange={(event) => update("technician_count", event.target.value)} />
          </Field>
          <Field label="Paid hours per technician per year">
            <Input type="number" min="1" step="1" value={form.paid_hours_per_technician} onChange={(event) => update("paid_hours_per_technician", event.target.value)} />
          </Field>
          <Field label="Billable efficiency planning assumption (%)">
            <Input type="number" min="30" max="90" step="1" value={form.efficiency_percent} onChange={(event) => update("efficiency_percent", event.target.value)} />
          </Field>
          <Field label="Current billing rate per productive hour">
            <Input type="number" min="0" step="0.01" value={form.current_billing_rate} onChange={(event) => update("current_billing_rate", event.target.value)} />
          </Field>
          <Field label="Customer payments received by credit card (%)">
            <Input type="number" min="0" max="100" step="0.1" value={form.credit_card_payment_share_percent} onChange={(event) => update("credit_card_payment_share_percent", event.target.value)} />
          </Field>
          <Field label="Financing deduction from credit-card receipts (%)">
            <Input type="number" min="0" max="100" step="0.1" value={form.credit_card_repayment_percent} onChange={(event) => update("credit_card_repayment_percent", event.target.value)} />
          </Field>
          <div className="flex items-end gap-3">
            <Button type="submit" disabled={!canAnalyze || save.isPending} loading={save.isPending}>Save assessment</Button>
          </div>
        </form>
        {current.source_candidate.revenue_trace ? (
          <Card className="border border-stroke">
            <CardHeader>
              <CardTitle>Where the source revenue came from</CardTitle>
              <CardDescription>Historical source evidence and the annualization step are separate from your editable planning revenue.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              <p><strong>Source:</strong> {current.source_candidate.revenue_trace.source_file} · {current.source_candidate.revenue_trace.accounting_basis} basis · {current.source_candidate.revenue_trace.reporting_period.start} through {current.source_candidate.revenue_trace.reporting_period.end}</p>
              <p><strong>Reported P&amp;L revenue:</strong> {planningMoney(current.source_candidate.revenue_trace.original_recorded_revenue)}. <strong>Annualized result:</strong> {planningMoney(current.source_candidate.revenue_trace.annualization.result)} using {current.source_candidate.revenue_trace.annualization.formula}.</p>
              <p><strong>Available 2026 invoice cross-check:</strong> {planningMoney(current.source_candidate.revenue_trace.calendar_year_2026_available_records.invoice_total)} across {current.source_candidate.revenue_trace.calendar_year_2026_available_records.invoice_count.toLocaleString()} invoices through {current.source_candidate.revenue_trace.calendar_year_2026_available_records.last_invoice_date ?? "the source cutoff"}. It is not added to the P&amp;L total.</p>
              <details>
                <summary className="cursor-pointer font-semibold">Included income accounts and treatment</summary>
                <ul className="mt-2 list-disc space-y-1 pl-5 text-content-muted">
                  {current.source_candidate.revenue_trace.included_revenue_accounts.map((item) => <li key={item.account}>{item.account}: {planningMoney(item.amount)}</li>)}
                  <li>{current.source_candidate.revenue_trace.treatment.discounts_and_returns}</li>
                  <li>{current.source_candidate.revenue_trace.treatment.transfers}</li>
                  <li>{current.source_candidate.revenue_trace.treatment.loan_proceeds}</li>
                  <li>{current.source_candidate.revenue_trace.treatment.duplicate_periods}</li>
                </ul>
              </details>
              <details>
                <summary className="cursor-pointer font-semibold">Why the owner’s $1.1M differs</summary>
                <p className="mt-2 text-content-muted">The source report covers only January 1–November 19. The $1.531M figure is a forward annualization, not calendar-year actual revenue. Your $1.1M figure is retained as an owner-confirmed planning input and does not overwrite the source report.</p>
              </details>
            </CardContent>
          </Card>
        ) : null}
        <Card className="border border-stroke">
          <CardHeader>
            <CardTitle>Debt and financial obligations</CardTitle>
            <CardDescription>
              The credit-card arrangement above is owner-confirmed planning input: {form.credit_card_payment_share_percent}% of receipts × {form.credit_card_repayment_percent}% deduction = {results.credit_card_effective_deduction_percent ?? "9.25"}% of collected revenue. Add other obligations below. Principal is treated as a cash obligation, not operating expense.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {current.source_candidate.debt_evidence?.obligations.length ? <div className="rounded-lg bg-surface-muted p-3"><p className="font-semibold">QuickBooks debt accounts found</p><p className="mt-1 text-sm text-content-muted">Balances below are source-backed as of {current.source_candidate.debt_evidence.source_as_of}. Payment terms were not present, so they are not included in cash break-even until confirmed.</p><div className="mt-2 grid gap-2 sm:grid-cols-2">{current.source_candidate.debt_evidence.obligations.map((obligation) => <div className="rounded-md border border-stroke bg-surface p-2 text-sm" key={obligation.source_id}><div className="flex justify-between gap-2"><span>{obligation.lender}</span><span>{planningMoney(obligation.outstanding_balance.amount)}</span></div><span className="text-xs text-content-muted">{obligation.loan_type} · payment terms needed</span></div>)}</div></div> : null}
            {form.debt_obligations.length === 0 ? <p className="text-sm text-content-muted">No additional loan or repayment obligations have been entered.</p> : null}
            {form.debt_obligations.map((obligation, index) => (
              <div className="rounded-lg border border-stroke p-4" key={`debt-${index}`}>
                <div className="mb-3 flex items-center justify-between gap-3">
                  <p className="font-semibold">Additional obligation {index + 1}</p>
                  <Button type="button" variant="ghost" onClick={() => removeDebt(index)}>Remove</Button>
                </div>
                <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
                  <Field label="Lender"><Input value={obligation.lender} onChange={(event) => updateDebt(index, "lender", event.target.value)} /></Field>
                  <Field label="Loan type"><Input value={obligation.loan_type} onChange={(event) => updateDebt(index, "loan_type", event.target.value)} placeholder="Vehicle, equipment, loan" /></Field>
                  <Field label="Outstanding balance"><Input type="number" min="0" step="0.01" value={obligation.outstanding_balance} onChange={(event) => updateDebt(index, "outstanding_balance", event.target.value)} /></Field>
                  <Field label="Fixed monthly payment"><Input type="number" min="0" step="0.01" value={obligation.fixed_monthly_payment} onChange={(event) => updateDebt(index, "fixed_monthly_payment", event.target.value)} /></Field>
                  <Field label="Revenue-based repayment (%)"><Input type="number" min="0" max="100" step="0.01" value={obligation.revenue_based_repayment_percent} onChange={(event) => updateDebt(index, "revenue_based_repayment_percent", event.target.value)} /></Field>
                  <Field label="Payment source share (%)"><Input type="number" min="0" max="100" step="0.1" value={obligation.payment_source_share_percent} onChange={(event) => updateDebt(index, "payment_source_share_percent", event.target.value)} /></Field>
                  <Field label="Payment source"><Input value={obligation.payment_source} onChange={(event) => updateDebt(index, "payment_source", event.target.value)} placeholder="General revenue" /></Field>
                  <Field label="Annual interest and financing cost"><Input type="number" min="0" step="0.01" value={obligation.interest_and_financing_cost_annual} onChange={(event) => updateDebt(index, "interest_and_financing_cost_annual", event.target.value)} /></Field>
                  <Field label="Expected payoff date"><Input type="date" value={obligation.expected_payoff_date} onChange={(event) => updateDebt(index, "expected_payoff_date", event.target.value)} /></Field>
                </div>
              </div>
            ))}
            <Button type="button" variant="outline" onClick={addDebt}>Add financial obligation</Button>
          </CardContent>
        </Card>
        <Card className="border-2 border-[#D62828]">
          <CardHeader>
            <CardTitle>Company pricing policy</CardTitle>
            <CardDescription>
              Which hourly rate would you like to use as your company&apos;s pricing basis? Materials are priced separately using the approved markup.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {[
                ["Current billing rate", pricingPolicy.current_billing_rate ?? form.current_billing_rate],
                ["Operating break-even", pricingPolicy.operating_break_even_rate],
                ["Economic break-even", pricingPolicy.economic_break_even_rate],
                ["Target profitability recovery", pricingPolicy.target_profitability_rate],
                ["Cash-flow break-even", pricingPolicy.cash_flow_break_even_rate],
                ["Recommended labor-only rate", pricingPolicy.recommended_labor_only_rate],
              ].map(([label, value]) => <div className="rounded-lg bg-surface-muted p-3" key={String(label)}><p className="text-xs font-semibold uppercase tracking-wide text-content-muted">{label}</p><p className="mt-1 text-lg font-semibold">{planningMoney(value as string | null)}</p></div>)}
            </div>
            <p className="mt-3 text-sm text-content-muted">The recommended labor-only rate removes material COGS from the recovery requirement. Material selling price is calculated separately as cost plus markup, so the same material cost is not counted twice.</p>
            <form className="mt-4 grid gap-3 md:grid-cols-2 lg:grid-cols-4" onSubmit={runAssessment}>
              <Field label="Custom hourly pricing basis">
                <Input aria-label="Custom hourly pricing basis" type="number" min="0" step="0.01" placeholder="Choose your rate" value={form.labor_recovery_rate ?? ""} onChange={(event) => update("labor_recovery_rate", event.target.value)} />
              </Field>
              <Field label="Material markup (%)">
                <select aria-label="Material markup method" className="w-full rounded-lg border border-stroke bg-surface p-3" value={form.material_markup_method ?? "fixed_percentage"} onChange={(event) => update("material_markup_method", event.target.value)}>
                  <option value="fixed_percentage">Fixed percentage</option>
                  <option value="tiered_cost">Recovered cost tiers</option>
                </select>
              </Field>
              {form.material_markup_method === "tiered_cost" ? <Field label="Tier rules (cost from, cost to, multiplier)">
                <textarea aria-label="Material markup tiers" className="min-h-24 w-full rounded-lg border border-stroke bg-surface p-3" placeholder="0.01,1,10\n1.01,3,8\n5000.01,,1.5" value={markupTiersText} onChange={(event) => setMarkupTiersText(event.target.value)} />
                <p className="mt-1 text-xs text-content-muted">The preserved All County candidate uses cost multipliers, not percentages. Leave the upper limit blank for the final tier.</p>
              </Field> : <Field label="Material markup (%)">
                <Input aria-label="Material markup" type="number" min="0" step="0.01" placeholder="Choose markup" value={form.material_markup_percent ?? ""} onChange={(event) => update("material_markup_percent", event.target.value)} />
              </Field>}
              <Field label="Material-specific overrides (optional)">
                <textarea aria-label="Material markup overrides" className="min-h-20 w-full rounded-lg border border-stroke bg-surface p-3" placeholder="Material code,markup %" value={materialOverridesText} onChange={(event) => setMaterialOverridesText(event.target.value)} />
              </Field>
              <Field label="Category overrides (optional)">
                <textarea aria-label="Category markup overrides" className="min-h-20 w-full rounded-lg border border-stroke bg-surface p-3" placeholder="Category,markup %" value={categoryOverridesText} onChange={(event) => setCategoryOverridesText(event.target.value)} />
              </Field>
              <Field label="Minimum material selling price">
                <Input aria-label="Minimum material selling price" type="number" min="0" step="0.01" placeholder="Optional" value={form.minimum_material_selling_price ?? ""} onChange={(event) => update("minimum_material_selling_price", event.target.value)} />
              </Field>
              <Field label="Standard diagnostic fee">
                <Input aria-label="Standard diagnostic fee" type="number" min="0" step="0.01" placeholder="Optional" value={form.standard_diagnostic_fee ?? ""} onChange={(event) => update("standard_diagnostic_fee", event.target.value)} />
              </Field>
              <Field label="Minimum service charge">
                <Input aria-label="Minimum service charge" type="number" min="0" step="0.01" placeholder="Optional" value={form.minimum_service_charge ?? ""} onChange={(event) => update("minimum_service_charge", event.target.value)} />
              </Field>
              <Field label="Price rounding">
                <select aria-label="Price rounding" className="w-full rounded-lg border border-stroke bg-surface p-3" value={form.rounding_method} onChange={(event) => update("rounding_method", event.target.value)}>
                  <option value="nearest_cent">Nearest cent</option>
                  <option value="nearest_dollar">Nearest dollar</option>
                  <option value="nearest_five_dollars">Nearest $5</option>
                </select>
              </Field>
              <div className="flex items-end gap-3 lg:col-span-3">
                <Button type="submit" disabled={!canAnalyze || save.isPending} loading={save.isPending}>Save pricing policy draft</Button>
                {current.assessment_id && current.status === "draft" ? <Button type="button" variant="secondary" disabled={!canAnalyze || approve.isPending} loading={approve.isPending} onClick={async () => setAssessment(await approve.mutateAsync(current.assessment_id!))}>Approve pricing policy</Button> : null}
              </div>
            </form>
            <p className="mt-3 text-xs text-content-muted">The recovered tiered methodology is an owner-review candidate from the preserved Price Book configuration. It is not active until this policy is saved and approved.</p>
            <p className="mt-3 text-sm text-content-muted">
              {form.labor_recovery_rate
                ? `At ${planningMoney(form.labor_recovery_rate)}, annual labor-only recovery is ${planningMoney(results.selected_labor_recovery_annual)}; the projected difference from the recommended labor-only target is ${planningMoney(results.selected_labor_recovery_surplus_or_shortfall)} before separately recovered material revenue.`
                : "Choose a custom rate to see its projected annual labor-recovery consequence before approval."}
            </p>
            <p className="mt-3 text-xs text-content-muted">Approval creates a company-scoped, effective-dated policy version and makes it available to LIA, Estimates, and Price Book calculations. Existing estimates are not repriced.</p>
          </CardContent>
        </Card>
        <div className="grid gap-3 md:grid-cols-3">
          {[
            ["Accounting profitability", results.current_net_income_annualized],
            ["Cash-flow surplus after debt", results.projected_cash_surplus_annual],
            ["Cash-flow break-even monthly", results.cash_flow_break_even_revenue_monthly],
          ].map(([label, value]) => <div className="rounded-lg bg-surface-muted p-3" key={label}><p className="text-xs font-semibold uppercase tracking-wide text-content-muted">{label}</p><p className="mt-1 text-xl font-semibold">{planningMoney(value)}</p></div>)}
        </div>
        <div>
          <h3 className="font-semibold">Efficiency sensitivity</h3>
          <p className="text-sm text-content-muted">Measured efficiency is not inferred here. This shows how the owner’s planning assumption changes capacity and the recovery required to cover operating, economic and cash obligations.</p>
          <div className="mt-2 overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr><th className="p-2">Efficiency</th><th className="p-2">Productive hours</th><th className="p-2">Operating BE</th><th className="p-2">Cash-flow BE</th><th className="p-2">Cash recovery/hour</th><th className="p-2">Cash at $225/hour</th></tr></thead><tbody>{current.sensitivity.map((row) => <tr className="border-t border-stroke" key={row.efficiency_percent}><td className="p-2">{row.efficiency_percent}%</td><td className="p-2">{Number(row.productive_hours).toLocaleString()}</td><td className="p-2">{planningMoney(row.operating_break_even_revenue)}</td><td className="p-2">{planningMoney(row.cash_flow_break_even_revenue)}</td><td className="p-2">{planningMoney(row.cash_flow_recovery_per_productive_hour)}</td><td className="p-2">{planningMoney(row.projected_cash_at_current_billing_rate)}</td></tr>)}</tbody></table></div>
        </div>
        <details className="text-sm text-content-muted"><summary className="cursor-pointer font-semibold">How this assessment can improve</summary><p className="mt-2">{current.source_basis.explanation}</p><ul className="mt-2 list-disc space-y-1 pl-5">{current.limitations.map((item) => <li key={item}>{item}</li>)}</ul><h4 className="mt-3 font-semibold text-content">Recommended next steps</h4><ul className="mt-2 list-disc space-y-1 pl-5">{current.recommendations.map((item) => <li key={item}>{item}</li>)}</ul></details>
      </CardContent>
    </Card>
  );
}

function BadgeLike({ value }: { value: string }) {
  return <span className="rounded-full bg-surface-muted px-2 py-1 text-xs font-semibold">{value}</span>;
}

export function LuminaryRoute() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const selectedFindingId = searchParams.get("finding");
  const canRead = useHasPermission("COMPANY_LUMINARY_READ");
  const canAnalyze = useHasPermission("COMPANY_LUMINARY_ANALYZE");
  const [start, setStart] = useState(monthStart);
  const [end, setEnd] = useState(today);
  const [scope, setScope] = useState({ start: monthStart, end: today });
  const [scenarioKind, setScenarioKind] = useState("PRICE_PERCENT");
  const [scenarioChange, setScenarioChange] = useState("0");
  const [scenario, setScenario] = useState<{ kind: string; change?: number }>();
  const scenarioAcceptsChange = !["CLOSE_RATE_PERCENT", "ADD_TRUCK"].includes(
    scenarioKind,
  );
  const parsedScenarioChange = Number(scenarioChange);
  const invalidScenarioChange =
    scenarioAcceptsChange &&
    (scenarioChange.trim() === "" ||
      !Number.isFinite(parsedScenarioChange) ||
      parsedScenarioChange < -10000 ||
      parsedScenarioChange > 10000);
  const invalidPeriod = !start || !end || start > end;
  const briefing = useLuminaryBriefing(scope.start, scope.end, canRead);
  const readiness = useLuminarySourceReadiness(scope.start, scope.end, canRead);
  const ownerEconomics = useLuminaryOwnerEconomics(
    scope.start,
    scope.end,
    scenario?.kind,
    scenario?.change,
    canRead,
  );
  const analyze = useAnalyzeLuminary(scope.start, scope.end);
  const briefingMissing =
    isAxiosError(briefing.error) && briefing.error.response?.status === 404;
  if (!canRead)
    return (
      <Alert variant="danger">
        You are not authorized to view Luminary intelligence.
      </Alert>
    );
  return (
    <div className="mx-auto max-w-6xl space-y-6 overflow-x-hidden pb-12">
      <header className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <p className="text-sm font-semibold text-action-primary">
            Owner advisory intelligence
          </p>
          <h1 className="mt-1 text-2xl font-bold sm:text-3xl">Luminary</h1>
          <p className="mt-2 max-w-3xl text-content-muted">
            What accepted business evidence means—facts, comparisons,
            associations, limitations, and the next evidence worth inspecting.
          </p>
        </div>
        <Button
          variant="secondary"
          onClick={() => navigate("/lia?contextDomain=luminary")}
        >
          Ask LIA about this evidence
        </Button>
      </header>
      <PlanningDashboard canRead={canRead} canAnalyze={canAnalyze} />
      <Card>
        <CardContent className="pt-6">
          <div
            className="mb-3 flex flex-wrap gap-2"
            aria-label="Common business periods"
          >
            {(["DAY", "WEEK", "MONTH", "YEAR"] as const).map((kind) => (
              <Button
                key={kind}
                type="button"
                variant="secondary"
                onClick={() => {
                  const period = rangeFor(kind);
                  setStart(period.start);
                  setEnd(period.end);
                  setScope(period);
                }}
              >
                {kind === "DAY" ? "Today" : `This ${kind.toLowerCase()}`}
              </Button>
            ))}
          </div>
          <form
            className="grid gap-3 sm:grid-cols-[1fr_1fr_auto]"
            onSubmit={(event) => {
              event.preventDefault();
              if (invalidPeriod) return;
              setScope({ start, end });
            }}
          >
            <Input
              aria-label="Start date"
              type="date"
              value={start}
              onChange={(event) => setStart(event.target.value)}
            />
            <Input
              aria-label="End date"
              type="date"
              value={end}
              onChange={(event) => setEnd(event.target.value)}
            />
            <Button type="submit">View briefing</Button>
          </form>
          {invalidPeriod ? (
            <p className="mt-3 text-sm text-status-danger" role="alert">
              Choose a start date on or before the end date. No comparison was
              requested.
            </p>
          ) : null}
        </CardContent>
      </Card>
      {readiness.isPending ? (
        <Spinner label="Checking source completeness" />
      ) : readiness.data ? (
        <SourceMatrix sources={readiness.data.profitability.sources} />
      ) : (
        <Alert variant="warning">
          Source completeness could not be verified. No readiness was inferred.
        </Alert>
      )}
      {ownerEconomics.isPending ? (
        <Spinner label="Preparing read-only owner economics" />
      ) : ownerEconomics.data ? (
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle>Owner economics decision support</CardTitle>
              <span className="rounded-full bg-surface-muted px-2 py-1 text-xs font-semibold">
                {ownerStatus(ownerEconomics.data.readiness)} ·{" "}
                {ownerEconomics.data.confidence.score_percent}% confidence
              </span>
            </div>
            <CardDescription>
              Read-only candidates from admitted evidence. No price, Employee,
              Payroll, payment, or Accounting state can be changed here.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <section
              aria-labelledby="owner-health-title"
              className="rounded-lg border border-stroke p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="font-semibold" id="owner-health-title">
                    Where the business stands
                  </h3>
                  <p className="text-sm text-content-muted">
                    Revenue, contribution, required burden, and break-even stay
                    separate. Cash is not inferred.
                  </p>
                </div>
                <span className="rounded-full bg-surface-muted px-2 py-1 text-xs font-semibold">
                  {words(
                    ownerEconomics.data.owner_health.economic_health.status,
                  )}
                </span>
              </div>
              <dl className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {[
                  [
                    "Revenue production",
                    ownerEconomics.data.owner_health.revenue_production
                      .value_minor,
                    ownerEconomics.data.owner_health.revenue_production
                      .classification,
                  ],
                  [
                    "Economic contribution",
                    ownerEconomics.data.owner_health.economic_contribution
                      .value_minor,
                    ownerEconomics.data.owner_health.economic_contribution
                      .classification,
                  ],
                  [
                    "Required economic burden",
                    ownerEconomics.data.owner_health.required_economic_burden
                      .value_minor,
                    ownerEconomics.data.owner_health.required_economic_burden
                      .classification,
                  ],
                ].map(([label, value, classification]) => (
                  <div
                    className="rounded-md bg-surface-muted p-3"
                    key={String(label)}
                  >
                    <dt className="text-xs font-semibold uppercase tracking-wide">
                      {label}
                    </dt>
                    <dd className="text-lg font-semibold">
                      {minorMoney(
                        value as number | null,
                        ownerEconomics.data.currency,
                      )}
                    </dd>
                    <dd className="text-xs text-content-muted">
                      {ownerStatus(String(classification))}
                    </dd>
                  </div>
                ))}
                <div className="rounded-md bg-surface-muted p-3">
                  <dt className="text-xs font-semibold uppercase tracking-wide">
                    Economic health
                  </dt>
                  <dd className="text-lg font-semibold">
                    {ownerEconomics.data.owner_health.economic_health
                      .value_basis_points == null
                      ? "Not yet available"
                      : `${(ownerEconomics.data.owner_health.economic_health.value_basis_points / 100).toFixed(1)}%`}
                  </dd>
                  <dd className="text-xs text-content-muted">
                    {ownerStatus(
                      ownerEconomics.data.owner_health.economic_health
                        .classification,
                    )}{" "}
                    · 100% is break-even
                  </dd>
                </div>
              </dl>
              {ownerEconomics.data.owner_health.economic_health.limitation ? (
                <Alert variant="warning">
                  {ownerEconomics.data.owner_health.economic_health.limitation}
                </Alert>
              ) : null}
              <details className="mt-3 text-sm text-content-muted">
                <summary className="cursor-pointer font-medium">
                  Evidence and missing burden inputs
                </summary>
                <p className="mt-2">
                  Revenue basis:{" "}
                  {words(
                    ownerEconomics.data.owner_health.revenue_production.basis,
                  )}
                  .
                </p>
                <p>
                  {ownerEconomics.data.owner_health.required_economic_burden
                    .missing_components.length
                    ? `Still needed: ${ownerEconomics.data.owner_health.required_economic_burden.missing_components.map(words).join(" · ")}.`
                    : "The approved burden pool is available for this period."}
                </p>
                <p>{ownerEconomics.data.owner_health.cash_health.limitation}</p>
              </details>
            </section>
            <section
              aria-labelledby="active-reasoning-title"
              className="rounded-lg border border-stroke p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="font-semibold" id="active-reasoning-title">
                    What this evidence means
                  </h3>
                  <p className="text-sm text-content-muted">
                    Luminary evaluates the decision boundary without estimating
                    missing values.
                  </p>
                </div>
                <span className="rounded-full bg-surface-muted px-2 py-1 text-xs font-semibold">
                  {words(
                    ownerEconomics.data.active_reasoning.contribution.state,
                  )}{" "}
                  contribution
                </span>
              </div>
              <div className="mt-3 grid gap-3 lg:grid-cols-2">
                <div className="rounded-md bg-surface-muted p-3">
                  <h4 className="text-sm font-semibold">
                    What ACP can conclude
                  </h4>
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">
                    {ownerEconomics.data.active_reasoning.can_conclude.map(
                      (item) => (
                        <li key={item}>{item}</li>
                      ),
                    )}
                  </ul>
                </div>
                <div className="rounded-md bg-surface-muted p-3">
                  <h4 className="text-sm font-semibold">
                    What remains unknown
                  </h4>
                  <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">
                    {ownerEconomics.data.active_reasoning.cannot_conclude.map(
                      (item) => (
                        <li key={item}>{item}</li>
                      ),
                    )}
                  </ul>
                </div>
              </div>
              <p className="mt-3 text-sm">
                Contribution evidence covers{" "}
                {
                  ownerEconomics.data.active_reasoning.contribution
                    .ready_job_count
                }{" "}
                of {ownerEconomics.data.active_reasoning.contribution.job_count}{" "}
                admitted Jobs (
                {(
                  ownerEconomics.data.active_reasoning.contribution
                    .job_population_coverage_basis_points / 100
                ).toFixed(0)}
                % by Job population).
              </p>
              <p className="text-xs text-content-muted">
                {
                  ownerEconomics.data.active_reasoning.required_burden
                    .coverage_limitation
                }
              </p>
              {ownerEconomics.data.active_reasoning
                .highest_value_next_action ? (
                <div className="mt-4 rounded-lg border border-stroke p-3">
                  <p className="text-xs font-semibold uppercase tracking-wide text-content-muted">
                    Highest-value missing evidence
                  </p>
                  <p className="font-semibold">
                    {words(
                      ownerEconomics.data.active_reasoning
                        .highest_value_next_action.gap,
                    )}
                  </p>
                  <p className="text-sm text-content-muted">
                    {
                      ownerEconomics.data.active_reasoning
                        .highest_value_next_action.why_it_matters
                    }
                  </p>
                  {ownerEconomics.data.active_reasoning
                    .highest_value_next_action.affected_job_count != null ? (
                    <p className="mt-2 text-sm">
                      Affects{" "}
                      {
                        ownerEconomics.data.active_reasoning
                          .highest_value_next_action.affected_job_count
                      }{" "}
                      Job(s)
                      {ownerEconomics.data.active_reasoning
                        .highest_value_next_action
                        .affected_authoritative_revenue_minor != null
                        ? ` representing ${minorMoney(ownerEconomics.data.active_reasoning.highest_value_next_action.affected_authoritative_revenue_minor, ownerEconomics.data.currency)} of authoritative invoiced population`
                        : ""}
                      .
                    </p>
                  ) : null}
                  <p className="mt-2 text-sm">
                    <span className="font-semibold">Who acts:</span>{" "}
                    {words(
                      ownerEconomics.data.active_reasoning
                        .highest_value_next_action.responsible_party,
                    )}
                  </p>
                  <p className="text-sm">
                    <span className="font-semibold">
                      What becomes knowable:
                    </span>{" "}
                    {
                      ownerEconomics.data.active_reasoning
                        .highest_value_next_action.unlocks
                    }
                  </p>
                  {ownerEconomics.data.active_reasoning
                    .highest_value_next_action.ui_path ? (
                    <Link
                      className="mt-2 inline-block text-sm font-semibold text-action-primary underline"
                      to={
                        ownerEconomics.data.active_reasoning
                          .highest_value_next_action.ui_path
                      }
                    >
                      {
                        ownerEconomics.data.active_reasoning
                          .highest_value_next_action.ui_path_label
                      }
                    </Link>
                  ) : (
                    <p className="mt-2 text-sm text-content-muted">
                      {
                        ownerEconomics.data.active_reasoning
                          .highest_value_next_action.ui_path_label
                      }
                    </p>
                  )}
                </div>
              ) : (
                <p className="mt-3 text-sm text-content-muted">
                  No missing evidence is currently ranked.
                </p>
              )}
              <details className="mt-4 text-sm">
                <summary className="cursor-pointer font-medium">
                  Ranked evidence gaps
                </summary>
                <ol className="mt-2 space-y-2">
                  {ownerEconomics.data.active_reasoning.ranked_evidence_gaps.map(
                    (gap) => (
                      <li
                        className="rounded-md bg-surface-muted p-3"
                        key={gap.gap}
                      >
                        <p className="font-semibold">
                          {gap.rank}. {words(gap.gap)} ·{" "}
                          {words(gap.responsible_party)}
                        </p>
                        <p className="text-content-muted">
                          {gap.why_it_matters}
                        </p>
                        <p className="text-xs text-content-muted">
                          Impact: {words(gap.decision_impact)} · Source:{" "}
                          {gap.expected_source} · Unlocks: {gap.unlocks}
                        </p>
                        {gap.affected_job_count != null ? (
                          <p className="text-xs text-content-muted">
                            Affected population: {gap.affected_job_count} Job(s)
                            {gap.affected_authoritative_revenue_minor != null
                              ? ` · ${minorMoney(gap.affected_authoritative_revenue_minor, ownerEconomics.data.currency)} authoritative invoiced revenue`
                              : ""}
                          </p>
                        ) : null}
                      </li>
                    ),
                  )}
                </ol>
                <p className="mt-2 text-xs text-content-muted">
                  {ownerEconomics.data.active_reasoning.ranking_basis}
                </p>
              </details>
            </section>
            <section
              aria-labelledby="completion-planner-title"
              className="rounded-lg border border-stroke p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="font-semibold" id="completion-planner-title">
                    Complete the economics model
                  </h3>
                  <p className="text-sm text-content-muted">
                    Luminary shows what is missing, who owns it, where it
                    belongs, and what it unlocks. It cannot enter or estimate a
                    value.
                  </p>
                </div>
                <span className="rounded-full bg-surface-muted px-2 py-1 text-xs font-semibold">
                  {
                    ownerEconomics.data.economic_completion_planner.summary
                      .complete_category_count
                  }{" "}
                  of{" "}
                  {
                    ownerEconomics.data.economic_completion_planner.summary
                      .total_category_count
                  }{" "}
                  complete
                </span>
              </div>
              {(ownerEconomics.data.economic_completion_planner
                .highest_value_next_completion ??
              ownerEconomics.data.economic_completion_planner
                .ranked_completion_plan[0]) ? (
                (() => {
                  const next = (ownerEconomics.data.economic_completion_planner
                    .highest_value_next_completion ??
                    ownerEconomics.data.economic_completion_planner
                      .ranked_completion_plan[0])!;
                  return (
                    <div className="mt-4 rounded-lg border border-stroke bg-surface-muted p-3">
                      <p className="text-xs font-semibold uppercase tracking-wide text-content-muted">
                        Complete next
                      </p>
                      <p className="font-semibold">{next.label}</p>
                      <p className="mt-1 text-sm">
                        <span className="font-semibold">Who:</span>{" "}
                        {next.responsible_parties.map(words).join(" / ")}
                      </p>
                      <p className="text-sm">
                        <span className="font-semibold">Source:</span>{" "}
                        {next.sources.join(" / ")}
                      </p>
                      <p className="text-sm">
                        <span className="font-semibold">What it unlocks:</span>{" "}
                        {next.unlocks.join("; ")}
                      </p>
                      {next.affected_job_count != null ? (
                        <p className="text-sm">
                          Affected population: {next.affected_job_count} Job(s)
                          {next.affected_authoritative_revenue_minor != null
                            ? ` · ${minorMoney(next.affected_authoritative_revenue_minor, ownerEconomics.data.currency)} authoritative invoiced revenue`
                            : ""}
                        </p>
                      ) : null}
                      {next.ui_path ? (
                        <Link
                          className="mt-2 inline-block text-sm font-semibold text-action-primary underline"
                          to={next.ui_path}
                        >
                          {next.ui_path_label}
                        </Link>
                      ) : (
                        <p className="mt-2 text-sm text-content-muted">
                          {next.ui_path_label}
                        </p>
                      )}
                    </div>
                  );
                })()
              ) : ownerEconomics.data.economic_completion_planner.summary
                  .complete_category_count ===
                ownerEconomics.data.economic_completion_planner.summary
                  .total_category_count ? (
                <p className="mt-3 text-sm">
                  All evaluated Economics categories are complete for this
                  period.
                </p>
              ) : (
                <p className="mt-3 text-sm text-content-muted">
                  No completion action can be ranked until an authoritative
                  source population is available for this period.
                </p>
              )}
              <Alert variant="warning" className="mt-3">
                Temporary owner-confirmed amounts are not supported by the
                current canonical Economics authority. Luminary will not create
                one or treat a note as economic evidence.
              </Alert>
              {ownerEconomics.data.economic_completion_planner.owner_action_map
                .top_action ? (
                <section
                  aria-labelledby="owner-action-map-title"
                  className="mt-4 rounded-lg border border-stroke p-3"
                >
                  <h4 className="font-semibold" id="owner-action-map-title">
                    What Michael should complete next
                  </h4>
                  <p className="mt-1 text-xs text-content-muted">
                    The sequence follows explicit calculation dependencies.
                    “Now” means the authorized workflow can be opened now—not
                    that Luminary invented a deadline.
                  </p>
                  <ol className="mt-3 space-y-3">
                    {ownerEconomics.data.economic_completion_planner.owner_action_map.actions.map(
                      (action, index) => (
                        <li
                          className="rounded-md bg-surface-muted p-3"
                          key={action.action}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <p className="font-semibold">
                              {index + 1}. {action.label}
                            </p>
                            <span className="rounded-full bg-surface px-2 py-1 text-xs font-semibold">
                              {words(action.sequence_bucket ?? action.state)}
                            </span>
                          </div>
                          <p className="mt-1 text-sm">
                            {action.why_it_matters}
                          </p>
                          <p className="mt-2 text-xs text-content-muted">
                            <span className="font-semibold">Who:</span>{" "}
                            {action.responsible_parties.map(words).join(" / ")}{" "}
                            ·{" "}
                            <span className="font-semibold">
                              Current evidence:
                            </span>{" "}
                            {words(action.source_state)}
                          </p>
                          <p className="text-xs text-content-muted">
                            <span className="font-semibold">
                              What becomes knowable:
                            </span>{" "}
                            {action.unlocks.join("; ")}
                          </p>
                          <Link
                            className="mt-2 inline-block text-sm font-semibold text-action-primary underline"
                            to={action.ui_path}
                          >
                            {action.ui_path_label}
                          </Link>
                          {action.evidence_chain ? (
                            <details className="mt-2 text-xs text-content-muted">
                              <summary className="cursor-pointer font-medium">
                                Authority boundary
                              </summary>
                              {Object.entries(action.evidence_chain).map(
                                ([key, value]) => (
                                  <p key={key}>
                                    {words(key)}: {words(value)}
                                  </p>
                                ),
                              )}
                            </details>
                          ) : null}
                        </li>
                      ),
                    )}
                  </ol>
                  <p className="mt-3 text-xs text-content-muted">
                    {ownerEconomics.data.economic_completion_planner.owner_action_map.limitations.join(
                      " ",
                    )}
                  </p>
                </section>
              ) : null}
              <details className="mt-4 text-sm">
                <summary className="cursor-pointer font-medium">
                  Completion matrix
                </summary>
                <ol className="mt-2 space-y-2">
                  {ownerEconomics.data.economic_completion_planner.ranked_completion_plan.map(
                    (item) => (
                      <li
                        className="rounded-md bg-surface-muted p-3"
                        key={item.category}
                      >
                        <p className="font-semibold">
                          {item.rank}. {item.label} · {words(item.state)}
                        </p>
                        <p className="text-content-muted">
                          Missing:{" "}
                          {item.missing_dependencies.map(words).join(" · ")}
                        </p>
                        <p className="text-xs text-content-muted">
                          Who: {item.responsible_parties.map(words).join(" / ")}{" "}
                          · Source: {item.sources.join(" / ")}
                        </p>
                        <p className="text-xs text-content-muted">
                          Unlocks: {item.unlocks.join("; ")}
                        </p>
                      </li>
                    ),
                  )}
                </ol>
                <p className="mt-2 text-xs text-content-muted">
                  {
                    ownerEconomics.data.economic_completion_planner
                      .ranking_limit
                  }
                </p>
              </details>
            </section>
            <section
              aria-labelledby="driver-analysis-title"
              className="rounded-lg border border-stroke p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="font-semibold" id="driver-analysis-title">
                    What happened and what drove it
                  </h3>
                  <p className="text-sm text-content-muted">
                    Materiality uses measured amounts and prior-period
                    percentages—not an invented severity score.
                  </p>
                </div>
                <span className="rounded-full bg-surface-muted px-2 py-1 text-xs font-semibold">
                  {words(ownerEconomics.data.driver_analysis.state)}
                </span>
              </div>
              {ownerEconomics.data.driver_analysis.state === "AVAILABLE" ? (
                <>
                  <dl className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                    {ownerEconomics.data.driver_analysis.observed_changes.map(
                      (item) => (
                        <div
                          className="rounded-md bg-surface-muted p-3"
                          key={item.metric}
                        >
                          <dt className="text-xs font-semibold uppercase tracking-wide">
                            {words(item.metric)}
                          </dt>
                          <dd className="text-sm font-semibold">
                            {item.unit === "minor_currency"
                              ? signedMinorMoney(
                                  item.change,
                                  item.currency ?? "USD",
                                )
                              : `${item.change > 0 ? "+" : ""}${item.change}`}
                          </dd>
                          <dd className="text-xs text-content-muted">
                            {item.change_basis_points_of_prior == null
                              ? "Prior-period percentage unavailable"
                              : `${item.change_basis_points_of_prior > 0 ? "+" : ""}${(item.change_basis_points_of_prior / 100).toFixed(1)}% of prior period`}
                          </dd>
                        </div>
                      ),
                    )}
                  </dl>
                  <div className="mt-4 grid gap-3 lg:grid-cols-2">
                    <div>
                      <h4 className="text-sm font-semibold">
                        Measured contribution drivers
                      </h4>
                      <ol className="mt-2 space-y-2">
                        {ownerEconomics.data.driver_analysis.measured_drivers.map(
                          (driver) => (
                            <li
                              className="rounded-md bg-surface-muted p-3"
                              key={driver.component}
                            >
                              <p className="font-semibold">
                                {words(driver.component)}
                              </p>
                              <p className="text-sm">
                                Contribution effect{" "}
                                {signedMinorMoney(
                                  driver.contribution_effect_minor,
                                  ownerEconomics.data.currency ?? "USD",
                                )}
                              </p>
                              <p className="text-xs text-content-muted">
                                Measured arithmetic effect · cause unproven
                              </p>
                            </li>
                          ),
                        )}
                      </ol>
                    </div>
                    <div>
                      <h4 className="text-sm font-semibold">
                        Interpretation boundary
                      </h4>
                      {ownerEconomics.data.driver_analysis.possible_drivers.map(
                        (driver) => (
                          <p className="mt-2 text-sm" key={driver.driver}>
                            <span className="font-semibold">Possible:</span>{" "}
                            {driver.reason}
                          </p>
                        ),
                      )}
                      {ownerEconomics.data.driver_analysis.unproven_causes.map(
                        (cause) => (
                          <p
                            className="mt-2 text-sm text-content-muted"
                            key={cause.cause}
                          >
                            <span className="font-semibold">Unproven:</span>{" "}
                            {cause.reason}
                          </p>
                        ),
                      )}
                      {ownerEconomics.data.driver_analysis.economic_health
                        ?.distance_from_break_even_basis_points != null ? (
                        <p className="mt-3 text-sm font-semibold">
                          Economic Health is{" "}
                          {Math.abs(
                            ownerEconomics.data.driver_analysis.economic_health
                              .distance_from_break_even_basis_points / 100,
                          ).toFixed(1)}{" "}
                          percentage points{" "}
                          {ownerEconomics.data.driver_analysis.economic_health
                            .distance_from_break_even_basis_points >= 0
                            ? "above"
                            : "below"}{" "}
                          break-even.
                        </p>
                      ) : (
                        <p className="mt-3 text-sm text-content-muted">
                          Distance from break-even remains unavailable until the
                          same-period numerator and denominator are
                          authoritative.
                        </p>
                      )}
                    </div>
                  </div>
                  {ownerEconomics.data.driver_analysis.cash_health ? (
                    <p className="mt-3 text-xs text-content-muted">
                      {ownerEconomics.data.driver_analysis.cash_health.reason}
                    </p>
                  ) : null}
                </>
              ) : (
                <Alert variant="warning">
                  {ownerEconomics.data.driver_analysis.reason ??
                    "A comparable prior equal period is not available."}
                </Alert>
              )}
            </section>
            <section
              aria-labelledby="period-comparison-title"
              className="rounded-lg border border-stroke p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="font-semibold" id="period-comparison-title">
                    What changed from the prior equal period
                  </h3>
                  <p className="text-sm text-content-muted">
                    {ownerEconomics.data.period.start}–
                    {ownerEconomics.data.period.end}
                    {ownerEconomics.data.prior_period
                      ? ` compared with ${ownerEconomics.data.prior_period.start}–${ownerEconomics.data.prior_period.end}`
                      : " · prior period unavailable"}
                  </p>
                </div>
                <span className="rounded-full bg-surface-muted px-2 py-1 text-xs font-semibold">
                  {words(ownerEconomics.data.trend_support.state)}
                </span>
              </div>
              {ownerEconomics.data.trend_support.state === "READY" &&
              ownerEconomics.data.trend_support.comparison ? (
                <dl className="mt-3 grid grid-cols-2 gap-3 text-sm lg:grid-cols-4">
                  <div>
                    <dt className="text-content-muted">Revenue change</dt>
                    <dd className="font-semibold">
                      {signedMinorMoney(
                        ownerEconomics.data.trend_support.comparison
                          .revenue_change_minor ??
                          ownerEconomics.data.trend_support.comparison
                            .invoiced_revenue_change_minor,
                        ownerEconomics.data.trend_support.comparison.currency ??
                          "USD",
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-content-muted">Contribution change</dt>
                    <dd className="font-semibold">
                      {signedMinorMoney(
                        ownerEconomics.data.trend_support.comparison
                          .contribution_change_minor,
                        ownerEconomics.data.trend_support.comparison.currency ??
                          "USD",
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-content-muted">Labor-cost change</dt>
                    <dd className="font-semibold">
                      {signedMinorMoney(
                        ownerEconomics.data.trend_support.comparison
                          .labor_change_minor,
                        ownerEconomics.data.trend_support.comparison.currency ??
                          "USD",
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-content-muted">Material-cost change</dt>
                    <dd className="font-semibold">
                      {signedMinorMoney(
                        ownerEconomics.data.trend_support.comparison
                          .materials_change_minor,
                        ownerEconomics.data.trend_support.comparison.currency ??
                          "USD",
                      )}
                    </dd>
                  </div>
                </dl>
              ) : (
                <p className="mt-3 text-sm text-content-muted">
                  {ownerEconomics.data.trend_support.comparison?.reason ??
                    "Both equal periods need comparable admitted evidence before ACP can describe a trend."}
                </p>
              )}
              <p className="mt-3 text-xs text-content-muted">
                Authority: {words(ownerEconomics.data.trend_support.authority)}.
                Mixed-authority periods are labeled and never combined.
              </p>
            </section>
            <section
              aria-labelledby="delta-explanation-title"
              className="rounded-lg border border-stroke p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="font-semibold" id="delta-explanation-title">
                    Why the measured economics changed
                  </h3>
                  <p className="mt-1 text-sm text-content-muted">
                    {ownerEconomics.data.delta_explanation.headline ??
                      ownerEconomics.data.delta_explanation.reason ??
                      "No comparable explanation is available."}
                  </p>
                </div>
                <span className="rounded-full bg-surface-muted px-2 py-1 text-xs font-semibold">
                  {words(ownerEconomics.data.delta_explanation.state)}
                </span>
              </div>
              {ownerEconomics.data.delta_explanation.components.length ? (
                <dl className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                  {ownerEconomics.data.delta_explanation.components.map(
                    (component) => (
                      <div
                        className="rounded-md bg-surface-muted p-3"
                        key={component.component}
                      >
                        <dt className="text-xs font-semibold uppercase tracking-wide">
                          {words(component.component)}
                        </dt>
                        <dd className="text-sm font-semibold">
                          Measured change{" "}
                          {signedMinorMoney(
                            component.change_minor,
                            ownerEconomics.data.delta_explanation.currency ??
                              "USD",
                          )}
                        </dd>
                        <dd className="text-xs text-content-muted">
                          Contribution effect{" "}
                          {signedMinorMoney(
                            component.contribution_effect_minor ?? undefined,
                            ownerEconomics.data.delta_explanation.currency ??
                              "USD",
                          )}
                        </dd>
                        <dd className="mt-1 text-xs text-content-muted">
                          {words(component.classification)}
                        </dd>
                      </div>
                    ),
                  )}
                </dl>
              ) : null}
              {ownerEconomics.data.delta_explanation.explanation ? (
                <p className="mt-3 text-sm">
                  {ownerEconomics.data.delta_explanation.explanation}
                </p>
              ) : null}
              {ownerEconomics.data.delta_explanation.state === "EXPLAINED" ? (
                <p className="mt-2 text-sm font-medium">
                  Explained contribution change{" "}
                  {signedMinorMoney(
                    ownerEconomics.data.delta_explanation
                      .explained_change_minor,
                    ownerEconomics.data.delta_explanation.currency ?? "USD",
                  )}
                  {ownerEconomics.data.delta_explanation
                    .contribution_margin_change_basis_points != null
                    ? ` · Contribution margin ${ownerEconomics.data.delta_explanation.contribution_margin_change_basis_points > 0 ? "+" : ""}${(ownerEconomics.data.delta_explanation.contribution_margin_change_basis_points / 100).toFixed(2)} percentage points`
                    : ""}
                </p>
              ) : null}
              {ownerEconomics.data.delta_explanation.missing_evidence
                ?.length ? (
                <p className="mt-3 text-sm text-content-muted">
                  ACP cannot yet explain:{" "}
                  {ownerEconomics.data.delta_explanation.missing_evidence
                    .map(words)
                    .join(" · ")}
                  .
                </p>
              ) : null}
              <p className="mt-3 text-xs text-content-muted">
                {ownerEconomics.data.delta_explanation.causality_boundary}
              </p>
              <details className="mt-3 text-xs text-content-muted">
                <summary className="cursor-pointer font-medium">
                  Supporting period evidence
                </summary>
                <p className="mt-2">
                  Scope: Company{" "}
                  {ownerEconomics.data.delta_explanation.scope.company_id}
                  {ownerEconomics.data.delta_explanation.scope.branch_id
                    ? ` · Branch ${ownerEconomics.data.delta_explanation.scope.branch_id}`
                    : " · Company-wide"}
                </p>
                <p>
                  As of{" "}
                  {new Date(
                    ownerEconomics.data.delta_explanation.as_of,
                  ).toLocaleString()}{" "}
                  · {words(ownerEconomics.data.delta_explanation.freshness)}
                </p>
                <p>
                  {ownerEconomics.data.delta_explanation.evidence_references
                    ?.current?.length ?? 0}{" "}
                  current and{" "}
                  {ownerEconomics.data.delta_explanation.evidence_references
                    ?.prior?.length ?? 0}{" "}
                  prior immutable result reference(s).
                </p>
              </details>
            </section>
            <section
              aria-labelledby="measurement-freshness-title"
              className="rounded-lg border border-stroke p-4"
            >
              <h3 className="font-semibold" id="measurement-freshness-title">
                Measurement freshness and authority
              </h3>
              <p className="mt-1 text-sm text-content-muted">
                Generated as of{" "}
                {new Date(ownerEconomics.data.generated_at).toLocaleString()}{" "}
                from admitted evidence for the selected period.
              </p>
              <dl className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {ownerEconomics.data.facts.map((fact) => (
                  <div
                    className="rounded-md bg-surface-muted p-3"
                    key={`${fact.family}:${fact.metric}`}
                  >
                    <dt className="text-xs font-semibold uppercase tracking-wide">
                      {words(fact.metric)}
                    </dt>
                    <dd className="text-sm font-semibold">
                      {fact.units === "minor_currency"
                        ? minorMoney(fact.value, fact.currency ?? "USD")
                        : (fact.value ?? "Unavailable")}
                    </dd>
                    <dd className="text-xs text-content-muted">
                      {words(fact.prerequisite_completeness)} ·{" "}
                      {words(fact.authority)}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
            <section
              aria-labelledby="job-economics-title"
              className="space-y-3"
            >
              <div>
                <h3 className="font-semibold" id="job-economics-title">
                  What ACP knows by Job
                </h3>
                <p className="text-sm text-content-muted">
                  Invoiced revenue, accepted work, and actual material evidence
                  stay distinct. Missing cost is not shown as zero.
                </p>
              </div>
              {ownerEconomics.data.job_economics.length ? (
                <div className="grid gap-3 lg:grid-cols-2">
                  {ownerEconomics.data.job_economics.map((job) => (
                    <article
                      className="rounded-lg border border-stroke p-4"
                      key={job.job_id}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <h4 className="font-semibold">
                            Job {job.job_number}
                          </h4>
                          <p className="text-xs text-content-muted">
                            {job.customer.name} · {job.branch.name} ·{" "}
                            {job.service_category
                              ? words(job.service_category)
                              : "Uncategorized"}
                          </p>
                        </div>
                        <span className="rounded-full bg-surface-muted px-2 py-1 text-xs font-semibold">
                          {words(job.readiness)} · {job.confidence_percent}%
                        </span>
                      </div>
                      <dl className="mt-3 grid grid-cols-2 gap-2 text-sm">
                        <div>
                          <dt className="text-content-muted">
                            Invoiced revenue
                          </dt>
                          <dd className="font-semibold">
                            {minorMoney(
                              job.invoiced_revenue_minor,
                              ownerEconomics.data.currency,
                            )}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-content-muted">Accepted work</dt>
                          <dd className="font-semibold">
                            {job.accepted_worked_seconds == null
                              ? "Not yet available"
                              : `${(job.accepted_worked_seconds / 3600).toFixed(2)} hours`}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-content-muted">
                            Direct wage cost
                          </dt>
                          <dd className="font-semibold">
                            {minorMoney(
                              job.direct_wage_cost_minor,
                              ownerEconomics.data.currency,
                            )}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-content-muted">
                            Actual material cost
                          </dt>
                          <dd className="font-semibold">
                            {minorMoney(
                              job.actual_material_cost_minor,
                              ownerEconomics.data.currency,
                            )}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-content-muted">
                            Direct contribution
                          </dt>
                          <dd className="font-semibold">
                            {minorMoney(
                              job.direct_contribution_minor,
                              ownerEconomics.data.currency,
                            )}
                          </dd>
                        </div>
                        <div>
                          <dt className="text-content-muted">
                            Fully loaded profit
                          </dt>
                          <dd className="font-semibold">
                            {minorMoney(
                              job.fully_loaded_profit_minor,
                              ownerEconomics.data.currency,
                            )}
                          </dd>
                        </div>
                      </dl>
                      <div className="mt-3">
                        <p className="text-xs font-semibold">
                          What ACP does not know
                        </p>
                        <p className="text-xs text-content-muted">
                          {job.missing_prerequisites.length
                            ? job.missing_prerequisites.map(words).join(" · ")
                            : "No required direct-contribution input is missing."}
                        </p>
                      </div>
                      <Link
                        className="mt-3 inline-block text-sm font-semibold text-action-primary underline"
                        to={`/jobs/${job.job_id}`}
                      >
                        Open supporting Job evidence
                      </Link>
                    </article>
                  ))}
                </div>
              ) : (
                <Alert variant="warning">
                  No admitted Job evidence exists for this period. ACP did not
                  convert that absence to zero.
                </Alert>
              )}
            </section>
            <section
              aria-labelledby="service-economics-title"
              className="space-y-3"
            >
              <div>
                <h3 className="font-semibold" id="service-economics-title">
                  What it means by service line
                </h3>
                <p className="text-sm text-content-muted">
                  Only canonical Job categories are grouped. Incomplete
                  contribution stays unavailable.
                </p>
              </div>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {ownerEconomics.data.service_line_economics.map((service) => (
                  <article
                    className="rounded-lg border border-stroke p-3"
                    key={service.service_category}
                  >
                    <h4 className="font-semibold capitalize">
                      {words(service.service_category)}
                    </h4>
                    <p className="text-xs text-content-muted">
                      {service.job_count} Jobs ·{" "}
                      {service.contribution_ready_job_count} contribution-ready
                    </p>
                    <p className="mt-2 text-sm">
                      Invoiced{" "}
                      {minorMoney(
                        service.invoiced_revenue_minor,
                        ownerEconomics.data.currency,
                      )}
                    </p>
                    <p className="text-sm">
                      Average ticket{" "}
                      {minorMoney(
                        service.average_invoiced_ticket_minor,
                        ownerEconomics.data.currency,
                      )}
                    </p>
                    <p className="text-sm">
                      Direct contribution{" "}
                      {minorMoney(
                        service.direct_contribution_minor,
                        ownerEconomics.data.currency,
                      )}
                    </p>
                    <p className="mt-2 text-xs text-content-muted">
                      {service.missing_prerequisites.length
                        ? `Still needed: ${service.missing_prerequisites.map(words).join(" · ")}`
                        : "Complete for direct contribution."}
                    </p>
                  </article>
                ))}
              </div>
              {ownerEconomics.data.service_line_economics.length === 0 ? (
                <Alert variant="warning">
                  No authoritative service-category evidence exists for this
                  period. ACP did not infer categories from Job descriptions.
                </Alert>
              ) : null}
            </section>
            {ownerEconomics.data.admitted_source_evidence ? (
              <section
                className="rounded-lg border border-stroke p-4"
                aria-labelledby="admitted-evidence-title"
              >
                <h3 className="font-semibold" id="admitted-evidence-title">
                  Admitted source evidence
                </h3>
                <p className="mt-1 text-sm text-content-muted">
                  {
                    ownerEconomics.data.admitted_source_evidence
                      .admitted_reference_count
                  }{" "}
                  accepted native reference(s). Source facts remain separate
                  from calculated profitability.
                </p>
                {ownerEconomics.data.admitted_source_evidence.summary ? (
                  <p className="mt-2 text-sm">
                    Jobs{" "}
                    {
                      ownerEconomics.data.admitted_source_evidence.summary
                        .job_count
                    }
                    {ownerEconomics.data.admitted_source_evidence.summary
                      .invoiced_revenue_minor !== null
                      ? ` · Invoiced revenue ${minorMoney(ownerEconomics.data.admitted_source_evidence.summary.invoiced_revenue_minor, ownerEconomics.data.admitted_source_evidence.summary.currency)}`
                      : " · Invoiced revenue unavailable"}
                    {ownerEconomics.data.admitted_source_evidence.summary
                      .accepted_worked_seconds !== null
                      ? ` · Accepted worked hours ${(ownerEconomics.data.admitted_source_evidence.summary.accepted_worked_seconds / 3600).toFixed(2)}`
                      : " · Accepted worked hours unavailable"}
                  </p>
                ) : null}
                <dl className="mt-3 grid gap-2 sm:grid-cols-2">
                  {Object.entries(
                    ownerEconomics.data.admitted_source_evidence.families,
                  ).map(([family, item]) => (
                    <div
                      className="rounded-md bg-surface-muted p-3"
                      key={family}
                    >
                      <dt className="text-xs font-semibold uppercase tracking-wide">
                        {words(family)}
                      </dt>
                      <dd className="text-sm">
                        {words(item.state)} · {item.reference_count}{" "}
                        reference(s)
                      </dd>
                      <dd className="text-xs text-content-muted">
                        {item.limitation}
                      </dd>
                    </div>
                  ))}
                </dl>
              </section>
            ) : null}
            <section
              className="rounded-lg border border-stroke p-4"
              aria-labelledby="scenario-title"
            >
              <h3 className="font-semibold" id="scenario-title">
                Read-only scenario
              </h3>
              <p className="mt-1 text-sm text-content-muted">
                Hypothetical decision support only. Evaluating a scenario cannot
                change pricing or operations.
              </p>
              <form
                className="mt-3 grid gap-3 sm:grid-cols-[1fr_1fr_auto]"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (invalidScenarioChange) return;
                  setScenario({
                    kind: scenarioKind,
                    change: scenarioAcceptsChange
                      ? parsedScenarioChange
                      : undefined,
                  });
                }}
              >
                <label>
                  Assumption
                  <select
                    className="block w-full"
                    value={scenarioKind}
                    onChange={(event) => setScenarioKind(event.target.value)}
                  >
                    <option value="PRICE_PERCENT">Price percent</option>
                    <option value="AVERAGE_TICKET_PERCENT">
                      Average ticket percent
                    </option>
                    <option value="LABOR_EFFICIENCY_PERCENT">
                      Labor efficiency percent
                    </option>
                    <option value="MATERIAL_COST_PERCENT">
                      Material cost percent
                    </option>
                    <option value="CLOSE_RATE_PERCENT">
                      Close rate percent
                    </option>
                    <option value="ADD_TRUCK">Add truck</option>
                  </select>
                </label>
                <label>
                  Change (basis points)
                  <Input
                    disabled={!scenarioAcceptsChange}
                    max={10000}
                    min={-10000}
                    type="number"
                    value={scenarioChange}
                    onChange={(event) => setScenarioChange(event.target.value)}
                  />
                </label>
                <Button type="submit">Evaluate scenario</Button>
              </form>
              {!scenarioAcceptsChange ? (
                <p className="mt-2 text-xs text-content-muted">
                  This scenario is evidence-gated. ACP will report the missing
                  prerequisite without inventing a numeric change.
                </p>
              ) : null}
              {invalidScenarioChange ? (
                <p className="mt-2 text-sm text-status-danger" role="alert">
                  Enter a basis-point change between -10,000 and 10,000.
                </p>
              ) : null}
              {ownerEconomics.data.scenario ? (
                <div className="mt-3 text-sm">
                  <p>
                    Scenario state:{" "}
                    <strong>{words(ownerEconomics.data.scenario.state)}</strong>
                  </p>
                  {ownerEconomics.data.scenario.missing_prerequisites.length ? (
                    <p className="text-content-muted">
                      Missing evidence:{" "}
                      {ownerEconomics.data.scenario.missing_prerequisites
                        .map(words)
                        .join(" · ")}
                    </p>
                  ) : (
                    <p className="text-content-muted">
                      Deterministic deltas:{" "}
                      {Object.entries(ownerEconomics.data.scenario.deltas ?? {})
                        .map(([key, value]) => `${words(key)} ${value}`)
                        .join(" · ")}
                    </p>
                  )}
                  <p className="text-content-muted">
                    No operational action occurred.
                  </p>
                </div>
              ) : (
                <p className="mt-3 text-sm text-content-muted">
                  No hypothetical scenario selected.
                </p>
              )}
            </section>
            {ownerEconomics.data.recommendation_candidates.length ? (
              ownerEconomics.data.recommendation_candidates.map((candidate) => (
                <article
                  className="rounded-lg border border-stroke p-4"
                  key={candidate.recommendation_id}
                >
                  <p className="text-xs font-semibold uppercase tracking-wide text-content-muted">
                    {words(candidate.family)} · candidate only
                  </p>
                  <h3 className="mt-1 font-semibold">
                    {candidate.owner_decision_required}
                  </h3>
                  <p className="mt-2 text-sm text-content-muted">
                    {candidate.economic_mechanism}
                  </p>
                  <p className="mt-2 text-xs text-content-muted">
                    Confidence {candidate.confidence}% · {candidate.status}
                  </p>
                </article>
              ))
            ) : (
              <Alert variant="warning">
                No recommendation is supported for this scope. Missing or
                conflicting evidence remains missing.
              </Alert>
            )}
            {ownerEconomics.data.evidence_priority_queue.length ? (
              <section
                aria-labelledby="evidence-priority-title"
                className="rounded-lg border border-stroke p-4"
              >
                <h3 className="font-semibold" id="evidence-priority-title">
                  What evidence would improve this answer?
                </h3>
                <ul className="mt-3 space-y-3">
                  {ownerEconomics.data.evidence_priority_queue.map((item) => (
                    <li
                      className="rounded-md bg-surface-muted p-3"
                      key={item.prerequisite}
                    >
                      <p className="font-medium">{words(item.prerequisite)}</p>
                      <p className="text-sm text-content-muted">
                        {item.affected_job_count} affected Job(s) · responsible
                        domain: {item.responsible_domain}
                      </p>
                      <p className="text-xs text-content-muted">
                        Next safe step: {words(item.next_safe_step)}. Unlocks{" "}
                        {words(item.economic_unlock)}.
                      </p>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
            <p className="break-all text-xs text-content-muted">
              Read-only packet {ownerEconomics.data.packet_digest}
            </p>
          </CardContent>
        </Card>
      ) : (
        <Alert variant="warning">
          Read-only owner Economics is unavailable. No recommendation was
          generated.
        </Alert>
      )}
      {briefing.isPending ? (
        <Spinner label="Loading Luminary briefing" />
      ) : briefing.isError && !briefingMissing ? (
        <Alert variant="danger" title="Luminary is temporarily unavailable">
          <div className="space-y-3">
            <p>
              No briefing state was inferred. Retry the authorized read when the
              service recovers.
            </p>
            <Button onClick={() => briefing.refetch()}>Retry briefing</Button>
          </div>
        </Alert>
      ) : briefingMissing || !briefing.data ? (
        <Alert variant="warning" title="No accepted briefing for this period">
          <div className="space-y-3">
            <p>
              Luminary will not invent an interpretation. Analyze admitted
              Economics evidence for this scope.
            </p>
            {canAnalyze ? (
              <Button
                disabled={analyze.isPending}
                onClick={() => analyze.mutate()}
              >
                {analyze.isPending ? "Analyzing…" : "Analyze accepted evidence"}
              </Button>
            ) : (
              <p>An explicitly authorized analyst must create the briefing.</p>
            )}
            {analyze.isError ? (
              <p>
                Analysis could not be completed. Source evidence may be
                unavailable or conflicting.
              </p>
            ) : null}
          </div>
        </Alert>
      ) : (
        <>
          <Alert
            variant={
              briefing.data.completeness === "complete"
                ? "success"
                : briefing.data.completeness === "conflicting"
                  ? "danger"
                  : "warning"
            }
            title={`Evidence ${words(briefing.data.completeness)}`}
          >
            {briefing.data.summary}
          </Alert>
          {selectedFindingId ? (
            <Alert variant="information" title="Selected Luminary finding">
              Showing the finding selected from Command Center.{" "}
              <Link className="font-semibold underline" to="/luminary">
                Show all findings
              </Link>
            </Alert>
          ) : null}
          <section
            aria-label="Owner briefing"
            className="grid gap-4 lg:grid-cols-2"
          >
            {briefing.data.findings
              .filter(
                (finding) =>
                  !selectedFindingId || finding.id === selectedFindingId,
              )
              .map((finding) => (
                <FindingCard finding={finding} key={finding.id} />
              ))}
          </section>
          <p className="break-all text-xs text-content-muted">
            Briefing {briefing.data.id} · digest {briefing.data.briefing_digest}
          </p>
        </>
      )}
    </div>
  );
}
