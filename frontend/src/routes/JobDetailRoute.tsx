import { WorkCustomerFiles } from "../components/customers/WorkCustomerFiles";
import { useCustomerRosterState } from "../hooks/useCustomerRosterState";
import { ArrowLeft } from "lucide-react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import {
  AppointmentSummaryTable,
  CustomerSummaryCard,
  JobOperationalDetails,
  ServiceLocationCard,
} from "../components/jobs/JobDetailSections";
import { JobPriorityBadge, JobStatusBadge } from "../components/jobs/JobBadges";
import { JobsErrorState, JobsLoadingState } from "../components/jobs/JobStates";
import { LifecycleActionButtons } from "../components/jobs/LifecycleActionButtons";
import { JobCompletionStatus } from "../components/jobs/JobCompletionStatus";
import { ScheduleJobPanel } from "../components/jobs/ScheduleJobPanel";
import { JobMaterialsCard } from "../components/jobs/JobMaterialsCard";
import { useAuth, useHasPermission } from "../auth";
import { useJob } from "../hooks/useJobs";
import { useJobMaterials } from "../hooks/useInventory";
import { customerReturnPath, schedulingReturnPath } from "../routing/paths";
import { Alert, Button } from "../ui";

export function JobDetailRoute() {
  const { activeCompany } = useAuth();
  const { jobId } = useParams();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const returnTo = schedulingReturnPath(searchParams.get("returnTo"));
  const hasSchedulingReturn = searchParams.has("returnTo") && returnTo !== "/scheduling";
  const rosterState = useCustomerRosterState();
  const canRead = useHasPermission("COMPANY_JOB_READ");
  const canReadCustomer = useHasPermission("COMPANY_CUSTOMER_READ");
  const canExecute = useHasPermission("COMPANY_JOB_EXECUTE");
  const canManageScheduling = useHasPermission("COMPANY_SCHEDULING_MANAGE");
  const canManageJobs = useHasPermission("COMPANY_JOB_MANAGE");
  const canSchedule = canManageScheduling && canManageJobs;
  const canAssign = useHasPermission("COMPANY_DISPATCH_MANAGE");
  const canReadInventory = useHasPermission("COMPANY_INVENTORY_READ");
  const canReadInvoices = useHasPermission("COMPANY_INVOICE_READ");
  const query = useJob(jobId, canRead);
  const materialsQuery = useJobMaterials(jobId, canRead && canReadInventory);
  if (!canRead) {
    return <Alert variant="danger">You are not authorized to view this Job.</Alert>;
  }
  if (query.isLoading) return <JobsLoadingState />;
  if (query.isError || !query.data) {
    return (
      <JobsErrorState
        error={query.error}
        onRetry={() => void query.refetch()}
      />
    );
  }
  const job = query.data;
  if (!activeCompany || job.company_id !== activeCompany.id || job.id !== jobId
    || !activeCompany.branches.some(branch => branch.id === job.branch_id)
    || !job.customer_id || job.customer_id !== job.customer?.id
    || !job.service_location_id || job.service_location_id !== job.service_location?.id) {
    return <Alert variant="warning" title="Job details unavailable"
      action={<Button onClick={() => void query.refetch()}>Retry</Button>}>
      The customer, location or branch could not be confirmed.
    </Alert>;
  }
  const customerReturn = canReadCustomer
    ? customerReturnPath(searchParams.get("returnTo"), job.customer.id, job.service_location.id) : null;
  const backPath = customerReturn ?? (hasSchedulingReturn ? returnTo : "/jobs");
  const backLabel = customerReturn ? "Back to Customer" : hasSchedulingReturn ? "Back to Schedule" : "Back to Jobs";
  return (
    <div className="min-w-0 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link
          className="inline-flex min-h-11 items-center gap-2 text-sm text-action-primary"
          to={backPath}
          state={customerReturn ? rosterState : undefined}
        >
          <ArrowLeft size={16} /> {backLabel}
        </Link>
        {canReadCustomer && jobId ? (
          <Button
            variant="secondary"
            onClick={() =>
              navigate(
                `/lia?contextDomain=jobs&contextId=${encodeURIComponent(jobId)}`,
              )
            }
          >
            Ask LIA about this Job
          </Button>
        ) : null}
      </div>
      <header className="grid min-w-0 gap-4 lg:grid-cols-[minmax(0,1fr)_auto]">
        <div className="min-w-0">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <h2 className="break-all text-2xl font-bold sm:text-3xl">
              {job.job_number}
            </h2>
            <JobStatusBadge status={job.status} />
            <JobPriorityBadge priority={job.priority} />
          </div>
          <p className="mt-2 whitespace-pre-wrap break-words text-content-muted">
            {job.customer_reported_problem ?? "No customer-reported problem"}
          </p>
        </div>
        {canExecute && <LifecycleActionButtons job={job} />}
      </header>
      <div className="grid min-w-0 gap-4 lg:grid-cols-2">
        <CustomerSummaryCard job={job} canOpenCustomer={canReadCustomer} returnTo={hasSchedulingReturn ? returnTo : undefined} />
        <ServiceLocationCard job={job} canOpenCustomer={canReadCustomer} returnTo={hasSchedulingReturn ? returnTo : undefined} />
      </div>
      {canReadCustomer && (
        <WorkCustomerFiles forJob work={job} location={job.service_location} />
      )}
      <JobOperationalDetails job={job} />
      {canReadInvoices && <div className="rounded-xl border border-stroke p-ui-4 sm:p-ui-6"><h3 className="font-semibold">Invoices</h3><p className="mt-2 text-sm text-content-muted">Find invoices connected to this job. Invoice details open in the Invoices workspace.</p><Link className="mt-3 inline-flex min-h-11 items-center font-semibold text-action-primary hover:underline" to={`/invoices?query=${encodeURIComponent(job.job_number)}`}>View related invoices</Link></div>}
      {canManageJobs && job.appointments.length > 0 ? <div className="rounded-xl border border-stroke p-ui-4 sm:p-ui-6"><h3 className="font-semibold">Estimate this Job</h3><p className="mt-2 text-sm text-content-muted">Create an approved Price Book-backed Estimate for this Job without creating a duplicate Job.</p><Link className="mt-3 inline-flex min-h-11 items-center font-semibold text-action-primary hover:underline" to={`/estimates?customerId=${encodeURIComponent(job.customer.id)}&locationId=${encodeURIComponent(job.service_location.id)}&jobId=${encodeURIComponent(job.id)}`}>Create Estimate for this Job</Link></div> : null}
      {canReadInventory && materialsQuery.data ? (
        <JobMaterialsCard materials={materialsQuery.data} />
      ) : null}
      {canReadInventory && materialsQuery.isError ? (
        <Alert variant="warning">Job material readiness is currently unavailable.</Alert>
      ) : null}
      {canSchedule && job.appointments.length === 0 && !["completed", "cancelled"].includes(job.status) ? <ScheduleJobPanel job={job} canAssign={canAssign} returnTo={hasSchedulingReturn ? returnTo : undefined} /> : null}
      <AppointmentSummaryTable job={job} returnTo={hasSchedulingReturn ? returnTo : undefined} />
      <JobCompletionStatus jobId={job.id} />
    </div>
  );
}
