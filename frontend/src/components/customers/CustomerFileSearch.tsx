import { fileJobLookup } from "./fileJobLookup";
import { SearchWarning } from "./SearchWarning";
import { searchRows, validFileCounts } from "../../api/searchRows";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { apiClient } from "../../api/client";
import { useAuth, useHasPermission } from "../../auth";
import { customerFileJobPath, customerFilePath, customerLocationFilesPath } from "../../routing/paths";
import type { HcpCustomerSourceHistory } from "../../types/hcpSourceHistory";
import { Alert, Button, Card, Input, Spinner } from "../../ui";
import { NativeCustomerLink } from "./NativeCustomerLink";
import type { NativeBinding } from "./nativeCustomerTarget";
import { SavedFilePreview } from "./CustomerFiles";
import { JobLocationIdentity } from "./HistoricalSiteFilter";
import { ImportedServiceHistory } from "./ImportedServiceHistory";
import { RecoveredAttachment } from "./HcpHistoryDetails";
import { hasRecoveredMedia, validMediaDigest } from "./recoveredMedia";

type Attachment = HcpCustomerSourceHistory["jobs"][number]["attachments"][number];
type Match = { matching_locations?: string[]; id: string; customer_id: string; display_name: string; filename: string };
type Saved = Match & { matching_job_id?: string; matching_location_ids?: string[]; caption?: string; media_type?: string; has_location?: boolean; branch_id: string; customer_number: string; created_at: string; size_bytes: number };
type Imported = Match & NativeBinding & { source_location_id?: string | null; job_address?: string; job_id: string; job_number?: string | null; category?: Category; unavailable?: boolean; sha256?: string; verification_key?: string; attachment?: Attachment };
type Page<T> = { archived_only?: boolean; withheld?: number; customer_query?: string; items: T[]; has_more: boolean };
type Archive = Page<Imported> & { unavailable_count?: number; unavailable_only?: boolean; source_manifest_sha256: string; branch_id: string };
const categories = { "": "All file types", photos: "Photos", documents: "PDF documents", other: "Other imported files" };
type Category = keyof typeof categories;
type SiteMode = "all" | "exact" | "missing";
type SourceSite = { siteMode: SiteMode; siteId: string };
function siteParams({ siteMode, siteId }: SourceSite) {
  if (siteMode === "exact") return { location_id: siteId };
  if (siteMode === "missing") return { missing_location_id: true };
  return {};
}

export type FileSearchState = SourceSite & {
  unavailablePage?: number;
  customer: string; location: string; term: string; saved: number; imported: number; category: Category; withoutLocation: boolean; archivedOnly?: boolean; unavailableOnly: boolean;
};
type Props = {
  findJobs: (criteria: Pick<FileSearchState, "customer" | "location" | "siteMode" | "siteId">) => void;
  state: FileSearchState | null;
  change: (next: FileSearchState | null) => void;
  rosterKey: string;
  scope: string;
};

const archiveUrl = "/api/v1/migration/source-history/files/search";
const empty: FileSearchState = { customer: "", siteMode: "all", siteId: "", location: "", term: "", saved: 1, imported: 1, category: "", withoutLocation: false, unavailableOnly: false };

function valid(page: Page<Match>, customer: string) {
  return (page?.customer_query ?? "") === customer && Array.isArray(page?.items) && validFileCounts(page) && typeof page.has_more === "boolean";
}

function validFileMatch(item: Match, location: string) {
  return (!location || (Array.isArray(item.matching_locations)
      && item.matching_locations.length > 0 && item.matching_locations.every(label => typeof label === "string" && label.trim())))
      && [item.id, item.customer_id, item.display_name, item.filename]
      .every(value => typeof value === "string" && value.trim());
}

function matchesJob(term: string, id: string) {
  const lookup = fileJobLookup(term);
  return typeof id === "string" && (lookup?.job_number ? /^[a-zA-Z0-9_-]+$/.test(id) : lookup?.job_id === id);
}

function locationLinks(row: Saved) {
  const ids = row.matching_location_ids;
  if (!Array.isArray(ids) || ids.length !== row.matching_locations?.length
    || new Set(ids).size !== ids.length || !ids.every(id => typeof id === "string" && /^[a-zA-Z0-9_-]+$/.test(id)
      && id !== "without-location")) return [];
  return ids;
}

