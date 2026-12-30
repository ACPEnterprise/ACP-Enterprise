import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useHasPermission } from "../auth";
import {
  getEconomicsWorkspace,
  type EconomicsWorkspace,
} from "../api/businessEconomics";
import {
  approvePricingObjective,
  createPricingObjective,
  createPricingPreview,
  getPricingBenchmarks,
  getPricingObjectives,
  getPricingRuns,
  type AdvancedAssumptions,
  type PricingBenchmark,
  type PricingObjective,
  type PricingRun,
} from "../api/pricingIntelligence";
import { getPriceBook } from "../api/priceBook";
import type { PriceBookServiceItem, PriceBookVersion } from "../types/priceBook";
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
  Select,
  Spinner,
} from "../ui";

const EMPTY = {
  salary: "",
  netMargin: "",
  overhead: "",
  salaryBurden: "",
  directCostRatio: "",
  processingRatio: "",
  productiveHours: "",
  historicalHourlyRevenue: "",
  cashRequirement: "",
  directLaborPerTech: "",
  truckCostPerTech: "",
  sharedOverhead: "",
  technicianCount: "",
  billableHours: "",
  pricingGrossMargin: "",
  minimumJob: "",
  roundingIncrement: "5",
};

const EMPTY_MARKUP_TIERS = [
  { minimum_cost: "0", multiplier: "" },
  { minimum_cost: "", multiplier: "" },
  { minimum_cost: "", multiplier: "" },
];

const numberOrUndefined = (value: string) =>
  value.trim() === "" ? undefined : value.trim();
const money = (value: unknown, currency = "USD") => {
  if (value == null) return "Unknown";
  const parsed = Number(value);
  return Number.isFinite(parsed)
    ? new Intl.NumberFormat(undefined, { style: "currency", currency }).format(parsed)
    : "Unknown";
};
const percent = (value: string) => `${(Number(value) * 100).toFixed(1)}%`;
const label = (value: string) => value.replaceAll("_", " ");
const minorMoney = (value: number | null | undefined, currency: string | null) =>
  value == null || !currency ? "Unknown" : money(value / 100, currency);

interface ManagementStrategy {
  key: string;
  name: string;
  price: string | null;
  achieved_service_margin: string | null;
  status: string;
  consequence: string;
}

