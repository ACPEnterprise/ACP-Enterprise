import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { apiClient } from "../../api/client";
import { useAuth, useHasPermission } from "../../auth";
import { customerDetailPath } from "../../routing/paths";
import type { HcpCustomerSourceHistory } from "../../types/hcpSourceHistory";
import { Alert, Button, Card, Input, Spinner } from "../../ui";
import { NativeCustomerLink } from "./NativeCustomerLink";
import type { NativeBinding } from "./nativeCustomerTarget";
import { ImportedServiceHistory } from "./ImportedServiceHistory";
import { RecoveredAttachment } from "./HcpHistoryDetails";
import { hasRecoveredMedia } from "./recoveredMedia";

type Attachment = HcpCustomerSourceHistory["jobs"][number]["attachments"][number];
type Match = { matching_locations?: string[]; id: string; customer_id: string; display_name: string; filename: string };
type Saved = Match & { caption?: string; media_type?: string; has_location?: boolean; branch_id: string; customer_number: string; created_at: string; size_bytes: number };
type Imported = Match & NativeBinding & { job_id: string; job_number?: string | null; category?: Category; sha256: string; attachment?: Attachment };
type Page<T> = { items: T[]; has_more: boolean };
type Archive = Page<Imported> & { source_manifest_sha256: string; branch_id: string };
const categories = { "": "All file types", photos: "Photos", documents: "PDF documents", other: "Other imported files" };
type Category = keyof typeof categories;
export type FileSearchState = {
  location: string; term: string; saved: number; imported: number; category: Category; withoutLocation: boolean;
};
type Props = {
  state: FileSearchState | null;
  change: (next: FileSearchState | null) => void;
  rosterKey: string;
  scope: string;
};

const archiveUrl = "/api/v1/migration/source-history/files/search";
const empty: FileSearchState = { location: "", term: "", saved: 1, imported: 1, category: "", withoutLocation: false };

function valid(page: Page<Match>, location: string) {
  return Array.isArray(page?.items) && page.items.length <= 20 && typeof page.has_more === "boolean"
    && page.items.every(item => item && (!location || (Array.isArray(item.matching_locations)
      && item.matching_locations.length > 0 && item.matching_locations.every(label => typeof label === "string" && label.trim())))
      && [item.id, item.customer_id, item.display_name, item.filename]
      .every(value => typeof value === "string" && value.trim()));
}