function SavedResults({ archivedOnly, items, location, rosterKey, refresh, term }: {
  archivedOnly: boolean; items: Saved[]; term: string; location: string; rosterKey: string; refresh: () => void;
}) {
  const [selected, select] = useState<string>();
  return <ul>{items.map(row => {
    const linkedSites = location ? locationLinks(row) : [];
    const selectedSite = linkedSites.length === 1 ? linkedSites[0] : undefined;
    return <li className="border-t border-stroke py-3" key={row.id}>
    <Link className="break-all font-medium text-action-primary underline" state={{ rosterKey }}
      to={customerFilePath(row.customer_id, row.id, archivedOnly, selectedSite)}>{row.filename} · {row.display_name} · {row.customer_number}</Link>
    {row.matching_job_id && <p><Link className="break-all text-sm text-action-primary underline" state={{ rosterKey }}
      to={customerFileJobPath(row.matching_job_id, row.customer_id, row.id, archivedOnly, selectedSite)}>Open linked job {term.toUpperCase()}</Link></p>}
    {row.caption && <p className="break-words text-sm">{row.caption}</p>}
    {location && row.matching_locations?.map((label, index) => (
      <p key={index} className="break-words text-sm">Linked location · {label}
        {linkedSites.length > 1 && <Link state={{ rosterKey }} className="ml-2 text-action-primary underline"
          to={customerFilePath(row.customer_id, row.id, archivedOnly, linkedSites[index])}
          aria-label={`Open ${row.filename} at ${label}`}>Open file here</Link>}
        {linkedSites[index] && <Link state={{ rosterKey }} className="ml-2 text-action-primary underline"
          to={customerLocationFilesPath(row.customer_id, linkedSites[index], archivedOnly)}
          aria-label={`View ${archivedOnly ? "archived " : ""}files at ${label}`}>View location files</Link>}
      </p>
    ))}
    <p className="text-sm text-content-muted">{new Date(row.created_at).toLocaleString()} · {Math.ceil(row.size_bytes / 1024)} KiB · File {row.id.slice(0, 8)}
      {row.has_location === false && " · No linked location"}</p>
    {archivedOnly ? <p className="text-sm">Open the file record to review and restore it.</p> : selected === row.id
      ? <SavedFilePreview key={JSON.stringify(row)} match={row} close={() => select(undefined)} refresh={refresh} />
      : <Button type="button" variant="outline" onClick={() => select(row.id)}
          aria-label={`Open saved file ${row.filename} for ${row.display_name} · ${row.id.slice(0, 8)}`}>
          Open saved file
        </Button>}
    </li>;
  })}</ul>;
}

