import { useState } from "react";

import { useAuth, useHasPermission } from "../../auth";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { CustomerFiles, type FileSite } from "./CustomerFiles";

type CustomerWork = {
  id: string;
  company_id: string;
  branch_id: string;
  customer_id: string;
  service_location_id: string | null;
};

export function WorkCustomerFiles({ work, location, forJob }: { forJob?: boolean; work: CustomerWork; location?: FileSite }) {
  const { activeCompany } = useAuth();
  const scope = useCustomerScope();
  const canReadJobs = useHasPermission("COMPANY_JOB_READ");
  const canRead = useHasPermission("COMPANY_CUSTOMER_READ");
  const canManage = useHasPermission("COMPANY_CUSTOMER_MANAGE");
  if (!canRead || !work.customer_id || !activeCompany?.id || work.company_id !== activeCompany.id) return null;
  const branch = activeCompany.default_branch_id ?? activeCompany.branches[0]?.id;
  if (!branch || branch !== work.branch_id) {
    return <p className="text-sm text-content-muted print:hidden">Customer files are available in the branch assigned to this work.</p>;
  }
  return <FileDisclosure key={JSON.stringify([scope, work.id, work.customer_id, canManage])}
    canReadJobs={canReadJobs} jobId={forJob && canReadJobs ? work.id : undefined}
    siteId={work.service_location_id ?? undefined}
    site={location && location.id === work.service_location_id ? location : undefined}
    customerId={work.customer_id} canManage={canManage} />;
}

function FileDisclosure({ customerId, canManage, siteId, site, jobId, canReadJobs }: { canReadJobs: boolean; jobId?: string; customerId: string; siteId?: string; canManage: boolean; site?: FileSite }) {
  // Keep transfers and retry selections alive if the operator collapses the panel.
  const [started, setStarted] = useState(false);
  return (
    <details className="rounded-xl border border-stroke p-ui-4 print:hidden"
      onToggle={event => { if (event.currentTarget.open) setStarted(true); }}>
      <summary className="cursor-pointer font-semibold">Customer photos and documents</summary>
      <p className="my-3 text-sm text-content-muted">
        {siteId
          ? "Files open at the service location for this work. Choose All customer files to see other locations and unlinked files."
          : "This work has no service location. Files belong to the customer in this branch."}
        {canManage && (siteId ? " Check File location before uploading." : " Uploads are saved to the customer only.")}
      </p>
      {started && <CustomerFiles canReadJobs={canReadJobs} jobId={jobId} customerId={customerId} canManage={canManage} initialSite={siteId} sites={site ? [site] : []} />}
    </details>
  );
}
