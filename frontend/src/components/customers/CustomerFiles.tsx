import { searchRows, validFileCounts } from "../../api/searchRows";
import { QueryClientContext } from "@tanstack/react-query";
import { useCallback, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";

import { apiClient } from "../../api/client";
import { useAuth } from "../../auth";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { Button, Card, Input } from "../../ui";
import { FileJobLinks } from "./FileJobLinks";
import { proposeUploadName, validUploadName } from "./customerUploadName";

type CustomerFile = {
  id: string;
  customer_id: string;
  branch_id: string;
  filename: string;
  caption?: string;
  caption_version?: number;
  archived?: boolean;
  archive_version?: number;
  media_type: string;
  size_bytes: number;
  created_at: string;
  sha256: string;
  linked_job_id?: string;
  location_ids?: string[];
};
type CaptionEditor = { file: CustomerFile; draft: string; conflict?: boolean };
function hasCaptionMetadata(file: CustomerFile) {
  return typeof file.caption === "string" && Array.from(file.caption).length <= 500
    && Number.isSafeInteger(file.caption_version) && file.caption_version! >= 0;
}

type UploadResult = {
  name: string;
  outcome: string;
  retry?: PendingFile;
  repair?: { stem: string; extension: string };
  saved?: CustomerFile;
  savedSite?: string;
  archivedId?: string;
  archivedDigest?: string;
};
type Page = { withheld?: number; job_id?: string; job_only?: boolean; items: CustomerFile[]; has_more: boolean; location_id?: string; location_active?: boolean };
type PendingFile = { jobId?: string; skipJob?: boolean; file: File; site: string; review?: boolean; uploadName?: string };
const pendingName = (item: PendingFile) => item.uploadName ?? item.file.name;
export type FileSite = {
  id: string;
  nickname?: string | null;
  address_line_1: string;
  address_line_2?: string | null;
  city: string;
  state: string;
  postal_code: string;
  active?: boolean;
  archived_at?: string | null;
};
type Props = { onActivity?: (id: string) => void; canReadJobs?: boolean; jobId?: string; customerId: string; canManage: boolean; sites?: FileSite[]; initialSite?: string; initialFile?: string; initialArchived?: boolean; siteRouteKey?: string; requireKnownSite?: boolean };

function siteName(site: FileSite) {
  return [site.nickname, site.address_line_1, site.address_line_2, site.city, site.state, site.postal_code]
    .filter(Boolean).join(", ") || "Address unavailable";
}

function writable(site: FileSite) {
  return site.active !== false && !site.archived_at;
}
const limit = 10 * 1024 * 1024;

function validFile(file: CustomerFile) {
  return (file.location_ids === undefined || (Array.isArray(file.location_ids) && file.location_ids.every(id => typeof id === "string")))
    && typeof file.id === "string" && !!file.id && !file.id.includes("/") && !file.id.includes("\\") && !/^\.{1,2}$/.test(file.id)
    && typeof file.filename === "string" && !!file.filename.trim()
    && typeof file.media_type === "string" && /^(image\/(jpeg|png|webp)|application\/pdf)$/.test(file.media_type)
    && Number.isSafeInteger(file.size_bytes) && file.size_bytes > 0 && file.size_bytes <= limit
    && typeof file.sha256 === "string" && /^[a-f0-9]{64}$/.test(file.sha256);
}

function unchangedFileDetails(before: CustomerFile, after: CustomerFile) {
  const sites = new Set(before.location_ids);
  const returned = new Set(after.location_ids);
  return before.filename === after.filename && before.media_type === after.media_type
    && before.created_at === after.created_at && before.size_bytes === after.size_bytes
    && before.caption === after.caption && before.caption_version === after.caption_version
    && sites.size === before.location_ids?.length && returned.size === after.location_ids?.length
    && sites.size === returned.size && [...sites].every(id => returned.has(id));
}

function fileDetails(file: CustomerFile) {
  const date = new Date(file.created_at);
  const saved = Number.isFinite(date.getTime()) ? date.toLocaleString() : "Date unavailable";
  return `${saved} · ${Math.ceil(file.size_bytes / 1024)} KiB · File ${file.id.slice(0, 8)}`;
}

async function digest(buffer: ArrayBuffer) {
  const hash = await globalThis.crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
}

type Verified = { file: CustomerFile; url: string | null };

type CheckedBody = { file: CustomerFile; blob: Blob };

async function readFileBody(file: CustomerFile, signal: AbortSignal, locations?: string[]): Promise<CheckedBody | undefined> {
  const url = `/api/v1/customers/${encodeURIComponent(file.customer_id)}/files/${encodeURIComponent(file.id)}`;
  const { data } = await apiClient.get<Blob>(url, {
    params: {
      branch_id: file.branch_id,
      ...(locations?.length ? { location_id: locations.length === 1 ? locations[0] : locations }
        : locations ? { without_location: true } : {}),
      ...(file.linked_job_id && { job_id: file.linked_job_id }),
      ...(file.archive_version !== undefined && { expected_version: file.archive_version }),
    },
    paramsSerializer: { indexes: null },
    responseType: "blob", signal, timeout: 90000,
  });
  if (signal.aborted || data.size > limit || data.size !== file.size_bytes
    || await digest(await data.arrayBuffer()) !== file.sha256) return;
  // Use the allowlisted format only after checking the entire byte stream.
  if (signal.aborted) return;
  return { file, blob: new Blob([data], { type: file.media_type }) };
}

function useVerifiedFile() {
  const [file, setFile] = useState<Verified>();
  // Navigation can unmount the reader before a completed transfer renders.
  // Own the URL from creation, including that interval.
  const current = useRef<string | null>(null);
  const release = useCallback(() => {
    if (current.current) URL.revokeObjectURL(current.current);
    current.current = null;
  }, []);
  useLayoutEffect(() => release, [release]);
  const show = useCallback((body: CheckedBody | undefined) => {
    release();
    if (!body) return setFile(undefined);
    try {
      current.current = URL.createObjectURL(body.blob);
    } catch {
      current.current = null;
    }
    setFile({ file: body.file, url: current.current });
  }, [release]);
  return [file, show] as const;
}

function VerifiedFile({ file, url, close }: Verified & { close: () => void }) {
  const [previewFailed, setPreviewFailed] = useState(false);
  const download = useRef<HTMLAnchorElement>(null);
  useLayoutEffect(() => { if (url) download.current?.focus(); }, [url]);
  if (url === null) return <div role="alert">
    This browser could not open the verified file. <Button type="button" onClick={close}>Close</Button>
  </div>;
  return <section aria-label="Verified file" className="mt-3 rounded-lg border border-stroke p-3">
    <div className="flex flex-wrap items-center gap-3">
      <strong className="break-all">{file.filename}</strong>
      <span className="text-sm text-content-muted">{fileDetails(file)}</span>
      {!previewFailed && <a className="text-action-primary underline" href={url} target="_blank" rel="noopener noreferrer">
        {file.media_type === "application/pdf" ? "Open PDF in new tab" : "Open full photo in new tab"}
      </a>}
      <a ref={download} className="text-action-primary underline" href={url} download={file.filename}>Download</a>
      <Button type="button" variant="ghost" onClick={close}>Close</Button>
    </div>
    {previewFailed ? <p role="status">Photo preview unavailable. You can still download the verified file.</p> :
      file.media_type.startsWith("image/") && <img onError={() => setPreviewFailed(true)} src={url} alt={file.filename} className="mt-3 max-h-96 max-w-full object-contain" />}
  </section>;
}

type DirectoryFile = Pick<CustomerFile, "id" | "customer_id" | "branch_id" | "filename" | "caption" | "size_bytes" | "created_at">
  & { matching_job_id?: string; media_type?: string; has_location?: boolean; matching_locations?: string[]; matching_location_ids?: string[] };

export function SavedFilePreview({ match, close, refresh }: {
  match: DirectoryFile; close: () => void; refresh: () => void;
}) {
  const [verified, setVerified] = useVerifiedFile();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useLayoutEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function load() {
      // Branch search deliberately omits the digest. Recheck this one active
      // customer file before requesting bytes and never cache its body.
      const { data } = await apiClient.get<Page>(`/api/v1/customers/${encodeURIComponent(match.customer_id)}/files`, {
        params: { branch_id: match.branch_id, file_id: match.id, page: 1,
          ...(match.matching_job_id && { job_id: match.matching_job_id, job_only: true }) }, signal,
      });
      if (signal.aborted) return;
      const file = data?.items?.[0];
      const matchedSites = match.matching_location_ids ?? [];
      if (!file || !Array.isArray(data.items) || data.items.length !== 1 || !validFileCounts(data) || data.has_more !== false || data.withheld
        || (match.matching_job_id && (data.job_id !== match.matching_job_id || data.job_only !== true
          || file.linked_job_id !== match.matching_job_id))
        || !validFile(file) || file.archived !== false || file.id !== match.id
        || file.customer_id !== match.customer_id || file.branch_id !== match.branch_id
        || file.filename !== match.filename || file.size_bytes !== match.size_bytes
        || file.media_type !== match.media_type || file.created_at !== match.created_at
        || file.caption !== match.caption || !Array.isArray(file.location_ids)
        || Boolean(file.location_ids.length) !== match.has_location
        || !Array.isArray(matchedSites) || matchedSites.length !== (match.matching_locations?.length ?? 0)
        || new Set(matchedSites).size !== matchedSites.length
        || matchedSites.some(id => !file.location_ids?.includes(id))) {
        setError("The saved file changed or is no longer available. Refresh the results.");
        return;
      }
      const result = await readFileBody(file, signal,
        matchedSites.length || match.has_location === false ? matchedSites : undefined);
      if (signal.aborted) return;
      if (result) setVerified(result);
      else setError("File integrity check failed. This file cannot be opened.");
    }
    void load().catch(error => {
      if (!signal.aborted) setError(error?.response?.status === 404
        ? "The saved file changed or is no longer available. Refresh the results."
        : "Could not verify the saved file.");
    });
    return () => controller.abort();
  }, [match, attempt, setVerified]);
  if (verified) return <VerifiedFile {...verified} close={close} />;
  return <div className="flex flex-wrap items-center gap-2">
    {error ? <>
      <p role="alert">{error}</p>
      <Button type="button" onClick={() => { setError(""); setAttempt(value => value + 1); }}>Retry saved file</Button>
      <Button type="button" variant="ghost" onClick={refresh}>Refresh saved results</Button>
    </> : <p role="status">Verifying saved file…</p>}
    <Button type="button" variant="ghost" onClick={close}>{error ? "Dismiss" : "Stop download"}</Button>
  </div>;
}