export function PricingIntelligenceRoute() {
  const canRead = useHasPermission("COMPANY_ECONOMICS_POLICY_READ");
  const canReadPerformance = useHasPermission("COMPANY_ECONOMICS_MEASUREMENT_READ");
  const canDraft = useHasPermission("COMPANY_ECONOMICS_POLICY_DRAFT");
  const canApprove = useHasPermission("COMPANY_ECONOMICS_POLICY_APPROVE");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [objectives, setObjectives] = useState<PricingObjective[]>([]);
  const [runs, setRuns] = useState<PricingRun[]>([]);
  const [benchmarks, setBenchmarks] = useState<PricingBenchmark[]>([]);
  const [services, setServices] = useState<PriceBookServiceItem[]>([]);
  const [priceVersions, setPriceVersions] = useState<PriceBookVersion[]>([]);
  const [performance, setPerformance] = useState<EconomicsWorkspace | null>(null);
  const [performanceUnavailable, setPerformanceUnavailable] = useState(false);
  const [selectedObjectiveId, setSelectedObjectiveId] = useState("");
  const [selectedServiceId, setSelectedServiceId] = useState("");
  const [form, setForm] = useState(EMPTY);
  const [markupTiers, setMarkupTiers] = useState(EMPTY_MARKUP_TIERS);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [marketUpper, setMarketUpper] = useState("");
  const [marketEvidence, setMarketEvidence] = useState("");
  const [sensitivity, setSensitivity] = useState({
    baselinePrice: "",
    proposedPrice: "",
    variableCost: "",
    baselineRate: "",
    conservativeRate: "",
    expectedRate: "",
    favorableRate: "",
    volume: "",
    evidence: "",
  });
  const performancePeriod = useMemo(() => {
    const end = new Date();
    const start = new Date(end);
    start.setUTCFullYear(start.getUTCFullYear() - 1);
    return {
      start: start.toISOString().slice(0, 10),
      end: end.toISOString().slice(0, 10),
    };
  }, []);

  const refresh = async () => {
    if (!canRead) return;
    setLoading(true);
    setError(null);
    try {
      const [nextObjectives, nextRuns, nextBenchmarks, catalog] = await Promise.all([
        getPricingObjectives(),
        getPricingRuns(),
        getPricingBenchmarks(),
        getPriceBook(undefined, { itemType: "service", limit: 500 }),
      ]);
      setObjectives(nextObjectives);
      setRuns(nextRuns);
      setBenchmarks(nextBenchmarks);
      setServices(catalog.service_items);
      setPriceVersions(catalog.versions);
      setSelectedObjectiveId((current) => current || nextObjectives[0]?.id || "");
      if (canReadPerformance) {
        try {
          setPerformance(
            await getEconomicsWorkspace(performancePeriod.start, performancePeriod.end),
          );
          setPerformanceUnavailable(false);
        } catch {
          setPerformance(null);
          setPerformanceUnavailable(true);
        }
      }
    } catch {
      setError("Pricing intelligence could not be loaded. No values were inferred or changed.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    // Loading is the intentional external API synchronization for this route.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
    // Refresh is intentionally keyed to the effective read permission.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canRead, canReadPerformance]);

  const selectedObjective = objectives.find((item) => item.id === selectedObjectiveId);
  const currentRun = useMemo(
    () => runs.find((item) => item.objective_id === selectedObjectiveId),
    [runs, selectedObjectiveId],
  );
  const financial = currentRun?.result_snapshot.financial ?? {};
  const missing = Array.isArray(financial.missing_inputs)
    ? (financial.missing_inputs as string[])
    : [];
  const warnings = Array.isArray(financial.warnings)
    ? (financial.warnings as string[])
    : [];
  const alternatives = Array.isArray(financial.management_alternatives)
    ? (financial.management_alternatives as string[])
    : [];
  const strategies = Array.isArray(
    currentRun?.result_snapshot.service_price_band?.management_strategies,
  )
    ? (currentRun.result_snapshot.service_price_band.management_strategies as ManagementStrategy[])
    : [];
  const catalogReadiness = useMemo(() => services.map((service) => {
    const version = priceVersions.find((item) => item.id === service.current_version_id);
    const components = version?.components ?? [];
    const blockers: string[] = [];
    if (!version) blockers.push("current price version");
    if (version && components.length === 0) blockers.push("cost assembly");
    if (version && !components.some((item) => item.component_type === "labor")) blockers.push("labor assumption");
    if (version && !components.some((item) => item.component_type === "material")) blockers.push("material assembly review");
    if (components.some((item) => item.unit_cost == null)) blockers.push("component cost");
    return { service, blockers };
  }), [priceVersions, services]);
  const incompleteCatalog = catalogReadiness.filter((item) => item.blockers.length > 0);

  const saveObjective = async (event: FormEvent) => {
    event.preventDefault();
    if (!canDraft) return;
    setSaving(true);
    setError(null);
    setSuccess(null);
    const advanced: AdvancedAssumptions = {
      annual_operating_overhead: numberOrUndefined(form.overhead),
      owner_salary_burden_rate: numberOrUndefined(form.salaryBurden),
      direct_cost_ratio: numberOrUndefined(form.directCostRatio),
      payment_processing_ratio: numberOrUndefined(form.processingRatio),
      annual_productive_hours: numberOrUndefined(form.productiveHours),
      historical_revenue_per_productive_hour: numberOrUndefined(form.historicalHourlyRevenue),
      non_operating_cash_requirement: numberOrUndefined(form.cashRequirement),
      overhead_excludes_owner_compensation: true,
      annual_direct_labor_per_technician: numberOrUndefined(form.directLaborPerTech),
      annual_truck_cost_per_technician: numberOrUndefined(form.truckCostPerTech),
      annual_shared_overhead_excluding_owner_compensation: numberOrUndefined(form.sharedOverhead),
      technician_count: numberOrUndefined(form.technicianCount),
      annual_billable_hours_per_technician: numberOrUndefined(form.billableHours),
      historical_pricing_gross_margin: numberOrUndefined(form.pricingGrossMargin),
      minimum_job_charge: numberOrUndefined(form.minimumJob),
      rounding_increment: numberOrUndefined(form.roundingIncrement),
      material_markup_tiers: markupTiers
        .filter((tier) => tier.minimum_cost.trim() !== "" || tier.multiplier.trim() !== "")
        .map((tier) => ({ minimum_cost: tier.minimum_cost, multiplier: tier.multiplier })),
      evidence: { management_entry: "synthetic_or_management_review_required" },
    };
    try {
      const saved = await createPricingObjective({
        desired_owner_salary: form.salary,
        target_net_operating_margin: form.netMargin,
        currency: "USD",
        advanced_assumptions: advanced,
        methodology_classification: "newly_designed",
        methodology_notes:
          "Owner objectives use the native profitability equation; recovered workbook methods are reported separately where their required inputs are complete.",
      });
      setSuccess(`Draft revision ${saved.revision} saved. No price was published.`);
      setForm(EMPTY);
      setMarkupTiers(EMPTY_MARKUP_TIERS);
      await refresh();
      setSelectedObjectiveId(saved.id);
    } catch {
      setError("The draft was not saved. Check percentages, amounts, and double-counting declarations.");
    } finally {
      setSaving(false);
    }
  };

  const runPreview = async () => {
    if (!selectedObjectiveId || !canDraft) return;
    setSaving(true);
    setError(null);
    try {
      const useSensitivity = Boolean(
        sensitivity.baselinePrice && sensitivity.proposedPrice && sensitivity.variableCost &&
          sensitivity.baselineRate && sensitivity.volume && sensitivity.evidence,
      );
      const scenarioRates = [
        ["conservative", sensitivity.conservativeRate],
        ["expected", sensitivity.expectedRate],
        ["favorable", sensitivity.favorableRate],
      ].filter((entry) => entry[1]);
      const run = await createPricingPreview({
        objective_id: selectedObjectiveId,
        ...(selectedServiceId ? { service_item_id: selectedServiceId } : {}),
        ...(marketUpper && marketEvidence
          ? { market_supported_upper_price: marketUpper, market_evidence_reference: marketEvidence }
          : {}),
        ...(useSensitivity
          ? {
              sensitivity: {
                baseline_price: sensitivity.baselinePrice,
                proposed_price: sensitivity.proposedPrice,
                variable_cost_per_job: sensitivity.variableCost,
                baseline_acceptance_rate: sensitivity.baselineRate,
                evidence_reference: sensitivity.evidence,
                scenarios: scenarioRates.map(([name, rate]) => ({
                  name,
                  qualified_estimate_volume: sensitivity.volume,
                  acceptance_rate: rate,
                })),
              },
            }
          : {}),
      });
      setRuns((items) => [run, ...items]);
      setSuccess("Draft calculation completed and sealed. Published prices were not changed.");
    } catch {
      setError("The calculation failed closed. Complete required evidence and verify scenario inputs.");
    } finally {
      setSaving(false);
    }
  };

  if (!canRead) {
    return <Alert variant="danger">You are not authorized to inspect pricing objectives.</Alert>;
  }
  if (loading) return <Spinner label="Loading owner pricing intelligence" />;

  return (
    <div className="mx-auto max-w-7xl space-y-6 overflow-x-hidden pb-12">
      <header className="space-y-2">
        <p className="text-sm font-semibold text-action-primary">Luminary · Beacon · LIA</p>
        <h1 className="text-2xl font-bold sm:text-3xl">Owner-directed pricing</h1>
        <p className="max-w-3xl text-content-muted">
          Start with two decisions. TwelveHats keeps missing evidence unknown, tests financial feasibility,
          and produces draft recommendations for management review only.
        </p>
        <Link className="inline-flex min-h-11 items-center text-sm font-semibold text-action-primary" to="/price-book">
          Return to Price Book
        </Link>
      </header>

      {error && <Alert variant="danger" title="No pricing authority changed">{error}</Alert>}
      {success && <Alert variant="success">{success}</Alert>}
      <Alert variant="information" title="Draft-only safety boundary">
        HCP prices are not inputs. Workbook gross margin is separate from company net profit. This workspace
        cannot activate a Price Book version or rewrite an Estimate or Invoice.
      </Alert>

      <Card>
        <CardHeader>
          <CardTitle>Current company financial performance</CardTitle>
          <CardDescription>
            Verified admitted Job economics for {performancePeriod.start} through {performancePeriod.end};
            these values are never replaced with assumptions.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {!canReadPerformance ? (
            <Alert variant="warning">Your role cannot inspect company performance evidence.</Alert>
          ) : performanceUnavailable || !performance ? (
            <Alert variant="warning">Current performance evidence is unavailable. Pricing calculations will not treat it as zero.</Alert>
          ) : !performance.totals ? (
            <Alert variant="warning">
              Current performance is {performance.quality_state}. {performance.explanation}
            </Alert>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div><p className="text-sm text-content-muted">Admitted revenue</p><strong>{minorMoney(performance.totals.revenue, performance.currency)}</strong></div>
              <div><p className="text-sm text-content-muted">Direct labor</p><strong>{minorMoney(performance.totals.labor, performance.currency)}</strong></div>
              <div><p className="text-sm text-content-muted">Materials</p><strong>{minorMoney(performance.totals.materials, performance.currency)}</strong></div>
              <div><p className="text-sm text-content-muted">Gross contribution</p><strong>{minorMoney(performance.totals.gross_profit, performance.currency)}</strong></div>
              <div><p className="text-sm text-content-muted">Net operating result</p><strong>{minorMoney(performance.totals.net_profit, performance.currency)}</strong></div>
              <div><p className="text-sm text-content-muted">Evidence quality</p><strong>{performance.quality_state}</strong></div>
              <div><p className="text-sm text-content-muted">Complete Jobs</p><strong>{performance.complete_job_count} / {performance.job_count}</strong></div>
              <div><p className="text-sm text-content-muted">Fully allocated</p><strong>{performance.fully_allocated_available ? "Yes" : "No"}</strong></div>
            </div>
          )}
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,.95fr)]">
        <Card>
          <CardHeader>
            <CardTitle>Your financial objective</CardTitle>
            <CardDescription>Advanced assumptions are separate and carry forward from the prior revision when omitted.</CardDescription>
          </CardHeader>
          <CardContent>
            <form className="space-y-5" onSubmit={saveObjective}>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="1. Desired annual owner salary" required helperText="Salary is compensation expense, not an owner distribution.">
                  <Input aria-label="Desired annual owner salary" inputMode="decimal" min="0" required type="number" value={form.salary} onChange={(event) => setForm({ ...form, salary: event.target.value })} />
                </Field>
                <Field label="2. Desired net operating profit margin" required helperText="After owner salary; enter 0.10 for 10%. This is not the workbook pricing margin.">
                  <Input aria-label="Desired net operating profit margin" inputMode="decimal" max="0.99" min="0" required step="0.001" type="number" value={form.netMargin} onChange={(event) => setForm({ ...form, netMargin: event.target.value })} />
                </Field>
              </div>
              <Button variant="outline" onClick={() => setShowAdvanced((value) => !value)}>
                {showAdvanced ? "Hide advanced assumptions" : "Review advanced assumptions"}
              </Button>
              {showAdvanced && (
                <div className="grid gap-4 rounded-lg border border-stroke p-4 sm:grid-cols-2">
                  {[
                    ["Operating overhead (owner salary excluded)", "overhead"],
                    ["Owner salary burden rate", "salaryBurden"],
                    ["Direct cost ratio", "directCostRatio"],
                    ["Payment processing ratio", "processingRatio"],
                    ["Annual productive hours", "productiveHours"],
                    ["Historical revenue per productive hour", "historicalHourlyRevenue"],
                    ["Non-operating cash requirement", "cashRequirement"],
                    ["Direct labor per technician", "directLaborPerTech"],
                    ["Truck cost per technician", "truckCostPerTech"],
                    ["Shared overhead (owner salary excluded)", "sharedOverhead"],
                    ["Technician count", "technicianCount"],
                    ["Billable hours per technician", "billableHours"],
                    ["Historical service-pricing gross margin", "pricingGrossMargin"],
                    ["Minimum job charge", "minimumJob"],
                    ["Rounding increment", "roundingIncrement"],
                  ].map(([title, key]) => (
                    <Field key={key} label={title}>
                      <Input aria-label={title} min="0" step="any" type="number" value={form[key as keyof typeof form]} onChange={(event) => setForm({ ...form, [key]: event.target.value })} />
                    </Field>
                  ))}
                  <div className="sm:col-span-2 rounded-lg border border-stroke p-3">
                    <p className="mb-2 text-sm font-medium">Material markup matrix</p>
                    <p className="mb-3 text-xs text-content-muted">
                      Enter each cost boundary and multiplier. Blank rows remain unknown and are never treated as zero.
                    </p>
                    <div className="grid gap-2 sm:grid-cols-2">
                      <span className="text-xs text-content-muted">Minimum material cost</span>
                      <span className="text-xs text-content-muted">Selling multiplier</span>
                      {markupTiers.map((tier, index) => (
                        <div className="contents" key={index}>
                          <Input
                            aria-label={`Markup tier ${index + 1} minimum cost`}
                            min="0"
                            step="any"
                            type="number"
                            value={tier.minimum_cost}
                            onChange={(event) => setMarkupTiers((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, minimum_cost: event.target.value } : item))}
                          />
                          <Input
                            aria-label={`Markup tier ${index + 1} multiplier`}
                            min="0"
                            step="any"
                            type="number"
                            value={tier.multiplier}
                            onChange={(event) => setMarkupTiers((current) => current.map((item, itemIndex) => itemIndex === index ? { ...item, multiplier: event.target.value } : item))}
                          />
                        </div>
                      ))}
                    </div>
                  </div>
                  <p className="text-sm text-content-muted sm:col-span-2">
                    Blank values remain unknown. Historical workbook inputs are replayed only when complete and source-reviewed.
                  </p>
                </div>
              )}
              <Button disabled={!canDraft} loading={saving} type="submit">Save versioned draft</Button>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Objective history</CardTitle>
            <CardDescription>Approval supersedes the prior approved revision; it does not publish prices.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {objectives.length === 0 ? <p className="text-content-muted">No objective revisions yet.</p> : objectives.map((objective) => (
              <button className="w-full rounded-lg border border-stroke p-3 text-left" key={objective.id} onClick={() => setSelectedObjectiveId(objective.id)} type="button">
                <span className="flex flex-wrap items-center justify-between gap-2">
                  <strong>Revision {objective.revision}</strong><Badge variant={objective.status === "approved" ? "success" : "neutral"}>{objective.status}</Badge>
                </span>
                <span className="mt-2 block text-sm">{money(objective.desired_owner_salary, objective.currency)} salary · {percent(objective.target_net_operating_margin)} net profit</span>
                <span className="mt-1 block text-xs text-content-muted">{objective.methodology_classification.replaceAll("_", " ")}</span>
              </button>
            ))}
            {selectedObjective?.status === "draft" && canApprove && (
              <Button variant="outline" loading={saving} onClick={async () => {
                setSaving(true);
                try {
                  await approvePricingObjective(selectedObjective, "Management approved the stated salary and net operating profit objective for planning use.");
                  setSuccess("Management objective approved; no selling price was activated.");
                  await refresh();
                } finally { setSaving(false); }
              }}>Approve selected objective</Button>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Deterministic planning preview</CardTitle>
          <CardDescription>Select a service to add its tenant-scoped cost components. Historical HCP selling price is never read.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          <div className="grid gap-4 md:grid-cols-3">
            <Field label="Objective revision"><Select value={selectedObjectiveId} onChange={(event) => setSelectedObjectiveId(event.target.value)}>{objectives.map((item) => <option key={item.id} value={item.id}>Revision {item.revision} · {item.status}</option>)}</Select></Field>
            <Field label="Price Book service (optional)"><Select value={selectedServiceId} onChange={(event) => setSelectedServiceId(event.target.value)}><option value="">Company model only</option>{services.map((item) => <option key={item.id} value={item.id}>{item.code} · {item.name}</option>)}</Select></Field>
            <Field label="Market-supported upper price" helperText="Leave blank unless evidence exists."><Input aria-label="Market-supported upper price" min="0" step="any" type="number" value={marketUpper} onChange={(event) => setMarketUpper(event.target.value)} /></Field>
          </div>
          {marketUpper && <Field label="Market evidence reference" required><Input aria-label="Market evidence reference" required value={marketEvidence} onChange={(event) => setMarketEvidence(event.target.value)} /></Field>}
          <details className="rounded-lg border border-stroke p-4">
            <summary className="cursor-pointer font-semibold">Price sensitivity scenarios (optional)</summary>
            <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {[
                ["Baseline price", "baselinePrice"], ["Proposed price", "proposedPrice"],
                ["Variable cost per job", "variableCost"], ["Baseline acceptance rate", "baselineRate"],
                ["Qualified estimate volume", "volume"], ["Conservative acceptance rate", "conservativeRate"],
                ["Expected acceptance rate", "expectedRate"], ["Favorable acceptance rate", "favorableRate"],
              ].map(([title, key]) => <Field key={key} label={title}><Input min="0" step="any" type="number" value={sensitivity[key as keyof typeof sensitivity]} onChange={(event) => setSensitivity({ ...sensitivity, [key]: event.target.value })} /></Field>)}
              <Field className="sm:col-span-2 lg:col-span-4" label="Conversion evidence reference"><Input value={sensitivity.evidence} onChange={(event) => setSensitivity({ ...sensitivity, evidence: event.target.value })} /></Field>
            </div>
          </details>
          <Button disabled={!selectedObjectiveId || !canDraft} loading={saving} onClick={() => void runPreview()}>Calculate draft recommendation</Button>
        </CardContent>
      </Card>

      {currentRun && (
        <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-3" aria-label="Pricing calculation results">
          <Card><CardHeader><CardTitle>Financial requirement</CardTitle></CardHeader><CardContent className="space-y-2 text-sm">
            <p>Break-even revenue: <strong>{money(financial.break_even_revenue)}</strong></p>
            <p>Required annual revenue: <strong>{money(financial.required_annual_revenue)}</strong></p>
            <p>Required monthly revenue: <strong>{money(financial.required_monthly_revenue)}</strong></p>
            <p>Required revenue per productive hour: <strong>{money(financial.required_revenue_per_productive_hour)}</strong></p>
            <p>Capacity gap: <strong>{money(financial.capacity_gap)}</strong></p>
          </CardContent></Card>
          <Card><CardHeader><CardTitle>Service recommendation</CardTitle></CardHeader><CardContent className="space-y-2 text-sm">
            <p>{currentRun.result_snapshot.service_name ?? "No service selected"}</p>
            <p>Minimum: <strong>{money(currentRun.result_snapshot.service_price_band?.minimum_price)}</strong></p>
            <p>Recommended: <strong>{money(currentRun.result_snapshot.service_price_band?.recommended_price)}</strong></p>
            <p>Upper supported: <strong>{money(currentRun.result_snapshot.service_price_band?.upper_supported_price)}</strong></p>
            <p>Workbook-method candidate: <strong>{money(currentRun.result_snapshot.historical_workbook_candidate?.standard_candidate)}</strong></p>
          </CardContent></Card>
          <Card><CardHeader><CardTitle>Feasibility and controls</CardTitle></CardHeader><CardContent className="space-y-2 text-sm">
            <Badge variant={currentRun.status === "draft_only" ? "success" : "warning"}>{currentRun.status.replaceAll("_", " ")}</Badge>
            {warnings.map((item) => <p className="text-status-warning" key={item}>{item}</p>)}
            {alternatives.map((item) => <p key={item}>Alternative: {item}</p>)}
            {missing.length > 0 && <p>Unknown: {missing.map(label).join(", ")}</p>}
            <p className="break-all text-xs text-content-muted">Result evidence {currentRun.result_digest}</p>
            <p className="font-semibold">Publication authority: none</p>
          </CardContent></Card>
          <Card className="md:col-span-2 xl:col-span-3"><CardHeader><CardTitle>Management pricing strategies</CardTitle><CardDescription>These are deterministic decision scenarios, not predictions of market acceptance.</CardDescription></CardHeader><CardContent>
            {strategies.length === 0 ? <Alert variant="warning">Select a service with complete cost and labor evidence to compare strategies.</Alert> : (
              <div className="grid gap-4 lg:grid-cols-3">
                {strategies.map((strategy) => (
                  <div className="rounded-lg border border-stroke p-4" key={strategy.key}>
                    <div className="flex flex-wrap items-center justify-between gap-2"><strong>{strategy.name}</strong><Badge variant={strategy.status.includes("missing") || strategy.status.includes("below") ? "warning" : "neutral"}>{label(strategy.status)}</Badge></div>
                    <p className="mt-3 text-xl font-bold">{money(strategy.price)}</p>
                    <p className="mt-1 text-sm text-content-muted">Service-level margin: {strategy.achieved_service_margin == null ? "Unknown" : percent(strategy.achieved_service_margin)}</p>
                    <p className="mt-3 text-sm">{strategy.consequence}</p>
                  </div>
                ))}
              </div>
            )}
          </CardContent></Card>
        </div>
      )}

      <Card>
        <CardHeader><CardTitle>Catalog repricing readiness</CardTitle><CardDescription>Service names come from the tenant catalog. Historical HCP selling prices are not evaluated or inherited.</CardDescription></CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap gap-2">
            <Badge variant="neutral">{services.length} catalog services reviewed</Badge>
            <Badge variant={incompleteCatalog.length ? "warning" : "success"}>{incompleteCatalog.length} require evidence review</Badge>
          </div>
          {incompleteCatalog.length === 0 ? <p className="text-sm text-content-muted">All loaded services have a current labor and material cost basis.</p> : (
            <div className="max-h-80 overflow-y-auto rounded-lg border border-stroke">
              {incompleteCatalog.slice(0, 100).map(({ service, blockers }) => (
                <div className="border-b border-stroke p-3 last:border-b-0" key={service.id}>
                  <strong>{service.name}</strong>
                  <p className="text-xs text-content-muted">{service.code} · Missing or unresolved: {blockers.join(", ")}. No zero substitution.</p>
                </div>
              ))}
              {incompleteCatalog.length > 100 && <p className="p-3 text-sm text-content-muted">Showing 100 of {incompleteCatalog.length} services requiring review.</p>}
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>Governed industry benchmarks</CardTitle><CardDescription>Only sourced, dated, defined observations appear here. Workbook planning text is not admitted.</CardDescription></CardHeader>
        <CardContent>
          {benchmarks.length === 0 ? <Alert variant="warning">No defensible industry benchmark has been approved. TwelveHats will not invent one.</Alert> : (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{benchmarks.map((item) => <div className="rounded-lg border border-stroke p-3" key={item.id}><div className="flex justify-between gap-2"><strong>{label(item.metric_key)}</strong><Badge variant={item.status === "approved" ? "success" : "neutral"}>{item.status}</Badge></div><p className="mt-2">{item.value} {item.unit}</p><p className="mt-1 text-sm text-content-muted">{item.source_title} · {item.publisher} · {item.published_on}</p><p className="mt-1 text-xs text-content-muted">{Object.values(item.applicability).join(" · ")}</p></div>)}</div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