function ImportedFile({ refresh, customer, match, pin, branch, term, scope, rosterKey, category, location, site }: {
  refresh: () => void;
  customer: string;
  site: SourceSite;
  location: string;
  category: Category;
  rosterKey: string;
  match: Imported; pin: string; branch: string; term: string; scope: string;
}) {
  const [showJob, setShowJob] = useState(false);
  const [requested, setRequested] = useState(false);
  const bound = !match.unavailable && validMediaDigest(match.verification_key) && validMediaDigest(match.sha256);
  const identity = JSON.stringify([scope, pin, match.verification_key, customer, site.siteMode, site.siteId, match.source_location_id, match.job_address, location, match.matching_locations, match.customer_id, match.job_id, match.id, match.sha256, match.filename, match.category, match.job_number]);
  const verify = useQuery({
    queryKey: ["verify-imported-file", identity, term, category],
    enabled: requested && bound,
    retry: false,
    gcTime: 0,
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.get<Archive>(archiveUrl, {
        params: { ...siteParams(site), customer_query: customer || undefined, filename: term || undefined, location: location || undefined, category: category || undefined, verify_id: match.id, verification_key: match.verification_key }, signal, timeout: 90000,
      });
      const row = data?.items?.[0];
      const file = row?.attachment;
      if ((data?.customer_query ?? "") !== customer || data?.branch_id !== branch || data.source_manifest_sha256 !== pin || data.items.length !== 1
        || row.verification_key !== match.verification_key || file?.verification_key !== match.verification_key
        || row.id !== match.id || row.job_id !== match.job_id || row.customer_id !== match.customer_id
        || (location && JSON.stringify(row.matching_locations) !== JSON.stringify(match.matching_locations))
        || row.source_location_id !== match.source_location_id || row.job_address !== match.job_address
        || row.category !== match.category || row.job_number !== match.job_number || row.sha256 !== match.sha256
        || row.filename !== match.filename || !file || file.source_id !== match.id
        || file.file_name !== match.filename || file.content_sha256 !== match.sha256 || !hasRecoveredMedia(file)) {
        throw new Error("File evidence changed");
      }
      return file;
    },
  });
  return <li className="space-y-2 border-t border-stroke py-3">
    <p className="break-all font-medium">{match.filename}</p>
    {(match.job_address || location) && <p className="break-words text-sm">Job address · {match.job_address || match.matching_locations?.[0]}</p>}
    {match.source_location_id !== undefined && <JobLocationIdentity id={match.source_location_id} />}
    <p className="break-words text-sm">{match.display_name} · Source customer {match.customer_id} · Job {match.job_number || match.job_id} · File {match.id}</p>
    <div className="flex flex-wrap items-center gap-3">
      <NativeCustomerLink match={match} rosterKey={rosterKey} />
      <Button type="button" variant="outline" aria-expanded={showJob} onClick={() => setShowJob(!showJob)}>
        {showJob ? "Close" : "View"} parent job
      </Button>
    </div>
    {showJob && <ImportedServiceHistory sourceId={match.customer_id} jobId={match.job_id} manifest={pin}
      jobSite={site.siteMode !== "all" || location ? match.source_location_id : undefined}
      fileTarget={{ id: match.id, filename: match.filename, unavailable: match.unavailable,
        verificationKey: match.verification_key, sha256: match.sha256, locationId: match.source_location_id }} />}
    {match.unavailable ? <p className="text-sm">File unavailable in the import. The original job is still accessible.</p>
      : !bound ? <Alert variant="warning" title="File verification details unavailable">
      <Button type="button" onClick={refresh}>Refresh imported results</Button>
    </Alert> : !requested ? <Button type="button" variant="outline" onClick={() => setRequested(true)}>Verify imported file</Button>
      : verify.isFetching ? <Spinner label="Verifying imported file" />
      : verify.isError || !verify.data ? <Alert variant="warning" title="Imported file could not be verified">
        Check the search results for changes.
        <Button type="button" onClick={() => void verify.refetch()}>Retry verification</Button>
        <Button type="button" variant="ghost" onClick={refresh}>Refresh imported results</Button>
      </Alert> : <RecoveredAttachment attachment={verify.data} scopeIdentity={identity} />}
  </li>;
}

function Paging({ page, more, change, label }: {
  page: number; more: boolean; change: (page: number) => void; label: string;
}) {
  if (page === 1 && !more) return null;
  return <div className="flex flex-wrap items-center gap-2">
    {page > 1 && <Button type="button" variant="outline" onClick={() => change(page - 1)}>Previous {label}</Button>}
    <span>Page {page}</span>
    {more && <Button type="button" variant="outline" onClick={() => change(page + 1)}>More {label}</Button>}
  </div>;
}

function useImportedFiles(filters: FileSearchState, scope: string, branch: string | undefined, enabled: boolean, pin?: string) {
  const { customer, term, location, imported, category, siteMode, siteId, unavailableOnly } = filters;
  return useQuery({
    queryKey: ["imported-file-directory", scope, branch, customer, term, location, imported, category, siteMode, siteId, unavailableOnly, pin],
    enabled,
    retry: false,
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.get<Archive>(archiveUrl, {
        params: { ...(unavailableOnly && { unavailable_only: true }), ...siteParams({ siteMode, siteId }), customer_query: customer || undefined, filename: term || undefined, location: location || undefined, category: category || undefined, page: imported }, signal,
      });
      if (!valid(data, customer) || data.branch_id !== branch || !validMediaDigest(data.source_manifest_sha256)
        || (pin && data.source_manifest_sha256 !== pin)
        || (data.unavailable_only ?? false) !== unavailableOnly
      ) throw new Error("Invalid imported file list");
      const checked = searchRows(data.items, row => validFileMatch(row, location) && !((row.unavailable ?? false) !== unavailableOnly
          || (unavailableOnly && (row.verification_key !== undefined || row.sha256 !== undefined || row.attachment !== undefined))
          || (location && row.matching_locations?.length !== 1)
          || (category && row.category !== category)
          || (row.job_address !== undefined && typeof row.job_address !== "string")
          || (location && row.job_address !== undefined && row.job_address !== row.matching_locations?.[0])
          || (row.source_location_id != null && (typeof row.source_location_id !== "string" || !row.source_location_id.trim()))
          || (siteMode === "exact" && row.source_location_id !== siteId)
          || (siteMode === "missing" && row.source_location_id !== null)
          || (row.job_number != null && typeof row.job_number !== "string")
          || typeof row.job_id !== "string" || !row.job_id.trim()));
      const unavailableCount = !unavailableOnly && Number.isSafeInteger(data.unavailable_count)
        && (data.unavailable_count ?? 0) > 0 ? data.unavailable_count : undefined;
      return { unavailableCount, items: checked.items, withheld: checked.withheld + (data.withheld ?? 0), has_more: data.has_more, source_manifest_sha256: data.source_manifest_sha256 };
    },
  });
}

