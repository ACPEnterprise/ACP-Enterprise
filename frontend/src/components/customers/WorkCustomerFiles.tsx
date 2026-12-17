import { useState } from "react";

import { useAuth, useHasPermission } from "../../auth";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { CustomerFiles, type FileSite } from "./CustomerFiles";

type CustomerWork = {
  id: string;
  company_id: string;
  branch_id: string;
  customer_id: string;
  service_location_id: string;
};

export function WorkCustomerFiles({ work, location }: { work: CustomerWork; location?: FileSite }) {
  const { activeCompany } = useAuth();
  const scope = useCustomerScope();
  const canManage = useHasPermission("COMPANY_CUSTOMER_MANAGE");
  if (!work.customer_id || !activeCompany?.id || work.company_id !== activeCompany.id) return null;
  const branch = activeCompany.default_branch_id ?? activeCompany.branches[0]?.id;
  if (!branch || branch !== work.branch_id) {
    return <p className="text-sm text-content-muted">Customer files are available in the branch assigned to this work.</p>;
  }
  return <FileDisclosure key={JSON.stringify([scope, work.id, work.customer_id, canManage])}
    site={location && location.id === work.service_location_id ? location : undefined}
    customerId={work.customer_id} canManage={canManage} />;
}

function FileDisclosure({ customerId, canManage, site }: { customerId: string; canManage: boolean; site?: FileSite }) {
  // Keep transfers and retry selections alive if the operator collapses the panel.
  const [started, setStarted] = useState(false);
  return (
    <details className="rounded-xl border border-stroke p-ui-4"
      onToggle={event => { if (event.currentTarget.open) setStarted(true); }}>
      <summary className="cursor-pointer font-semibold">Customer photos and documents</summary>
      <p className="my-3 text-sm text-content-muted">
        These files belong to the customer and are shared across their service locations in this branch.
        {canManage && " New uploads are saved to the customer record."}
      </p>
      {started && <CustomerFiles customerId={customerId} canManage={canManage} sites={site ? [site] : []} />}
    </details>
  );
}
