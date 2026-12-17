import { useEffect, useRef, useState } from "react";

import { apiClient } from "../../api/client";
import { useAuth } from "../../auth";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { Button, Card, Input } from "../../ui";

type CustomerFile = {
  id: string;
  customer_id: string;
  branch_id: string;
  filename: string;
  media_type: string;
  size_bytes: number;
  created_at: string;
  sha256: string;
};
type UploadResult = {
  name: string;
  outcome: string;
  retry?: File;
  saved?: CustomerFile;
};
type Page = { items: CustomerFile[]; has_more: boolean };
type Props = { customerId: string; canManage: boolean };
const limit = 10 * 1024 * 1024;

function validFile(file: CustomerFile) {
  return typeof file.id === "string" && !!file.id && !file.id.includes("/") && !file.id.includes("\\") && !/^\.{1,2}$/.test(file.id)
    && typeof file.filename === "string" && !!file.filename.trim()
    && typeof file.media_type === "string" && /^(image\/(jpeg|png|webp)|application\/pdf)$/.test(file.media_type)
    && Number.isSafeInteger(file.size_bytes) && file.size_bytes > 0 && file.size_bytes <= limit
    && /^[a-f0-9]{64}$/.test(file.sha256);
}

function fileDetails(file: CustomerFile) {
  const date = new Date(file.created_at);
  const saved = Number.isFinite(date.getTime()) ? date.toLocaleString() : "Date unavailable";
  return `${saved} · ${Math.ceil(file.size_bytes / 1024)} KiB · File ${file.id.slice(0, 8)}`;
}

async function digest(file: Blob) {
  const hash = await globalThis.crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
}

export function CustomerFiles(props: Props) {
  const scope = useCustomerScope();
  const { activeCompany } = useAuth();
  const branch = activeCompany?.default_branch_id ?? activeCompany?.branches?.[0]?.id;
  return branch ? <BranchFiles key={JSON.stringify([scope, props.customerId, props.canManage])} {...props} branch={branch} />
    : <p>Select a branch to access customer files.</p>;
}

