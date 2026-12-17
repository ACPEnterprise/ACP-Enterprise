export const customersPath = () => "/customers";
export const customerReviewPath = (customer: { id: string; archived_at: string | null }) =>
  customer.archived_at ? `/customers?reviewCustomer=${encodeURIComponent(customer.id)}` : customerDetailPath(encodeURIComponent(customer.id));
export const customerDetailPath = (customerId: string) =>
  `/customers/${customerId}`;
export const customerLocationFilesPath = (customerId: string, locationId: string, archived = false) =>
  customerDetailPath(encodeURIComponent(customerId)) + (archived ? "#archived-location-files-" : "#location-files-")
    + encodeURIComponent(locationId);
export const customerFileHash = (fileId: string, archived = false) =>
  (archived ? "#archived-file-" : "#file-") + encodeURIComponent(fileId);
export const customerFilePath = (customerId: string, fileId: string, archived = false) =>
  customerDetailPath(encodeURIComponent(customerId)) + customerFileHash(fileId, archived);
export const customerFileJobPath = (jobId: string, customerId: string, fileId: string, archived = false) =>
  jobDetailPath(encodeURIComponent(jobId)) + "?returnTo=" + encodeURIComponent(customerFilePath(customerId, fileId, archived));
export const customerContactPath = (customerId: string, contactId: string) =>
  `${customerDetailPath(customerId)}#contact-${contactId}`;
export const customerLocationPath = (customerId: string, locationId: string) =>
  `${customerDetailPath(customerId)}#service-location-${locationId}`;

export const jobsPath = () => "/jobs";
export const jobDetailPath = (jobId: string) => `/jobs/${jobId}`;
export const appointmentDetailPath = (appointmentId: string) =>
  `/appointments/${appointmentId}`;
export const schedulingPath = () => "/scheduling";
export const dispatchPath = () => "/dispatch";
export const employeeDetailPath = (employeeId: string) =>
  `/employees?employee=${encodeURIComponent(employeeId)}`;

export function schedulingReturnPath(value: string | null): string {
  if (!value) return schedulingPath();
  try {
    const url = new URL(value, "https://acp.invalid");
    return url.origin === "https://acp.invalid" &&
      url.pathname === schedulingPath()
      ? `${url.pathname}${url.search}`
      : schedulingPath();
  } catch {
    return schedulingPath();
  }
}

export function customerReturnPath(value: string | null, customerId?: string, siteId?: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value, "https://acp.invalid");
    if (url.origin !== "https://acp.invalid" || !/^\/customers\/[a-zA-Z0-9_-]+$/.test(url.pathname)) return null;
    if (customerId && url.pathname !== customerDetailPath(customerId)) return null;
    if (!url.hash) return url.pathname;
    if (customerId && /^#(?:archived-)?file-[a-zA-Z0-9_-]+$/.test(url.hash)) return url.pathname + url.hash;
    if (!/^#service-location-[a-zA-Z0-9_-]+$/.test(url.hash)) return null;
    if (siteId !== undefined && (!siteId || url.hash !== `#service-location-${siteId}`)) return url.pathname;
    return url.pathname + url.hash;
  } catch {
    return null;
  }
}

export const withSchedulingReturn = (path: string, returnTo: string) => {
  const url = new URL(path, "https://acp.invalid");
  url.searchParams.set("returnTo", returnTo);
  return `${url.pathname}${url.search}${url.hash}`;
};