export function CustomerFiles(props: Props) {
  const scope = useCustomerScope();
  const { activeCompany } = useAuth();
  const branch = activeCompany?.default_branch_id ?? activeCompany?.branches?.[0]?.id;
  return branch ? <BranchFiles key={JSON.stringify([scope, props.customerId, props.jobId, props.canReadJobs, props.canManage])} {...props} branch={branch} />
    : <p>Select a branch to access customer files.</p>;
}

function MoveFileLink({ file, source, sites, busy, move }: {
  file: CustomerFile; source: FileSite; sites: FileSite[]; busy: boolean;
  move: (destination: FileSite) => void;
}) {
  const [id, setId] = useState("");
  const targets = sites.filter(item => writable(item) && !file.location_ids?.includes(item.id));
  const destination = targets.find(item => item.id === id);
  if (!targets.length) return null;
  const label = `${file.filename} from ${siteName(source)}`;
  return <div className="flex w-full flex-wrap items-center gap-2">
    <select aria-label={`Move ${label} to`} disabled={busy}
      className="min-w-0 max-w-full rounded border border-stroke bg-surface p-2"
      value={destination?.id ?? ""} onChange={event => setId(event.target.value)}>
      <option value="">Move link to…</option>
      {targets.map(item => <option key={item.id} value={item.id}>{siteName(item)}</option>)}
    </select>
    {destination && <Button type="button" variant="outline" disabled={busy}
      aria-label={`Move ${label} to ${siteName(destination)}`} onClick={() => move(destination)}>Move link</Button>}
  </div>;
}