function ImportedResults({ archive, state, scope, branch, rosterKey, page, onPage, supplemental }: {
  archive: ReturnType<typeof useImportedFiles>; state: FileSearchState; scope: string; branch: string;
  rosterKey: string; page: number; onPage: (next: number) => void; supplemental?: boolean;
}) {
  const { customer, term, location, category, siteMode, siteId } = state;
  return <>
    {archive.isFetching ? <Spinner label="Finding imported files" /> : archive.isError || !archive.data ?
      <Alert variant="warning" title={supplemental ? "Unavailable file list could not be loaded" : "Imported file search unavailable"}>
        <Button type="button" onClick={() => void archive.refetch()}>Retry imported file search</Button>
      </Alert> : <>
      <SearchWarning count={archive.data.withheld} empty={!archive.data.items.length} label="Imported file search" retry={() => void archive.refetch()} />
      {!archive.data.withheld && !archive.data.items.length && !archive.data.unavailableCount && <p>No matching imported declarations on this page.</p>}
      <ul>{archive.data.items.map(match => <ImportedFile refresh={() => void archive.refetch()} customer={customer} key={JSON.stringify([customer, term, location, category, siteMode, siteId, match, archive.data.source_manifest_sha256])}
        site={state} location={location} match={match} rosterKey={rosterKey} category={category} pin={archive.data.source_manifest_sha256} branch={branch} term={term} scope={scope} />)}</ul>
      <Paging page={page} label={supplemental ? "unavailable files" : "imported files"} more={archive.data.has_more} change={onPage} />
    </>}
  </>;
}