function ImportedFile({ match, pin, branch, term, scope, rosterKey, category, location }: {
  location: string;
  category: Category;
  rosterKey: string;
  match: Imported; pin: string; branch: string; term: string; scope: string;
}) {
  const [showJob, setShowJob] = useState(false);
  const [requested, setRequested] = useState(false);
  const identity = JSON.stringify([scope, pin, location, match.matching_locations, match.customer_id, match.job_id, match.id, match.sha256, match.filename, match.category, match.job_number]);
  const verify = useQuery({
    queryKey: ["verify-imported-file", identity, term, category],
    enabled: requested,
    retry: false,
    gcTime: 0,
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.get<Archive>(archiveUrl, {
        params: { filename: term || undefined, location: location || undefined, category: category || undefined, verify_id: match.id }, signal, timeout: 90000,
      });
      const row = data?.items?.[0];
      const file = row?.attachment;
      if (data?.branch_id !== branch || data.source_manifest_sha256 !== pin || data.items.length !== 1
        || row.id !== match.id || row.job_id !== match.job_id || row.customer_id !== match.customer_id
        || (location && JSON.stringify(row.matching_locations) !== JSON.stringify(match.matching_locations))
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
    {location && <p className="break-words text-sm">Job address · {match.matching_locations?.[0]}</p>}
    <p className="break-words text-sm">{match.display_name} · Source customer {match.customer_id} · Job {match.job_number || match.job_id} · File {match.id}</p>
    <div className="flex flex-wrap items-center gap-3">
      <NativeCustomerLink match={match} rosterKey={rosterKey} />
      <Button type="button" variant="outline" aria-expanded={showJob} onClick={() => setShowJob(!showJob)}>
        {showJob ? "Close" : "View"} parent job
      </Button>
    </div>
    {showJob && <ImportedServiceHistory sourceId={match.customer_id} jobId={match.job_id} manifest={pin} />}
    {!requested ? <Button type="button" variant="outline" onClick={() => setRequested(true)}>Verify imported file</Button>
      : verify.isFetching ? <Spinner label="Verifying imported file" />
      : verify.isError || !verify.data ? <Alert variant="warning" title="Imported file could not be verified">
        Check the search results for changes.
        <Button type="button" onClick={() => void verify.refetch()}>Retry verification</Button>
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

export function CustomerFileSearch({ state, change, rosterKey, scope }: Props) {
  const { activeCompany } = useAuth();
  const branch = activeCompany?.default_branch_id ?? activeCompany?.branches?.[0]?.id;
  const canReadJobs = useHasPermission("COMPANY_JOB_READ");
  const canRead = useHasPermission("COMPANY_CUSTOMER_READ");
  const [siteInput, setSiteInput] = useState(state?.location ?? "");
  const [input, setInput] = useState(state?.term ?? "");
  const [typeInput, setTypeInput] = useState<Category>(state?.category ?? "");
  const [missingInput, setMissingInput] = useState(state?.withoutLocation ?? false);
  const { term, location, saved, imported, category, withoutLocation } = state ?? empty;
  const enabled = Boolean(canRead && branch && (term || location || category || withoutLocation));
  const savedEnabled = enabled && category !== "other";
  const importedEnabled = enabled && canReadJobs && !withoutLocation;
  const canSearch = Boolean(input.trim() || siteInput.trim() || typeInput || missingInput) && (!siteInput.trim() || !!siteInput.replaceAll(",", "").trim());
  const native = useQuery({
    queryKey: ["customer-file-directory", scope, branch, term, location, saved, category, withoutLocation],
    enabled: savedEnabled,
    refetchOnMount: "always",
    retry: false,
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.get<Page<Saved>>("/api/v1/customers/files/search", {
        params: {
          filename: term || undefined, location: location || undefined, branch_id: branch, page: saved,
          category: category || undefined, without_location: withoutLocation || undefined,
        }, signal,
      });
      if (!valid(data, location) || data.items.some(row => row.branch_id !== branch
        || !/^[a-zA-Z0-9_-]+$/.test(row.id) || !/^[a-zA-Z0-9_-]+$/.test(row.customer_id)
        || (row.caption !== undefined && typeof row.caption !== "string")
        || (location && row.has_location !== true)
        || (withoutLocation && row.has_location !== false)
        || (category === "documents" && row.media_type !== "application/pdf")
        || (category === "photos" && !["image/png", "image/jpeg", "image/webp"].includes(row.media_type ?? ""))
        || typeof row.customer_number !== "string" || !Number.isSafeInteger(row.size_bytes))) {
        throw new Error("Invalid branch file list");
      }
      return data;
    },
  });
  const archive = useQuery({
    queryKey: ["imported-file-directory", scope, branch, term, location, imported, category],
    enabled: importedEnabled,
    retry: false,
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.get<Archive>(archiveUrl, {
        params: { filename: term || undefined, location: location || undefined, category: category || undefined, page: imported }, signal,
      });
      if (!valid(data, location) || data.branch_id !== branch || !/^[a-f0-9]{64}$/.test(data.source_manifest_sha256)
        || data.items.some(row => (location && row.matching_locations?.length !== 1)
          || (category && row.category !== category)
          || (row.job_number != null && typeof row.job_number !== "string")
          || typeof row.job_id !== "string" || !row.job_id.trim() || !/^[a-f0-9]{64}$/.test(row.sha256))) {
        throw new Error("Invalid imported file list");
      }
      return data;
    },
  });
  if (!canRead || !branch) return null;
  if (!state) return <Button type="button" variant="outline" onClick={() => change(empty)}>Find a customer file</Button>;
  return <Card className="space-y-3 p-ui-4">
    <h3 className="font-semibold">Find a customer file</h3>
    <p className="text-sm">Search by filename, saved caption, file ID, linked service address or location nickname. You can also browse by file type.
      {canReadJobs && " Imported files use the address on the original job. You can enter a file ID or job number in the filename field."}</p>
    <form className="flex flex-wrap gap-2" onSubmit={event => {
      event.preventDefault();
      if (!canSearch) return;
      if (input.trim() === term && siteInput.trim() === location && typeInput === category && missingInput === withoutLocation) {
        if (savedEnabled && saved === 1) void native.refetch();
        if (importedEnabled && imported === 1) void archive.refetch();
      }
      change({ ...empty, location: siteInput.trim(), term: input.trim(), category: typeInput, withoutLocation: missingInput });
    }}>
      <Input placeholder="Filename, caption or ID" aria-label="Branch file name" value={input} maxLength={180} onChange={event => setInput(event.target.value)} />
      <Input placeholder="Service address or nickname" aria-label="File service location" disabled={missingInput}
        value={siteInput} maxLength={300} onChange={event => setSiteInput(event.target.value)} />
      <select aria-label="Branch file type" className="rounded border border-stroke bg-surface p-2"
        value={typeInput} onChange={event => {
          setTypeInput(event.target.value as Category);
          if (event.target.value === "other") setMissingInput(false);
        }}>
        {Object.entries(categories).map(([key, label]) => (key !== "other" || canReadJobs) && <option key={key} value={key}>{label}</option>)}
      </select>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" disabled={typeInput === "other" || !!siteInput.trim()} checked={missingInput} onChange={event => setMissingInput(event.target.checked)} />
        No linked location
      </label>
      <Button type="submit" disabled={!canSearch}>Find files</Button>
      <Button type="button" variant="ghost" onClick={() => { setInput(""); setSiteInput(""); setMissingInput(false); setTypeInput(""); change(null); }}>Close file search</Button>
    </form>
    {savedEnabled && <>
      <h4 className="break-all font-medium">Saved customer files{term && ` matching “${term}”`}{location && ` at “${location}”`}{category && ` · ${categories[category]}`}{withoutLocation && " · No linked location"}</h4>
      {native.isFetching ? <Spinner label="Finding saved files" /> : native.isError || !native.data ?
        <Alert variant="warning" title="Saved file search unavailable">
          <Button type="button" onClick={() => void native.refetch()}>Retry saved file search</Button>
        </Alert> : <>
        {!native.data.items.length && <p>No matching saved files on this page.</p>}
        <ul>{native.data.items.map(row => <li className="border-t border-stroke py-3" key={row.id}>
          <Link className="break-all font-medium text-action-primary underline" state={{ rosterKey }}
            to={customerDetailPath(row.customer_id) + "#file-" + row.id}>{row.filename} · {row.display_name} · {row.customer_number}</Link>
          {row.caption && <p className="break-words text-sm">{row.caption}</p>}
          {location && row.matching_locations?.map((label, index) => (
            <p key={index} className="break-words text-sm">Linked location · {label}</p>
          ))}
          <p className="text-sm text-content-muted">{new Date(row.created_at).toLocaleString()} · {Math.ceil(row.size_bytes / 1024)} KiB · File {row.id.slice(0, 8)}
            {row.has_location === false && " · No linked location"}</p>
        </li>)}</ul>
        <Paging page={saved} label="saved files" more={native.data.has_more} change={next => change({ ...state, saved: next })} />
      </>}
    </>}
    {importedEnabled && <>
        <h4 className="break-all font-medium">Imported job files{term && ` matching “${term}”`}{location && ` at “${location}”`}{category && ` · ${categories[category]}`}</h4>
        {archive.isFetching ? <Spinner label="Finding imported files" /> : archive.isError || !archive.data ?
          <Alert variant="warning" title="Imported file search unavailable">
            <Button type="button" onClick={() => void archive.refetch()}>Retry imported file search</Button>
          </Alert> : <>
          {!archive.data.items.length && <p>No matching imported declarations on this page.</p>}
          <ul>{archive.data.items.map(match => <ImportedFile key={JSON.stringify([term, location, category, match, archive.data.source_manifest_sha256])}
            location={location} match={match} rosterKey={rosterKey} category={category} pin={archive.data.source_manifest_sha256} branch={branch} term={term} scope={scope} />)}</ul>
          <Paging page={imported} label="imported files" more={archive.data.has_more} change={next => change({ ...state, imported: next })} />
        </>}
    </>}
  </Card>;
}