function BranchFiles({ onActivity, customerId, jobId, canReadJobs, canManage, branch, sites: knownSites = [], initialSite, initialFile, initialArchived, siteRouteKey, requireKnownSite }: Props & { branch: string }) {
  const url = `/api/v1/customers/${encodeURIComponent(customerId)}/files`;
  const client = useContext(QueryClientContext);
  const [jobMode, setJobMode] = useState("customer");
  const linkedJob = jobMode === "customer" ? undefined : jobId;
  const jobOnly = jobMode === "linked";
  // A route ID cannot select the unlinked-files option.
  const startingLocation = initialSite === "without-location" ? ":missing" : initialSite ?? "";
  const [locationFilter, setLocationFilter] = useState(startingLocation);
  const withoutLocation = locationFilter === "without-location";
  const site = withoutLocation ? "" : locationFilter;
  const openArchived = Boolean(canManage && (initialFile || initialSite) && initialArchived);
  const [routeKey, setRouteKey] = useState(siteRouteKey);
  const [routeArchived, setRouteArchived] = useState(openArchived);
  const [archived, setArchived] = useState(openArchived);
  const [confirmFile, setConfirmFile] = useState<string>();
  const [exactSelection, setExactSelection] = useState<{ id?: string; digest?: string }>({ id: initialFile });
  const { id: exactFile, digest: expectedDigest } = exactSelection;
  const [routeFile, setRouteFile] = useState(initialFile);
  const target = useRef<HTMLHeadingElement>(null);
  const [routeSite, setRouteSite] = useState(initialSite);
  // A work summary can outlive the service location's active status.
  const [inactive, setInactive] = useState<string[]>([]);
  const sites = knownSites.map(item => inactive.includes(item.id) ? { ...item, active: false } : item);
  const selected = sites.find(item => item.id === site);
  const siteLabels = new Map(sites.map(item => [item.id, siteName(item)]));
  const missingSite = Boolean(site && !selected && (siteRouteKey !== undefined || requireKnownSite));
  const canUpload = !site || (selected && writable(selected));
  const [input, setInput] = useState("");
  const [filename, setFilename] = useState("");
  const [category, setCategory] = useState("");
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [listing, setResult] = useState<Page>();
  const withheldOnly = Boolean(listing?.withheld && !listing.items.length);
  const result = withheldOnly ? undefined : listing;
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [editor, setEditor] = useState<CaptionEditor>();
  const [uploads, setUploads] = useState<UploadResult[]>([]);
  const pending = uploads.flatMap(item => item.retry && !item.repair && !item.archivedId ? [item.retry] : []);
  const [message, setMessage] = useState("");
  const [open, setOpen] = useVerifiedFile();
  const operation = useRef<{ controller: AbortController; stop: () => void } | null>(null);
  const picker = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!exactFile && siteRouteKey === undefined) return;
    target.current?.focus();
    target.current?.scrollIntoView?.({ block: "center" });
  }, [exactFile, siteRouteKey]);
  useLayoutEffect(() => () => { operation.current?.controller.abort(); }, []);
  useEffect(() => {
    if (missingSite) return;
    const controller = new AbortController();
    const { signal } = controller;
    void apiClient.get<Page>(url, { params: { ...(linkedJob && { job_id: linkedJob, job_only: jobOnly }), ...(archived ? { archived_only: true } : {}), branch_id: branch, page, file_id: exactFile, location_id: site || undefined, without_location: withoutLocation || undefined, filename: filename || undefined, category: category || undefined }, signal }).then(({ data }) => {
      if (signal.aborted) return;
      if (!Array.isArray(data?.items) || typeof data.has_more !== "boolean" || !validFileCounts(data)) {
        throw new Error("Unexpected file page");
      }
      // A different owner invalidates this mutable workspace. A malformed
      // entry without an owner cannot independently authorize any action.
      if (data.items.some(file => (file?.customer_id != null && file.customer_id !== customerId)
        || (file?.branch_id != null && file.branch_id !== branch))) {
        setEditor(undefined);
        setUploads([]);
        throw new Error("File ownership mismatch");
      }
      if (linkedJob && (data.job_id !== linkedJob || data.job_only !== jobOnly)) {
        throw new Error("File job unavailable");
      }
      if (exactFile && (data.has_more || data.items.length + (data.withheld ?? 0) > 1
        || data.items.some(item => item?.id !== exactFile || (expectedDigest && item.sha256 !== expectedDigest)))) {
        setMessage("The selected file could not be verified. Refresh files before continuing.");
        throw new Error("File identity unavailable");
      }
      if ((data.location_id !== undefined || data.location_active !== undefined) &&
        (!site || data.location_id !== site || typeof data.location_active !== "boolean")) {
        throw new Error("Unexpected service location");
      }
      const checked = searchRows(data.items, file =>
        file.customer_id === customerId && file.branch_id === branch && validFile(file)
        && (!linkedJob || (!jobOnly && file.linked_job_id === undefined) || file.linked_job_id === linkedJob)
        && (archived ? file.archived === true : file.archived === undefined || file.archived === false)
        && (!withoutLocation || file.location_ids?.length === 0)
        && (!site || file.location_ids?.includes(site) === true)
        && (!category || (category === "documents") === (file.media_type === "application/pdf")));
      if (site && typeof data.location_active === "boolean") {
        setInactive(ids => data.location_active ? ids.filter(id => id !== site) : [...new Set([...ids, site])]);
      }
      setResult({ ...data, items: checked.items, withheld: checked.withheld + (data.withheld ?? 0) });
    }).catch(error => {
      if (signal.aborted) return;
      if (linkedJob && error?.response?.status === 404) {
        // A missing job and a missing site can both return 404. Recheck the
        // customer before displaying pending uploads or marking a site inactive.
        setJobMode("customer");
        setLocationFilter("");
        setResult(undefined);
        setPage(1);
        setMessage("Job file view unavailable. Checking customer files.");
        return;
      }
      if (site && (requireKnownSite || siteRouteKey !== undefined) && error?.response?.status === 404) {
        setResult(undefined);
        setFailed(true);
        setMessage("This file location is unavailable. Choose another location or refresh the customer.");
        return;
      }
      if (site && error?.response?.status === 404) {
        // Keep retry destinations private until the customer-level read succeeds.
        setInactive(ids => [...new Set([...ids, site])]);
        setResult(undefined);
        setLocationFilter("");
        setPage(1);
        setMessage("File location unavailable. Checking all customer files.");
        return;
      }
      if ([401, 403, 404].includes(error?.response?.status)) {
        setEditor(undefined);
        setUploads([]);
      }
      setFailed(true);
    });
    return () => controller.abort();
  }, [url, customerId, branch, page, filename, category, site, withoutLocation, exactFile, expectedDigest, archived, revision, linkedJob, jobOnly, missingSite, siteRouteKey, requireKnownSite]);

  function loadFiles(nextPage = page, nextFilename = filename, notice = "") {
    setConfirmFile(undefined);
    setPage(nextPage);
    setFilename(nextFilename);
    setMessage(notice);
    setFailed(false);
    setResult(undefined);
    setOpen(undefined);
    setRevision(n => n + 1);
  }

  // A new location deep link can reuse the same mounted customer. Keep pending
  // uploads bound to their original sites and reset only the visible list.
  if ((routeSite !== initialSite || routeFile !== initialFile || routeArchived !== openArchived || routeKey !== siteRouteKey) && !busy) {
    setEditor(undefined);
    setRouteKey(siteRouteKey);
    setRouteArchived(openArchived);
    setArchived(openArchived);
    setJobMode("customer");
    setRouteFile(initialFile);
    setExactSelection({ id: initialFile });
    setCategory("");
    setInput("");
    setRouteSite(initialSite);
    setLocationFilter(startingLocation);
    loadFiles(1, "");
  } else if (missingSite && (listing || open || editor)) {
    setEditor(undefined);
    loadFiles(1, "");
  }

  async function transfer(action: (signal: AbortSignal) => Promise<void>, options: { onStop?: () => void; downloadId?: string; locationChange?: boolean }) {
    if (operation.current) return;
    const controller = new AbortController();
    const refreshActivity = () => {
      if (!options.downloadId) void client?.invalidateQueries({ queryKey: ["customer-timeline", customerId] });
    };
    operation.current = {
      controller,
      stop: () => {
        controller.abort();
        operation.current = null;
        setBusy(false);
        refreshActivity();
        if (options.onStop) options.onStop();
        else setMessage("Download stopped.");
      },
    };
    setBusy(true);
    setOpen(undefined);
    setMessage("");
    try {
      await action(controller.signal);
    } catch (error) {
      if (controller.signal.aborted) return;
      const status = (error as { response?: { status: number } })?.response?.status;
      if (options.locationChange && status !== 401 && status !== 403) {
        // A site can disappear independently of the customer's access.
        if (status === 404 && !requireKnownSite) setLocationFilter("");
        loadFiles(status === 404 ? 1 : page, filename, status === 409
          ? "The file location changed. Check its current links before trying again."
          : "Location change unconfirmed. Check the refreshed file list.");
        return;
      }
      if (status === 404 && options.downloadId) {
        // The customer may have been archived or the file may be gone. Recheck
        // access before showing any receipts or allowing another transfer.
        setUploads(items => items.filter(item => item.saved?.id !== options.downloadId));
        loadFiles(page, filename, "That file is unavailable. Check the refreshed file list.");
        return;
      }
      if (status === 401 || status === 403 || status === 404) {
        setResult(undefined);
        setEditor(undefined);
        setUploads([]);
        setFailed(true);
      }
      setMessage(status === 415 ? "Check the file name and format. Choose a JPEG, PNG, WebP or PDF."
        : status === 409 ? "File integrity check failed. This file cannot be opened."
        : "Could not verify the transfer. Refresh files before retrying.");
    } finally {
      if (operation.current?.controller === controller) {
        refreshActivity();
        operation.current = null;
        setBusy(false);
      }
    }
  }

  function upload(selection: PendingFile[], previous = uploads.filter(item => item.retry || item.archivedId)) {
    if (!canManage || !result || !selection.length || operation.current) return;
    const outcomes = [...previous];
    const files = selection.filter(pending => {
      const { size } = pending.file;
      const name = pendingName(pending);
      if (pending.site && !sites.some(item => item.id === pending.site && writable(item))) {
        outcomes.push({ name, retry: pending, outcome: "Choose a different destination or refresh the original location." });
        return false;
      }
      if (size && size <= limit) return true;
      outcomes.push({ name, outcome: "Choose a non-empty JPEG, PNG, WebP or PDF up to 10 MiB." });
      return false;
    });
    setUploads([...outcomes]);
    if (!files.length) return;
    let savedCount = 0;
    let current = 0;
    void transfer(async signal => {
      for (const [index, pending] of files.entries()) {
        if (signal.aborted) return;
        const { file, site: destination } = pending;
        const targetJob = pending.skipJob ? undefined : pending.jobId;
        let hash: string | undefined;
        current = index;
        const name = pendingName(pending);
        setMessage(`Checking file ${index + 1} of ${files.length} · ${name}`);
        try {
          const buffer = await file.arrayBuffer();
          if (signal.aborted) return;
          const repair = proposeUploadName(name, buffer, pending.review);
          if (repair || pending.review || !validUploadName(name)) {
            outcomes.push(repair
              ? { name, repair, retry: pending, outcome: "Review the filename before uploading. The file contents will stay the same." }
              : { name, outcome: "Choose a non-empty JPEG, PNG, WebP or PDF up to 10 MiB." });
            setUploads([...outcomes]);
            continue;
          }
          hash = await digest(buffer);
          if (signal.aborted) return;
          const response = await apiClient.post<CustomerFile>(url, file, {
            params: { branch_id: branch, location_id: destination || undefined, ...(targetJob && { job_id: targetJob }) }, signal, timeout: 90000,
            headers: { "Content-Type": "application/octet-stream", "X-File-Name": encodeURIComponent(name), "X-Content-SHA256": hash },
          });
          if (signal.aborted) return;
          const saved = response.data;
          if (saved?.customer_id !== customerId || saved.branch_id !== branch) {
            setResult(undefined);
            setFailed(true);
            setEditor(undefined);
            setUploads([]);
            setMessage("Could not confirm the customer and branch. Uploads stopped. Refresh files before retrying.");
            return;
          }
          if (!validFile(saved) || saved.archived === true || saved.linked_job_id !== targetJob || (destination && !saved.location_ids?.includes(destination)) || saved.size_bytes !== file.size || saved.sha256 !== hash
            || (response.status === 201 && pending.uploadName && saved.filename !== name)
            || (response.status !== 200 && response.status !== 201)) throw new Error();
          const receipt = response.status === 201 ? `Saved ${saved.filename}.` : `Already saved as ${saved.filename}.`;
          const locationReceipt = destination ? ` Linked to ${siteLabels.get(destination) ?? "the original location"}.` : "";
          outcomes.push({ name, saved, savedSite: destination || undefined, outcome: receipt + locationReceipt + (targetJob ? " Linked to this job." : "") });
          savedCount++;
        } catch (error) {
          if (signal.aborted) return;
          const status = (error as { response?: { status: number } })?.response?.status;
          const detail = (error as { response?: { data?: { detail?: { code?: string; file_id?: string } } } }).response?.data?.detail;
          if (status === 404 && (destination || targetJob)) {
            if (destination && !targetJob) setInactive(ids => [...new Set([...ids, destination])]);
            // A retired site can reject a link. Recheck customer access before
            // showing receipts and keep unrelated pending selections intact.
            setUploads([...outcomes, ...files.slice(index).map((retry, offset) => ({
              name: pendingName(retry), retry, outcome: offset ? "Not sent." : targetJob
                ? "Check the original job and location before retrying." : "Check the original location before retrying.",
            }))]);
            setJobMode("customer");
            if (!requireKnownSite) setLocationFilter("");
            loadFiles(1, filename, "Upload destination unavailable. Checking customer files.");
            return;
          }
          if (status === 401 || status === 403 || status === 404) throw error;
          if (status === 415 || status === 413) {
            outcomes.push({ name, outcome: "Check the file name, size and format. Choose a JPEG, PNG, WebP or PDF up to 10 MiB." });
          } else if (status === 409 && hash && detail?.code === "FILE_ARCHIVED" && typeof detail.file_id === "string"
            && /^[a-zA-Z0-9_-]+$/.test(detail.file_id)) {
            outcomes.push({
              name, archivedId: detail.file_id, archivedDigest: hash,
              retry: destination || targetJob ? pending : undefined,
              outcome: destination || targetJob
                ? "Already archived. Restore the copy, then retry to add the requested links."
                : "Already archived. Restore the copy to use it again.",
            });
          } else if (status === 409) {
            outcomes.push({ name, outcome: "File integrity check failed. This file cannot be opened." });
          } else {
            outcomes.push({ name, outcome: "Could not verify the transfer.", retry: pending });
          }
        }
        setUploads([...outcomes]);
      }
      if (savedCount) loadFiles();
      else setMessage("");
    }, { onStop: () => {
      const remaining = files.slice(current).map((retry, index) => ({
        name: pendingName(retry), retry, outcome: index ? "Not sent." : "Stopped before confirmation.",
      }));
      setUploads([...outcomes, ...remaining]);
      loadFiles(page, filename, "Uploads stopped. Retry the remaining files to verify what was saved.");
    } });
  }

  function refreshReceipt(row: CustomerFile, removedJob?: string) {
    setUploads(items => items.map(item => item.saved?.id === row.id && item.saved.sha256 === row.sha256
      ? { ...item, saved: {
        ...item.saved, caption: row.caption, caption_version: row.caption_version,
        archive_version: row.archive_version ?? item.saved.archive_version,
        linked_job_id: removedJob === item.saved.linked_job_id ? undefined : item.saved.linked_job_id,
      } }
      : item));
  }

  function saveCaption(edit: CaptionEditor) {
    if (!canManage || !result || busy) return;
    const { file } = edit;
    const caption = edit.draft.trim();
    function sameFile(row: CustomerFile) {
      return row?.id === file.id && row.customer_id === customerId && row.branch_id === branch
        && row.sha256 === file.sha256 && hasCaptionMetadata(row) && validFile(row);
    }
    void transfer(async signal => {
      try {
        const { data } = await apiClient.put<CustomerFile>(url + "/" + encodeURIComponent(file.id) + "/caption",
          { caption, version: file.caption_version, sha256: file.sha256 }, { params: { branch_id: branch }, signal });
        if (signal.aborted) return;
        if (!sameFile(data) || data.caption !== caption || data.caption_version! <= file.caption_version!) {
          setMessage("Caption change unconfirmed. Check the file before retrying.");
          return;
        }
        refreshReceipt(data);
        setEditor(undefined);
        loadFiles(page, filename, caption ? "File caption saved." : "File caption cleared.");
      } catch (error) {
        if (signal.aborted) return;
        const status = (error as { response?: { status: number } })?.response?.status;
        if (status === 401 || status === 403 || status === 404) throw error;
        if (status !== 409) {
          setMessage("Caption change unconfirmed. Your draft is available to retry.");
          return;
        }
        // Read the exact file even if another edit removed it from the current search.
        const { data } = await apiClient.get<Page>(url, {
          params: { branch_id: branch, file_id: file.id, page: 1 }, signal,
        });
        if (signal.aborted) return;
        if (data.has_more !== false || data.items?.length !== 1 || !sameFile(data.items[0])
          || data.items[0].caption_version! <= file.caption_version!) {
          setEditor(undefined);
          loadFiles(page, filename, "Could not verify the current file. Review the refreshed list.");
          return;
        }
        const latest = data.items[0];
        refreshReceipt(latest);
        setEditor(latest.caption === caption ? undefined : { ...edit, file: latest, conflict: true });
        loadFiles(page, filename, latest.caption === caption ? "Caption already up to date." : "");
      }
    }, { onStop: () => loadFiles(page, filename, "Caption change interrupted. Check the current caption before retrying.") });
  }

  function changeJobLink(file: CustomerFile, targetJob = linkedJob, adding = !file.linked_job_id) {
    if (!targetJob || !canManage || archived || busy) return;
    const path = url + "/" + encodeURIComponent(file.id) + "/jobs/" + encodeURIComponent(targetJob);
    const unconfirmed = () => loadFiles(page, filename, "Job link change unconfirmed. Check the refreshed list.");
    void transfer(async signal => {
      const config = { params: { branch_id: branch }, signal };
      try {
        const { data } = adding ? await apiClient.put<CustomerFile>(path, undefined, config)
          : await apiClient.delete<CustomerFile>(path, config);
        if (signal.aborted) return;
        if (data?.id !== file.id || data.customer_id !== customerId || data.branch_id !== branch
          || data.sha256 !== file.sha256 || data.linked_job_id !== (adding ? targetJob : undefined)) {
          unconfirmed();
          return;
        }
        refreshReceipt(data, adding ? undefined : targetJob);
        loadFiles(jobOnly && result?.items.length === 1 ? 1 : page, filename,
          adding ? "File linked to the job." : "Job link removed. The customer file and its location links are unchanged.");
      } catch (error) {
        if (signal.aborted) return;
        if ([401, 403].includes((error as { response?: { status: number } })?.response?.status ?? 0)) throw error;
        unconfirmed();
      }
    }, { onStop: unconfirmed });
  }

  function changeSite(file: CustomerFile, location: FileSite, add: boolean, from?: FileSite) {
    if (!canManage || busy || !result || (add && !writable(location))) return;
    void transfer(async signal => {
      const path = `${url}/${encodeURIComponent(file.id)}/locations/${encodeURIComponent(from?.id ?? location.id)}`;
      const config = { params: { branch_id: branch }, signal };
      const { data } = from
        ? await apiClient.put<CustomerFile>(path + "/move", { destination_id: location.id }, config)
        : add ? await apiClient.put<CustomerFile>(path, null, config)
        : await apiClient.delete<CustomerFile>(path, config);
      if (signal.aborted) return;
      if (data?.customer_id !== customerId || data.branch_id !== branch || data.id !== file.id
        || data.sha256 !== file.sha256 || !validFile(data) || data.location_ids?.includes(location.id) !== add
        || (from && data.location_ids?.includes(from.id))) {
        loadFiles(page, filename, "Location change unconfirmed. Check the refreshed file list.");
        return;
      }
      refreshReceipt(data);
      if (from || !add) {
        setUploads(items => items.filter(item => item.saved?.id !== file.id || item.savedSite !== (from || location.id)));
      }
      if (exactFile === file.id && site) {
        if (from?.id === site) setLocationFilter(location.id);
        else if (!add && location.id === site) setLocationFilter("");
      }
      loadFiles(page, filename, from ? `Moved ${file.filename} from ${siteName(from)} to ${siteName(location)}.`
        : add ? "File linked to the location." : "Location link removed. The customer file is still saved.");
    }, { locationChange: true, onStop: () => loadFiles(page, filename, "Location change interrupted. Check the refreshed file list.") });
  }

  function changeArchive(file: CustomerFile) {
    if (!canManage || busy || !result || confirmFile !== file.id || file.archived !== archived) return;
    const unconfirmed = () => loadFiles(page, filename, "File change unconfirmed. Check active and archived files before retrying.");
    void transfer(async signal => {
      try {
        const { data } = await apiClient.put<CustomerFile>(url + "/" + encodeURIComponent(file.id) + "/archive",
          { archived: !archived, version: file.archive_version, sha256: file.sha256 }, { params: { branch_id: branch }, signal });
        if (signal.aborted) return;
        if (data?.id !== file.id || data.customer_id !== customerId || data.branch_id !== branch || !validFile(data)
          || data.sha256 !== file.sha256 || data.archived !== !archived || !unchangedFileDetails(file, data)
          || !Number.isSafeInteger(data.archive_version) || data.archive_version! !== file.archive_version! + 1) {
          unconfirmed();
          return;
        }
        const resume = archived && uploads.some(item => item.archivedId === file.id && item.archivedDigest === file.sha256 && item.retry);
        setUploads(items => items.flatMap(item => {
          if (item.saved?.id === file.id) return [];
          if (item.archivedId !== file.id) return [item];
          if (!archived || !item.retry || item.archivedDigest !== file.sha256) return [];
          return [{ name: item.name, retry: item.retry, outcome: "Restored. Retry to confirm the requested links." }];
        }));
        if (archived && (resume || exactFile === file.id)) setArchived(false);
        if (exactFile) setExactSelection(archived ? { id: file.id, digest: file.sha256 } : {});
        loadFiles(1, filename, archived ? `Restored ${file.filename} to active files.` : `Archived ${file.filename}.`);
      } catch (error) {
        if (signal.aborted) return;
        const response = (error as { response?: { status: number; data?: { detail?: { code?: string } } } }).response;
        if (response?.status === 401 || response?.status === 403) throw error;
        if (response?.status === 409 && response.data?.detail?.code === "FILE_REVIEW_CHANGED") {
          loadFiles(page, filename, "The file changed before confirmation. Check its current visibility, caption and links before trying again.");
          return;
        }
        unconfirmed();
      }
    }, { onStop: unconfirmed });
  }

  function view(file: CustomerFile, locations?: string[]) {
    void transfer(async signal => {
      const verified = await readFileBody(file, signal, locations);
      if (signal.aborted) return;
      if (!verified) setMessage("File integrity check failed. This file cannot be opened.");
      else setOpen(verified);
    }, { downloadId: file.id });
  }

  return <Card className="p-ui-4 sm:p-ui-6">
    <section aria-label="Customer files">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 tabIndex={-1} ref={target} className="text-xl font-semibold">Photos &amp; attachments</h3>
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" disabled={busy} onClick={() => loadFiles()}>Refresh files</Button>
          {canManage && !exactFile && <Button type="button" variant="outline" disabled={busy || !!editor}
            onClick={() => {
              setArchived(!archived);
              setCategory("");
              setInput("");
              loadFiles(1, "");
            }}>{archived ? "Active files" : "Archived files"}</Button>}
          {!archived && !exactFile && canManage && canUpload && <>
            <input ref={picker} type="file" multiple hidden disabled={busy || !result} aria-label="Choose customer file" accept="image/jpeg,image/png,image/webp,application/pdf"
              onChange={event => { const files = Array.from(event.target.files ?? []); event.target.value = ""; upload(files.map(file => ({ file, jobId: linkedJob, site }))); }} />
            <Button type="button" disabled={busy || !result} onClick={() => picker.current?.click()}>Add photo or document</Button>
          </>}
        </div>
      </div>
      {archived ? <p className="mt-2 text-sm">Archived files are hidden from ordinary searches and downloads. Restore a file to make it available again with its caption, location links and job links.</p> :
      <p className="mt-2 text-sm text-content-muted">Files saved for this customer at this branch. {canManage && "Select one or more JPEG, PNG, WebP or PDF files up to 10 MiB each."}</p>}
      {!archived && !exactFile && canManage && canUpload && <details className="mt-2 text-sm">
        <summary className="cursor-pointer text-action-primary">File missing from the picker or named incorrectly?</summary>
        <p className="my-2">Choose files of any name to check on this device. Confirm each supported photo or PDF before uploading.</p>
        <input type="file" className="max-w-full" multiple disabled={busy || !result}
          aria-label="Choose files to check before upload" onChange={event => {
            const files = Array.from(event.target.files ?? []);
            event.target.value = "";
            upload(files.map(file => ({ file, jobId: linkedJob, site, review: true })));
          }} />
      </details>}
      {exactFile ? <div className="mt-3">
        <p>{archived ? "Selected archived file" : "Selected customer file"} · {exactFile.slice(0, 8)}</p>
        {selected && <p className="break-words">File location · {siteName(selected)}</p>}
        {site && <Button type="button" variant="outline" disabled={busy || !!editor}
          onClick={() => { setLocationFilter(""); loadFiles(1, ""); }}>
          Check this file across customer locations
        </Button>}
        {canManage && result?.items.length === 0 && <Button type="button" variant="outline" disabled={busy}
          onClick={() => { setArchived(!archived); loadFiles(1, ""); }}>
          {archived ? "Check active files for this file" : "Check archived files for this file"}
        </Button>}
        <Button type="button" disabled={busy} variant="outline" onClick={() => {
          setExactSelection({});
          loadFiles(1, "");
        }}>{site ? (archived ? "Show archived files at this location" : "Show files at this location")
          : archived ? "Show all archived files" : "Show all customer files"}</Button>
      </div> : <>
      {jobId && <div className="mt-3 space-y-1 text-sm">
        <label>Job file view
          <select value={jobMode} disabled={busy || !!editor} className="mt-1 block w-full rounded-lg border border-stroke bg-surface p-2"
            onChange={event => {
              setJobMode(event.target.value);
              setLocationFilter(event.target.value === "customer" ? initialSite ?? "" : "");
              setCategory("");
              setInput("");
              loadFiles(1, "");
            }}>
            <option value="customer">Customer files</option>
            <option value="linked">Only files linked to this job</option>
            {canManage && <option value="manage">Manage job links across customer files</option>}
          </select>
        </label>
        {!archived && canManage && <p>{linkedJob
          ? "Uploads here also link to this job. Customer file access stays the same."
          : "Choose a job view above to link files to this job."}</p>}
      </div>}
      {(sites.length > 0 || locationFilter) && <label className="mt-3 block text-sm">
        File location
        <select className="mt-1 block w-full rounded-lg border border-stroke bg-surface p-2"
          value={locationFilter} disabled={busy} onChange={event => {
            setLocationFilter(event.target.value);
            loadFiles(1, input.trim());
          }}>
          <option value="">{jobOnly ? "All locations and unlinked files" : "All customer files"}</option>
          <option value="without-location">No linked location</option>
          {site && !selected && <option value={site}>Location unavailable</option>}
          {sites.map(item => <option key={item.id} value={item.id}>
            {siteName(item)}{!writable(item) && " (inactive)"}
          </option>)}
        </select>
      </label>}
      {!archived && canManage && site && !selected && <p className="mt-2 text-sm">
        Location details unavailable. Choose All customer files to upload without a location link.
      </p>}
      {!archived && canManage && withoutLocation && <p className="mt-2 text-sm">
        Uploads here are saved to the customer. Use Manage links to assign a service location.
      </p>}
      {!archived && canManage && selected && <p className="mt-2 text-sm">
        {writable(selected) ? "New uploads will be linked to this location." : "This location is inactive. You can remove links but cannot add new ones."}
      </p>}
      <form className="my-3 flex flex-wrap gap-2" onSubmit={event => {
        event.preventDefault();
        if (busy) return;
        loadFiles(1, input.trim());
      }}>
        <Input aria-label="File name" placeholder="Filename, caption or file ID" maxLength={180}
          value={input} onChange={event => setInput(event.target.value)} />
        <select aria-label="File type" className="rounded-lg border border-stroke bg-surface px-3"
          disabled={busy} value={category} onChange={event => {
            setCategory(event.target.value);
            loadFiles(1, input.trim());
          }}>
          <option value="">All file types</option>
          <option value="photos">Photos</option>
          <option value="documents">PDF documents</option>
        </select>
        <Button type="submit" variant="outline" disabled={busy}>Search files</Button>
        {(filename || category) && <Button type="button" variant="ghost" disabled={busy} onClick={() => {
          setInput("");
          setCategory("");
          loadFiles(1, "");
        }}>Clear file search</Button>}
      </form></>}
      <p role="status" className="break-words">{message || (busy ? "Checking file…" : "")}</p>
      {busy && <Button type="button" variant="outline" onClick={() => operation.current?.stop()}>Stop transfer</Button>}
      {editor && result && canManage && <form aria-label="File caption editor"
        className="my-3 space-y-2 rounded border border-stroke p-3"
        onSubmit={event => {
          event.preventDefault();
          if (editor.draft.trim() !== editor.file.caption) saveCaption(editor);
        }}>
        <p className="break-all">{editor.file.filename} · {fileDetails(editor.file)}</p>
        {editor.conflict && <p role="alert" className="break-words">
          The caption changed while you were editing. Current caption · {editor.file.caption || "No caption"}
        </p>}
        <Input autoFocus aria-label="File caption" placeholder="Describe this file" value={editor.draft}
          disabled={busy} maxLength={500} onChange={event => setEditor({ ...editor, draft: event.target.value })} />
        <p className="text-sm">Visible to staff with access to this customer file. Leave blank to clear the caption.</p>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={busy || editor.draft.trim() === editor.file.caption}>
            {editor.conflict ? "Replace current caption" : editor.draft.trim() ? "Save caption" : "Clear caption"}
          </Button>
          <Button type="button" variant="ghost" disabled={busy} onClick={() => setEditor(undefined)}>Cancel caption edit</Button>
        </div>
      </form>}
      {open && <VerifiedFile {...open} close={() => setOpen(undefined)} />}
      {!archived && canManage && result && uploads.length > 0 && <section aria-label="Upload results" className="my-3 text-sm">
        <ul className="max-h-56 space-y-1 overflow-auto">
          {uploads.map(({ name, outcome, saved, savedSite, retry, repair, archivedId, archivedDigest }, index) => <li key={index} className="break-all">
            <bdi>{name} · </bdi><span>{outcome}</span>
            {archivedId && <Button type="button" variant="ghost" disabled={busy || !!editor}
              onClick={() => {
                setArchived(true);
                setJobMode("customer");
                setExactSelection({ id: archivedId, digest: archivedDigest });
                setLocationFilter("");
                setCategory("");
                setInput("");
                loadFiles(1, "");
              }}>Find archived copy</Button>}
            {saved && <span className="text-content-muted"> · {fileDetails(saved)}</span>}
            {saved && <Button type="button" variant="ghost" disabled={busy || !result}
              aria-label={`Open saved file ${saved.filename}`} onClick={() => view(saved, savedSite ? [savedSite] : undefined)}>Open saved file</Button>}
            {saved && hasCaptionMetadata(saved) && !result.items.some(row => row.id === saved.id) &&
              <Button type="button" variant="ghost" disabled={busy || !!editor}
                aria-label={"Caption saved file " + saved.filename}
                onClick={() => setEditor({ file: saved, draft: saved.caption ?? "" })}>
                {saved.caption ? "Edit caption" : "Add caption"}
              </Button>}
            {retry?.jobId && <label className="mt-1 block">
              <input type="checkbox" checked={!retry.skipJob} disabled={busy} aria-label={`Link ${name} to this job on retry`}
                onChange={event => {
                  const skipJob = !event.target.checked;
                  setUploads(uploads.map((item, i) => i === index ? { ...item, retry: { ...retry, skipJob } } : item));
                }} />
              {retry.skipJob ? " Retry without adding a job link. Existing links stay in place." : " Retry will link to this job"}
            </label>}
            {retry?.site && <span> · Retry location {siteLabels.get(retry.site) ?? "unavailable"}</span>}
            {retry && (retry.site || sites.some(writable)) && <label className="mt-1 block">
              Retry destination
              <select aria-label={`Retry destination for ${name}`} value={retry.site} disabled={busy}
                className="ml-2 max-w-full rounded border border-stroke bg-surface p-2"
                onChange={event => {
                  const destination = event.target.value;
                  setUploads(uploads.map((item, i) => i !== index ? item : {
                    ...item, retry: { ...retry, site: destination },
                    outcome: "Destination changed for the next attempt. Existing links will be kept.",
                  }));
                }}>
                <option value="">{retry.jobId && !retry.skipJob ? "No additional location" : "Customer only"}</option>
                {retry.site && !sites.some(item => item.id === retry.site && writable(item)) &&
                  <option disabled value={retry.site}>Original location unavailable</option>}
                {sites.filter(writable).map(item => <option key={item.id} value={item.id}>{siteName(item)}</option>)}
              </select>
            </label>}
            {retry && repair && <div className="my-2 space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <Input aria-label={`Upload name for ${name}`} disabled={busy} value={repair.stem}
                  onChange={event => {
                    const stem = event.target.value;
                    setUploads(uploads.map((item, i) => i === index ? { ...item, repair: { ...repair, stem } } : item));
                  }} />
                <span>{repair.extension}</span>
              </div>
              {!validUploadName(repair.stem + repair.extension) && <p role="alert">
                Use a printable name up to 180 characters including the extension. Avoid a leading dot, slashes and special punctuation.
              </p>}
              <Button type="button" variant="outline" disabled={busy || !validUploadName(repair.stem + repair.extension)}
                aria-label={`Upload ${name} as ${repair.stem}${repair.extension}`}
                onClick={() => upload([{ ...retry, review: false, uploadName: repair.stem + repair.extension }], uploads.filter((_, i) => i !== index))}>
                Upload with this name
              </Button>
            </div>}
            {retry && !repair && (archivedId || pending.length > 1) &&
              <Button type="button" variant="outline" disabled={busy}
                aria-label={`Retry only ${name}`}
                onClick={() => upload([retry], uploads.filter((_, i) => i !== index))}>{archivedId ? "Retry if already restored" : "Retry this file"}</Button>}
            {retry && <Button type="button" variant="ghost" disabled={busy}
              aria-label={`Remove ${name} from retries`} onClick={() => setUploads(uploads.filter((_, i) => i !== index))}>Remove from retries</Button>}
          </li>)}
        </ul>
        <div className="mt-2 flex flex-wrap gap-2">
          {pending.length > 0 && <Button type="button" variant="outline" disabled={busy || !result}
            onClick={() => upload(pending, uploads.filter(item => !item.retry || item.repair || item.archivedId))}>Retry unverified files</Button>}
          <Button type="button" variant="ghost" disabled={busy} onClick={() => setUploads([])}>Dismiss results</Button>
        </div>
      </section>}
      {missingSite ? <p role="alert">The selected file location is missing from this customer. Choose another location or All customer files.</p>
        : withheldOnly && listing ?
        <p role="alert">Could not load customer files on this page. {listing.withheld} withheld. Refresh files to try again.</p> : failed ? <p role="alert">Could not load customer files. Refresh files to try again.</p> : !result ? <p>Loading files…</p> :
        <>
          {!result.items.length && <p className="mt-3">{exactFile ? (site ? "The selected file is unavailable at this location." : "The selected file is unavailable for this customer.") : page > 1 ? "No more files." : category || locationFilter ? "No files match these filters." : filename ? "No files match this name." : jobOnly ? "No matching files linked to this job." : archived ? "No archived files." : "No files saved here yet."}</p>}
          {!!result.withheld && <p role="alert">Some file details could not be verified. {result.withheld} withheld. Refresh files to try again.</p>}
          {result.items.map(file => <div key={file.id} className="mt-3 border-t border-stroke pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0"><p className="break-all font-medium">{file.filename}</p>
                <p className="text-sm text-content-muted">{fileDetails(file)}</p></div>
              {onActivity && <Button type="button" variant="ghost" onClick={() => onActivity(file.id)}>View file activity</Button>}
              {!archived && <Button type="button" variant="outline" disabled={busy} onClick={() => view(file, site ? [site] : withoutLocation ? [] : undefined)}>
                {file.media_type === "application/pdf" ? "View PDF" : "View photo"}
              </Button>}
            </div>
            {linkedJob && <div className="flex flex-wrap items-center gap-2 text-sm">
              <span>{file.linked_job_id ? "Linked to this job" : "Not linked to this job"}</span>
              {canManage && !archived && <Button type="button" variant="outline" disabled={busy || !!editor}
                aria-label={file.linked_job_id ? "Unlink " + file.filename + " from this job" : "Link " + file.filename + " to this job"}
                onClick={() => changeJobLink(file)}>{file.linked_job_id ? "Remove job link" : "Link to this job"}</Button>}
            </div>}
            {hasCaptionMetadata(file) && file.caption && <p className="break-words">{file.caption}</p>}
            {!archived && canManage && hasCaptionMetadata(file) && <Button type="button" variant="ghost"
              aria-label={(file.caption ? "Edit caption for " : "Add caption for ") + file.filename}
              disabled={busy || !!editor} onClick={() => setEditor({ file, draft: file.caption ?? "" })}>
              {file.caption ? "Edit caption" : "Add caption"}
            </Button>}
            {canReadJobs && file.archived === archived && Number.isSafeInteger(file.archive_version) &&
              <FileJobLinks siteId={site || undefined} file={file} confirming={confirmFile === file.id} canManage={canManage} busy={busy || !!editor}
                change={(target, adding) => changeJobLink(file, target, adding)} />}
            {archived && uploads.some(item => item.archivedId === file.id && item.retry && item.archivedDigest === file.sha256) &&
              <p className="text-sm">Restoring keeps existing links. Retry the upload after restoring to confirm the requested job or location.</p>}
            {canManage && file.archived === archived && Number.isSafeInteger(file.archive_version) &&
              (confirmFile === file.id ? <div className="my-2 space-y-2 rounded border border-stroke p-3">
                <p className="break-words">{archived ? "Restore" : "Archive"} {file.filename}?
                  {archived ? " Staff with customer file access will be able to download it again." :
                    " This hides it from searches and downloads for every linked location and job. You can restore it later."}</p>
                <Button type="button" disabled={busy || !!editor} onClick={() => changeArchive(file)}>
                  {archived ? "Confirm restore" : "Confirm archive"}
                </Button>
                <Button type="button" variant="ghost" disabled={busy} onClick={() => setConfirmFile(undefined)}>Cancel</Button>
              </div> : <Button type="button" variant="ghost" disabled={busy || !!editor}
                aria-label={(archived ? "Restore " : "Archive ") + file.filename}
                onClick={() => setConfirmFile(file.id)}>{archived ? "Restore file" : "Archive file"}</Button>)}
            {file.location_ids && (sites.length > 0 || file.location_ids.length > 0) && (
              <details className="mt-2 text-sm">
                <summary className="cursor-pointer text-action-primary">
                  {file.location_ids.length ? `Linked locations (${file.location_ids.length})` : "No linked locations"}
                  {!archived && canManage && " · Manage links"}
                </summary>
                {file.location_ids.some(id => !sites.some(location => location.id === id)) &&
                  <p>Open the customer record for other linked locations.</p>}
                {sites.map(location => {
                  const linked = file.location_ids!.includes(location.id);
                  if (!linked && (archived || !canManage || !writable(location))) return null;
                  return <div key={location.id} className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    <span>{siteName(location)}{linked && " · Linked"}</span>
                    {!archived && canManage && <Button type="button" variant="outline" disabled={busy}
                      aria-label={`${linked ? "Unlink" : "Link"} ${file.filename} ${linked ? "from" : "to"} ${siteName(location)}`}
                      onClick={() => changeSite(file, location, !linked)}>{linked ? "Unlink location" : "Link location"}</Button>}
                    {!archived && linked && canManage && <MoveFileLink file={file} source={location} sites={sites}
                      busy={busy} move={destination => changeSite(file, destination, true, location)} />}
                  </div>;
                })}
              </details>
            )}
          </div>)}
        </>}
      {listing && (page > 1 || listing.has_more) &&
        <div className="mt-2 flex gap-3">
          {page > 1 && <Button type="button" variant="outline" disabled={busy} onClick={() => loadFiles(page - 1)}>Previous files</Button>}
          {listing.has_more && <Button type="button" variant="outline" disabled={busy} onClick={() => loadFiles(page + 1)}>More files</Button>}
        </div>}
    </section>
  </Card>;
}