function BranchFiles({ customerId, canManage, branch }: Props & { branch: string }) {
  const url = `/api/v1/customers/${encodeURIComponent(customerId)}/files`;
  const [input, setInput] = useState("");
  const [filename, setFilename] = useState("");
  const [category, setCategory] = useState("");
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<Page>();
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [uploads, setUploads] = useState<UploadResult[]>([]);
  const [message, setMessage] = useState("");
  const [open, setOpen] = useState<{ url: string; file: CustomerFile }>();
  const [previewFailed, setPreviewFailed] = useState(false);
  const download = useRef<HTMLAnchorElement>(null);
  const operation = useRef<{ controller: AbortController; stop: () => void } | null>(null);
  const picker = useRef<HTMLInputElement>(null);

  useEffect(() => () => { operation.current?.controller.abort(); }, []);
  useEffect(() => {
    if (!open) return;
    download.current?.focus();
    return () => URL.revokeObjectURL(open.url);
  }, [open]);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    void apiClient.get<Page>(url, { params: { branch_id: branch, page, filename: filename || undefined, category: category || undefined }, signal }).then(({ data }) => {
      if (signal.aborted) return;
      if (!Array.isArray(data?.items) || typeof data.has_more !== "boolean" || !data.items.every(file => file?.customer_id === customerId && file.branch_id === branch)) {
        setUploads([]);
        throw new Error();
      }
      if (category && data.items.some(file => validFile(file) &&
        (category === "documents") !== (file.media_type === "application/pdf"))) {
        throw new Error("File category unavailable");
      }
      setResult(data);
    }).catch(error => {
      if (signal.aborted) return;
      if ([401, 403, 404].includes(error?.response?.status)) setUploads([]);
      setFailed(true);
    });
    return () => controller.abort();
  }, [url, customerId, branch, page, filename, category, revision]);

  function loadFiles(nextPage = page, nextFilename = filename, notice = "") {
    setPage(nextPage);
    setFilename(nextFilename);
    setMessage(notice);
    setFailed(false);
    setResult(undefined);
    setOpen(undefined);
    setRevision(n => n + 1);
  }

  async function transfer(action: (signal: AbortSignal) => Promise<void>, options: { onStop?: () => void; downloadId?: string }) {
    if (operation.current) return;
    const controller = new AbortController();
    operation.current = {
      controller,
      stop: () => {
        controller.abort();
        operation.current = null;
        setBusy(false);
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
      if (status === 404 && options.downloadId) {
        // The customer may have been archived or the file may be gone. Recheck
        // access before showing any receipts or allowing another transfer.
        setUploads(items => items.filter(item => item.saved?.id !== options.downloadId));
        loadFiles(page, filename, "That file is unavailable. Check the refreshed file list.");
        return;
      }
      if (status === 401 || status === 403 || status === 404) {
        setResult(undefined);
        setUploads([]);
        setFailed(true);
      }
      setMessage(status === 415 ? "Check the file name and format. Choose a JPEG, PNG, WebP or PDF."
        : status === 409 ? "File integrity check failed. This file cannot be opened."
        : "Could not verify the transfer. Refresh files before retrying.");
    } finally {
      if (operation.current?.controller === controller) {
        operation.current = null;
        setBusy(false);
      }
    }
  }

  function upload(selection: File[], previous = uploads.filter(item => item.retry)) {
    if (!canManage || !result || !selection.length || operation.current) return;
    const outcomes = [...previous];
    const files = selection.filter(({ name, size }) => {
      if (size && size <= limit && /\.(png|jpe?g|webp|pdf)$/i.test(name)) return true;
      outcomes.push({ name, outcome: "Choose a non-empty JPEG, PNG, WebP or PDF up to 10 MiB." });
      return false;
    });
    setUploads([...outcomes]);
    if (!files.length) return;
    let savedCount = 0;
    let current = 0;
    void transfer(async signal => {
      for (const [index, file] of files.entries()) {
        if (signal.aborted) return;
        current = index;
        setMessage(`Checking file ${index + 1} of ${files.length} · ${file.name}`);
        const name = file.name;
        try {
          const hash = await digest(file);
          if (signal.aborted) return;
          const response = await apiClient.post<CustomerFile>(url, file, {
            params: { branch_id: branch }, signal, timeout: 90000,
            headers: { "Content-Type": "application/octet-stream", "X-File-Name": encodeURIComponent(name), "X-Content-SHA256": hash },
          });
          if (signal.aborted) return;
          const saved = response.data;
          if (saved?.customer_id !== customerId || saved.branch_id !== branch) {
            setResult(undefined);
            setFailed(true);
            setUploads([]);
            setMessage("Could not confirm the customer and branch. Uploads stopped. Refresh files before retrying.");
            return;
          }
          if (!validFile(saved) || saved.size_bytes !== file.size || saved.sha256 !== hash
            || (response.status !== 200 && response.status !== 201)) throw new Error();
          outcomes.push({ name, saved, outcome: response.status === 201 ? `Saved ${saved.filename}.` : `Already saved as ${saved.filename}.` });
          savedCount++;
        } catch (error) {
          if (signal.aborted) return;
          const status = (error as { response?: { status: number } })?.response?.status;
          if (status === 401 || status === 403 || status === 404) throw error;
          if (status === 415 || status === 413) {
            outcomes.push({ name, outcome: "Check the file name, size and format. Choose a JPEG, PNG, WebP or PDF up to 10 MiB." });
          } else if (status === 409) {
            outcomes.push({ name, outcome: "File integrity check failed. This file cannot be opened." });
          } else {
            outcomes.push({ name, outcome: "Could not verify the transfer.", retry: file });
          }
        }
        setUploads([...outcomes]);
      }
      if (savedCount) loadFiles();
      else setMessage("");
    }, { onStop: () => {
      const remaining = files.slice(current).map((retry, index) => ({
        name: retry.name, retry, outcome: index ? "Not sent." : "Stopped before confirmation.",
      }));
      setUploads([...outcomes, ...remaining]);
      loadFiles(page, filename, "Uploads stopped. Retry the remaining files to verify what was saved.");
    } });
  }

  function view(file: CustomerFile) {
    void transfer(async signal => {
      const { data } = await apiClient.get<Blob>(`${url}/${encodeURIComponent(file.id)}`, {
        params: { branch_id: branch }, responseType: "blob", signal, timeout: 90000,
      });
      if (data.size > limit || data.size !== file.size_bytes || await digest(data) !== file.sha256) {
        if (!signal.aborted) setMessage("File integrity check failed. This file cannot be opened.");
        return;
      }
      if (signal.aborted) return;
      // The server checks the stored format on every download. Use the
      // allowlisted metadata only after verifying the complete byte stream.
      const type = file.media_type;
      setPreviewFailed(false);
      setOpen({ file, url: URL.createObjectURL(new Blob([data], { type })) });
    }, { downloadId: file.id });
  }

  return <Card className="p-ui-4 sm:p-ui-6">
    <section aria-label="Customer files">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xl font-semibold">Photos &amp; attachments</h3>
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" disabled={busy} onClick={() => loadFiles()}>Refresh files</Button>
          {canManage && <>
            <input ref={picker} type="file" multiple hidden disabled={busy || !result} aria-label="Choose customer file" accept="image/jpeg,image/png,image/webp,application/pdf"
              onChange={event => { const files = Array.from(event.target.files ?? []); event.target.value = ""; upload(files); }} />
            <Button type="button" disabled={busy || !result} onClick={() => picker.current?.click()}>Add photo or document</Button>
          </>}
        </div>
      </div>
      <p className="mt-2 text-sm text-content-muted">Files saved for this customer at this branch. {canManage && "Select one or more JPEG, PNG, WebP or PDF files up to 10 MiB each."}</p>
      <form className="my-3 flex flex-wrap gap-2" onSubmit={event => {
        event.preventDefault();
        if (busy) return;
        loadFiles(1, input.trim());
      }}>
        <Input aria-label="File name" placeholder="Search by file name" maxLength={180}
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
      </form>
      <p role="status" className="break-words">{message || (busy ? "Checking file…" : "")}</p>
      {busy && <Button type="button" variant="outline" onClick={() => operation.current?.stop()}>Stop transfer</Button>}
      {open && <section aria-label="Verified file" className="mt-3 rounded-lg border border-stroke p-3">
        <div className="flex flex-wrap items-center gap-3">
          <strong className="break-all">{open.file.filename}</strong>
          <span className="text-sm text-content-muted">{fileDetails(open.file)}</span>
          {!previewFailed && <a className="text-action-primary underline" href={open.url} target="_blank" rel="noopener noreferrer">
            {open.file.media_type === "application/pdf" ? "Open PDF in new tab" : "Open full photo in new tab"}
          </a>}
          <a ref={download} className="text-action-primary underline" href={open.url} download={open.file.filename}>Download</a>
          <Button type="button" variant="ghost" onClick={() => setOpen(undefined)}>Close</Button>
        </div>
        {previewFailed ? <p role="status">Photo preview unavailable. You can still download the verified file.</p> :
          open.file.media_type.startsWith("image/") && <img onError={() => setPreviewFailed(true)} src={open.url} alt={open.file.filename} className="mt-3 max-h-96 max-w-full object-contain" />}
      </section>}
      {canManage && result && uploads.length > 0 && <section aria-label="Upload results" className="my-3 text-sm">
        <ul className="max-h-56 space-y-1 overflow-auto">
          {uploads.map(({ name, outcome, saved, retry }, index) => <li key={index} className="break-all">
            <span>{name} · </span><span>{outcome}</span>
            {saved && <span className="text-content-muted"> · {fileDetails(saved)}</span>}
            {saved && <Button type="button" variant="ghost" disabled={busy || !result}
              aria-label={`Open saved file ${saved.filename}`} onClick={() => view(saved)}>Open saved file</Button>}
            {retry && <Button type="button" variant="ghost" disabled={busy}
              aria-label={`Remove ${name} from retries`} onClick={() => setUploads(uploads.filter((_, i) => i !== index))}>Remove from retries</Button>}
          </li>)}
        </ul>
        <div className="mt-2 flex flex-wrap gap-2">
          {uploads.some(item => item.retry) && <Button type="button" variant="outline" disabled={busy || !result}
            onClick={() => upload(uploads.flatMap(item => item.retry ? [item.retry] : []), uploads.filter(item => !item.retry))}>Retry unverified files</Button>}
          <Button type="button" variant="ghost" disabled={busy} onClick={() => setUploads([])}>Dismiss results</Button>
        </div>
      </section>}
      {failed ? <p role="alert">Could not load customer files. Refresh files to try again.</p> : !result ? <p>Loading files…</p> :
        <>
          {!result.items.length && <p className="mt-3">{page > 1 ? "No more files." : category ? "No files match these filters." : filename ? "No files match this name." : "No files saved here yet."}</p>}
          {result.items.some(file => !validFile(file)) && <p role="alert">Some file details could not be verified. Refresh files to try again.</p>}
          {result.items.filter(validFile).map(file => <div key={file.id} className="mt-3 border-t border-stroke pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0"><p className="break-all font-medium">{file.filename}</p>
                <p className="text-sm text-content-muted">{fileDetails(file)}</p></div>
              <Button type="button" variant="outline" disabled={busy} onClick={() => view(file)}>
                {file.media_type === "application/pdf" ? "View PDF" : "View photo"}
              </Button>
            </div>
          </div>)}
          <div className="mt-2 flex gap-3">
            {page > 1 && <Button type="button" variant="outline" disabled={busy} onClick={() => loadFiles(page - 1)}>Previous files</Button>}
            {result.has_more && <Button type="button" variant="outline" disabled={busy} onClick={() => loadFiles(page + 1)}>More files</Button>}
          </div>
        </>}
    </section>
  </Card>;
}
