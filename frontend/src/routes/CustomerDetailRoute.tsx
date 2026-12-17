import { Navigate, useLocation, useNavigate, useParams, useSearchParams } from "react-router";

import { CustomerDetailView } from "../components/customers/CustomerDetailView";
import { useHasPermission } from "../auth";
import { Alert, Button } from "../ui";
import { locationFilesTarget, schedulingReturnPath } from "../routing/paths";

export function CustomerDetailRoute() {
  const { customerId } = useParams();
  const navigate = useNavigate();
  const { state, hash, key } = useLocation();
  const rosterKey = state?.rosterKey;
  const siteFiles = locationFilesTarget(hash);
  const archivedFileId = hash.match(/^#archived-file-([a-zA-Z0-9_-]+)$/)?.[1];
  const fileId = siteFiles?.fileId ?? archivedFileId ?? hash.match(/^#file-([a-zA-Z0-9_-]+)$/)?.[1];
  const noteId = hash.match(/^#note-([a-zA-Z0-9_-]+)$/)?.[1];
  const contactId = hash.match(/^#contact-([a-zA-Z0-9_-]+)$/)?.[1];
  const locationId = hash.match(/^#service-location-([a-zA-Z0-9_-]+)$/)?.[1];
  const [searchParams] = useSearchParams();
  const returnTo = schedulingReturnPath(searchParams.get("returnTo"));
  const canRead = useHasPermission("COMPANY_CUSTOMER_READ");
  const canReadRelated = [
    useHasPermission("COMPANY_JOB_READ"),
    useHasPermission("COMPANY_ESTIMATE_READ"),
    useHasPermission("COMPANY_INVOICE_READ"),
    useHasPermission("COMPANY_SERVICE_AGREEMENT_READ"),
  ].some(Boolean);

  if (!customerId) {
    return <Navigate replace to="/customers" />;
  }
  if (!canRead) return <Alert variant="danger">You are not authorized to view this Customer.</Alert>;

  if (!siteFiles && /^#(?:archived-)?location-files-/.test(hash)) {
    return <Alert variant="warning" title="Invalid location file link"
      action={<Button onClick={() => navigate({ hash: "" }, { state, replace: true })}>Open customer</Button>}>
      Check the original file link or choose a location from the customer.
    </Alert>;
  }

  return (
    <div className="min-w-0 space-y-4">
      {canReadRelated ? (
        <div className="flex justify-end">
          <Button
            variant="secondary"
            onClick={() =>
              navigate(
                `/lia?contextDomain=customers&contextId=${encodeURIComponent(customerId)}`,
              )
            }
          >
            Ask LIA about this Customer
          </Button>
        </div>
      ) : null}
      <CustomerDetailView
        customerId={customerId}
        locationId={locationId}
        contactId={contactId}
        noteId={noteId}
        focusContext={hash === "#internal-context"}
        fileId={fileId}
        archivedFile={!!archivedFileId || !!siteFiles?.archived}
        filesLocationId={siteFiles?.siteId}
        routeKey={key}
        rosterKey={typeof rosterKey === "string" ? rosterKey : undefined}
        onBack={() => searchParams.has("returnTo")
          ? navigate(returnTo)
          : navigate("/customers", { state: typeof rosterKey === "string" ? { rosterKey } : null })}
      />
    </div>
  );
}
