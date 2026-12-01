import { Activity, Radio } from "lucide-react";

import { RevenueTrendChart } from "../components/RevenueTrendChart";
import { useHasPermission } from "../auth";
import { KPIStatCard } from "../components/dashboard/KPIStatCard";
import { useAnalyticsSummary } from "../hooks/useAnalyticsSummary";
import type { AnalyticsMetricKey } from "../types/analytics";
import { Alert, Card, Spinner } from "../ui";

function formatCurrency(value: string | number | null): string {
  if (value == null) return "Unavailable";
  const numericValue = Number(value);
  if (!Number.isFinite(numericValue)) return "Unavailable";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(numericValue);
}

function formatEventName(eventType: string): string {
  return eventType
    .replaceAll(".", " ")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

function formatCount(metric: { value: string | number; completeness?: string }): string {
  return metric.completeness === "NO_EVENTS" ? "No current events" : String(metric.value);
}

export function MissionControlRoute() {
  const canRead = useHasPermission("COMPANY_ANALYTICS_READ");
  const { data, isLoading, isError, dataUpdatedAt } = useAnalyticsSummary(canRead);
  const metrics = data
    ? [
        { key: "cash_collected" as AnalyticsMetricKey, label: data.cash_collected.name, value: formatCurrency(data.cash_collected.value) },
        { key: "booked_revenue" as AnalyticsMetricKey, label: data.booked_revenue.name, value: formatCurrency(data.booked_revenue.value) },
        { key: "new_customers" as AnalyticsMetricKey, label: data.new_customers.name, value: formatCount(data.new_customers) },
        { key: "appointments_booked" as AnalyticsMetricKey, label: data.appointments_booked.name, value: formatCount(data.appointments_booked) },
        { key: "total_events" as AnalyticsMetricKey, label: data.total_events.name, value: formatCount(data.total_events) },
      ]
    : [];

  if (!canRead) {
    return <Alert variant="danger">You are not authorized to view Mission Control.</Alert>;
  }

  return (
    <>
      <section className="mb-ui-6 sm:mb-ui-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-action-primary">
            <Activity size={18} />
            <span className="text-sm font-medium">Real-Time Operations</span>
          </div>
          <div className="flex min-h-11 items-center gap-2 rounded-full border border-stroke bg-surface-subtle px-4 py-2 text-sm text-content-secondary">
            <Radio size={15} aria-hidden="true" />
            {isError
              ? "Analytics API unavailable"
              : isLoading
                ? "Checking analytics API"
                : "Analytics API available"}
          </div>
        </div>
        <h2 className="mt-2 text-2xl font-bold tracking-tight text-content sm:text-3xl">Mission Control</h2>
        <p className="mt-2 text-content-muted">Authoritative analytics currently available to ACP Enterprise.</p>
        <p className="mt-2 text-xs text-content-muted">
          Analytics API availability does not represent complete operational system health.
        </p>
        {dataUpdatedAt > 0 && <p className="mt-2 text-xs text-content-muted">Last updated: {new Date(dataUpdatedAt).toLocaleTimeString()}</p>}
        {data && <p className="mt-2 text-xs text-content-muted">Evidence window: {new Date(data.period_start).toLocaleString()}–{new Date(data.period_end).toLocaleString()} · {data.timezone} · business event projection</p>}
      </section>

      {isLoading && <Card className="flex min-h-32 items-center justify-center"><Spinner label="Loading analytics" /></Card>}
      {isError && (
        <Alert variant="danger" title="Analytics unavailable">
          Unable to load analytics from the FastAPI backend.
        </Alert>
      )}
      {data && (
        <>
          {data.historical?.available && (
            <section className="mb-ui-6 space-y-ui-4" aria-labelledby="historical-analytics-heading">
              <div>
                <p className="text-sm font-semibold text-action-primary">Historical source analytics</p>
                <h3 id="historical-analytics-heading" className="mt-1 text-xl font-semibold text-content">Recovered business history</h3>
                <p className="mt-1 text-sm text-content-muted">
                  Read-only HCP operational history and QBO source evidence. Coverage {data.historical.coverage_start ?? "unavailable"}–{data.historical.coverage_end ?? "unavailable"}; currency {data.historical.currency ?? "unavailable"}.
                </p>
              </div>
              <div className="grid gap-ui-3 sm:grid-cols-2 xl:grid-cols-6">
                <KPIStatCard label="Historical customers" value={String(data.historical.customer_count)} href="/customers" />
                <KPIStatCard label="Historical jobs" value={String(data.historical.job_count)} href="/jobs" />
                <KPIStatCard label="Completed jobs" value={String(data.historical.completed_job_count)} href="/jobs" />
                <KPIStatCard label="Historical appointments" value={String(data.historical.appointment_count)} href="/dispatch" />
                <KPIStatCard label="Historical invoices" value={String(data.historical.invoice_count)} href="/invoices" />
                <KPIStatCard label="Historical payments" value={String(data.historical.payment_count)} href="/payments" />
              </div>
              <div className="grid gap-ui-3 sm:grid-cols-2">
                <Card className="dashboard-card-border p-ui-4"><p className="text-sm text-content-muted">Historical booked revenue</p><p className="mt-1 text-2xl font-semibold">{formatCurrency(data.historical.booked_revenue.value)}</p><p className="mt-1 text-xs text-content-muted">{data.historical.booked_revenue.completeness} · QBO source evidence</p></Card>
                <Card className="dashboard-card-border p-ui-4"><p className="text-sm text-content-muted">Historical cash collected</p><p className="mt-1 text-2xl font-semibold">{formatCurrency(data.historical.cash_collected.value)}</p><p className="mt-1 text-xs text-content-muted">{data.historical.cash_collected.completeness} · QBO source evidence</p></Card>
              </div>
              <Alert variant="information">HCP and QBO monetary records are not added together. QBO is the sole monetary authority for these historical totals; HCP remains the operational-history authority.</Alert>
            </section>
          )}
          {(data.cash_collected.completeness === "PARTIAL" || data.booked_revenue.completeness === "PARTIAL") && (
            <Alert variant="warning" title="Some monetary events were excluded">
              Analytics found payment or booking events without usable monetary evidence. Displayed totals include only admitted amounts; missing amounts were not treated as zero.
            </Alert>
          )}
          <section className="grid gap-ui-3 sm:grid-cols-2 xl:grid-cols-5">
            {metrics.map((metric) => {
              const params = new URLSearchParams({ metric: metric.key, period_start: data.period_start, period_end: data.period_end });
              return <KPIStatCard key={metric.label} label={metric.label} value={metric.value} href={`/mission-control/drilldown?${params.toString()}`} />;
            })}
          </section>
          <section className="mt-ui-6 grid gap-ui-5 xl:grid-cols-[1.5fr_1fr]">
            <Card className="dashboard-card-border">
              <p className="text-sm text-action-primary">Live Analytics</p>
              <h3 className="mt-1 text-xl font-semibold text-content">Revenue Performance</h3>
              <RevenueTrendChart />
            </Card>
            <Card className="dashboard-card-border">
              <p className="text-sm text-action-primary">Business Event Engine</p>
              <h3 className="mt-1 text-xl font-semibold text-content">Recent Activity</h3>
              <div className="mt-ui-5 space-y-ui-4">
                {data.recent_activity.length === 0 && <p className="text-sm text-content-muted">No recent authoritative activity is available.</p>}
                {data.recent_activity.map((event, index) => (
                  <div key={`${event.event_type}-${event.occurred_at}-${index}`} className="flex gap-3">
                    <div className="mt-1 h-2.5 w-2.5 shrink-0 rounded-full bg-status-success" />
                    <div className="min-w-0">
                      <p className="break-words text-sm font-medium text-content">{formatEventName(event.event_type)}</p>
                      <p className="mt-1 break-words text-xs text-content-muted">{event.entity_type} · {new Date(event.occurred_at).toLocaleTimeString()}</p>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          </section>
        </>
      )}
    </>
  );
}