export function CustomerFileSearch({ state, change, rosterKey, scope, findJobs }: Props) {
  const { activeCompany } = useAuth();
  const branch = activeCompany?.default_branch_id ?? activeCompany?.branches?.[0]?.id;
  const canReadJobs = useHasPermission("COMPANY_JOB_READ");
  const canManage = useHasPermission("COMPANY_CUSTOMER_MANAGE");
  const canRead = useHasPermission("COMPANY_CUSTOMER_READ");
  const [customerInput, setCustomerInput] = useState(state?.customer ?? "");
  const [siteInput, setSiteInput] = useState(state?.location ?? "");
  const [input, setInput] = useState(state?.term ?? "");
  const [typeInput, setTypeInput] = useState<Category>(state?.category ?? "");
  const [archivedInput, setArchivedInput] = useState(canManage && !!state?.archivedOnly);
  const [unavailableInput, setUnavailableInput] = useState(state?.unavailableOnly ?? false);
  const [missingInput, setMissingInput] = useState(state?.withoutLocation ?? false);
  const [mode, setMode] = useState<SiteMode>(state?.siteMode ?? "all");
  const [idInput, setIdInput] = useState(state?.siteId ?? "");
  const { customer, term, location, saved, imported, category, withoutLocation, unavailableOnly, siteMode, siteId } = state ?? empty;
  const archivedOnly = state?.archivedOnly ?? false;
  const enabled = Boolean(canRead && branch && (archivedOnly ? canManage : customer || term || location || category || withoutLocation || unavailableOnly || siteMode !== "all"));
  const savedEnabled = enabled && !unavailableOnly && siteMode === "all" && category !== "other";
  const importedEnabled = enabled && canReadJobs && !archivedOnly && !withoutLocation;
  const exactId = mode === "exact" ? idInput.trim() : "";
  const canSearch = (mode !== "exact" || !!exactId)
    && Boolean((canManage && archivedInput) || unavailableInput || mode !== "all" || customerInput.trim() || input.trim() || siteInput.trim() || typeInput || missingInput)
    && [customerInput, siteInput].every(value => !value.trim() || !!value.replaceAll(",", "").trim());
  const native = useQuery({
    queryKey: ["customer-file-directory", scope, branch, customer, term, location, saved, category, withoutLocation, archivedOnly, canReadJobs],
    enabled: savedEnabled,
    refetchOnMount: "always",
    retry: false,
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.get<Page<Saved>>("/api/v1/customers/files/search", {
        params: {
          customer_query: customer || undefined, filename: term || undefined, location: location || undefined, branch_id: branch, page: saved,
          ...(archivedOnly && { archived_only: true }),
          category: category || undefined, without_location: withoutLocation || undefined,
        }, signal,
      });
      if (!valid(data, customer) || (data.archived_only ?? false) !== archivedOnly) throw new Error("Invalid branch file list");
      const checked = searchRows(data.items, row => validFileMatch(row, location) && !(row.branch_id !== branch
        || (row.matching_job_id !== undefined && (!canReadJobs || !matchesJob(term, row.matching_job_id)))
        || !/^[a-zA-Z0-9_-]+$/.test(row.id) || !/^[a-zA-Z0-9_-]+$/.test(row.customer_id)
        || (row.caption !== undefined && typeof row.caption !== "string")
        || (location && (row.has_location !== true || !locationLinks(row).length))
        || (withoutLocation && row.has_location !== false)
        || (category === "documents" && row.media_type !== "application/pdf")
        || (category === "photos" && !["image/png", "image/jpeg", "image/webp"].includes(row.media_type ?? ""))
        || typeof row.customer_number !== "string" || !Number.isSafeInteger(row.size_bytes) || row.size_bytes <= 0
        || typeof row.created_at !== "string" || !Number.isFinite(Date.parse(row.created_at))));
      return { items: checked.items, withheld: checked.withheld + (data.withheld ?? 0), has_more: data.has_more };
    },
  });
  const archive = useImportedFiles(state ?? empty, scope, branch, importedEnabled);
  const unavailablePage = state?.unavailablePage;
  const showUnavailable = !!unavailablePage && !!archive.data?.unavailableCount && !archive.isError && !archive.isFetching;
  const unavailable = useImportedFiles({ ...(state ?? empty), unavailableOnly: true, imported: unavailablePage ?? 1 },
    scope, branch, importedEnabled && showUnavailable, archive.data?.source_manifest_sha256);
  if (!canRead || !branch) return null;
  if (!state) return <Button type="button" variant="outline" onClick={() => change(empty)}>Find a customer file</Button>;
  return <Card className="space-y-3 p-ui-4">
    <h3 className="font-semibold">Find a customer file</h3>
    <p className="text-sm">Search by customer name, number, ID, phone, email, filename, saved caption, file ID, linked service address or location nickname. You can also browse by file type.
      {canReadJobs && " Enter a job ID or an exact job number such as JOB-000123 to find saved files linked to that job. Imported files use the address on the original job. You can enter a file ID or job number in the filename field."}</p>
    <form className="flex flex-wrap gap-2" onSubmit={event => {
      event.preventDefault();
      if (!canSearch) return;
      if (customerInput.trim() === customer && input.trim() === term && siteInput.trim() === location && typeInput === category && missingInput === withoutLocation && archivedInput === archivedOnly && unavailableInput === unavailableOnly && mode === siteMode && exactId === siteId) {
        if (savedEnabled && saved === 1) void native.refetch();
        if (importedEnabled && imported === 1) void archive.refetch();
      }
      change({ ...empty, customer: customerInput.trim(), siteMode: mode, siteId: exactId, location: siteInput.trim(), term: input.trim(), category: typeInput, withoutLocation: missingInput, archivedOnly: canManage && archivedInput, unavailableOnly: unavailableInput });
    }}>
      <Input placeholder="Customer name, phone, email or ID" aria-label="File customer" value={customerInput}
        maxLength={300} onChange={event => setCustomerInput(event.target.value)} />
      <Input placeholder="Filename, caption or ID" aria-label="Branch file name" value={input} maxLength={180} onChange={event => setInput(event.target.value)} />
      <Input placeholder="Service address, nickname or location ID" aria-label="File service location" disabled={missingInput}
        value={siteInput} maxLength={300} onChange={event => setSiteInput(event.target.value)} />
      <select aria-label="Branch file type" className="rounded border border-stroke bg-surface p-2"
        value={typeInput} onChange={event => {
          setTypeInput(event.target.value as Category);
          if (event.target.value === "other") setMissingInput(false);
        }}>
        {Object.entries(categories).map(([key, label]) => (key !== "other" || (canReadJobs && !archivedInput)) && <option key={key} value={key}>{label}</option>)}
      </select>
      {canManage && <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={archivedInput} onChange={event => {
          setArchivedInput(event.target.checked);
          if (event.target.checked) {
            setUnavailableInput(false);
            setMode("all");
            setIdInput("");
            if (typeInput === "other") setTypeInput("");
          }
        }} />
        Archived saved files only
      </label>}
      {canReadJobs && !archivedInput && <>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" disabled={missingInput} checked={unavailableInput} onChange={event => setUnavailableInput(event.target.checked)} />
          Unavailable imported files only
        </label>
        <select aria-label="Imported file location" disabled={missingInput} value={mode}
          className="rounded border border-stroke bg-surface p-2" onChange={event => setMode(event.target.value as SiteMode)}>
          <option value="all">Any location ID</option>
          <option value="exact">Imported only · Exact HCP location ID</option>
          <option value="missing">Imported only · No location ID in source</option>
        </select>
        {mode === "exact" && <Input aria-label="Exact HCP location ID" placeholder="Exact HCP location ID"
          value={idInput} maxLength={300} onChange={event => setIdInput(event.target.value)} />}
      </>}
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" disabled={unavailableInput || mode !== "all" || typeInput === "other" || !!siteInput.trim()} checked={missingInput} onChange={event => setMissingInput(event.target.checked)} />
        No linked location
      </label>
      <Button type="submit" disabled={!canSearch}>Find files</Button>
      <Button type="button" variant="ghost" onClick={() => { setCustomerInput(""); setInput(""); setMode("all"); setIdInput(""); setSiteInput(""); setMissingInput(false); setArchivedInput(false); setUnavailableInput(false); setTypeInput(""); change(null); }}>Close file search</Button>
    </form>
    {savedEnabled && <>
      <h4 className="break-all font-medium">{archivedOnly ? "Archived files on current customers" : "Saved customer files"}{customer && ` for “${customer}”`}{term && ` matching “${term}”`}{location && ` at “${location}”`}{category && ` · ${categories[category]}`}{withoutLocation && " · No linked location"}</h4>
      {native.isFetching ? <Spinner label="Finding saved files" /> : native.isError || !native.data ?
        <Alert variant="warning" title="Saved file search unavailable">
          <Button type="button" onClick={() => void native.refetch()}>Retry saved file search</Button>
        </Alert> : <>
        <SearchWarning count={native.data.withheld} empty={!native.data.items.length} label="Saved file search" retry={() => void native.refetch()} />
        {!native.data.withheld && !native.data.items.length && <p>No matching saved files on this page.</p>}
        <SavedResults archivedOnly={archivedOnly} term={term} items={native.data.items} rosterKey={rosterKey} location={location} refresh={() => void native.refetch()} />
        <Paging page={saved} label="saved files" more={native.data.has_more} change={next => change({ ...state, saved: next })} />
      </>}
    </>}
    {importedEnabled && <>
        <h4 className="break-all font-medium">{unavailableOnly ? "Unavailable imported files" : "Imported job files"}{customer && ` for “${customer}”`}{siteMode === "exact" && " · HCP location " + siteId}{siteMode === "missing" && " · No location ID in source"}{term && ` matching “${term}”`}{location && ` at “${location}”`}{category && ` · ${categories[category]}`}</h4>
        {unavailableOnly && <p className="text-sm">Includes files marked unavailable in the import with a confirmed parent job. This search does not check stored file contents.</p>}
        {archive.isError && !archive.isFetching && <div className="space-y-1">
          <p className="text-sm">Search imported jobs separately. This replaces the service search with the submitted customer and location filters. File names and types stay here.</p>
          <Button type="button" variant="outline" onClick={() => findJobs({ customer, location, siteMode, siteId })}>
            Find imported jobs
          </Button>
        </div>}
        <ImportedResults archive={archive} state={state} scope={scope} branch={branch} rosterKey={rosterKey}
          page={imported} onPage={next => change({ ...state, imported: next })} />
        {!archive.isError && !archive.isFetching && !!archive.data?.unavailableCount && <>
          <Button type="button" variant="outline" aria-expanded={showUnavailable}
            onClick={() => change({ ...state, unavailablePage: showUnavailable ? undefined : 1 })}>
            {showUnavailable ? "Hide" : "Show"} unavailable imported files ({archive.data.unavailableCount})
          </Button>
          {showUnavailable && <section className="space-y-2" aria-label="Matching unavailable imported files">
            <p className="text-sm">These files were marked unavailable in the import. You can still view their parent jobs.</p>
            <ImportedResults archive={unavailable} state={state} scope={scope} branch={branch} rosterKey={rosterKey}
              page={unavailablePage ?? 1} onPage={next => change({ ...state, unavailablePage: next })} supplemental />
          </section>}
        </>}
    </>}
  </Card>;
}
