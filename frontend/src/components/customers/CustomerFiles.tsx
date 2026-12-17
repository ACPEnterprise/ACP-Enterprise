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
};
type Page = { items: CustomerFile[]; has_more: boolean };
type Props = { customerId: string; canManage: boolean };
const limit = 10 * 1024 * 1024;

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
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<Page>();
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [uploads, setUploads] = useState<UploadResult[]>([]);
  const [message, setMessage] = useState("");
  const [open, setOpen] = useState<{ url: string; file: CustomerFile }>();
  const operation = useRef<AbortController | null>(null);
  const picker = useRef<HTMLInputElement>(null);

  useEffect(() => () => { operation.current?.abort(); }, []);
  useEffect(() => () => { if (open) URL.revokeObjectURL(open.url); }, [open]);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    void apiClient.get<Page>(url, { params: { branch_id: branch, page, filename: filename || undefined }, signal }).then(({ data }) => {
      if (signal.aborted) return;
      if (!data.items.every(file => file.customer_id === customerId && file.branch_id === branch)) throw new Error();
      setResult(data);
    }).catch(() => { if (!signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [url, customerId, branch, page, filename, revision]);

  function loadFiles(nextPage = page, nextFilename = filename, notice = "") {
    setPage(nextPage);
    setFilename(nextFilename);
    setMessage(notice);
    setFailed(false);
    setResult(undefined);
    setOpen(undefined);
    setRevision(n => n + 1);
  }

  async function transfer(action: (signal: AbortSignal) => Promise<void>) {
    if (operation.current) return;
    const controller = new AbortController();
    operation.current = controller;
    setBusy(true);
    setOpen(undefined);
    setMessage("");
    try {
      await action(controller.signal);
    } catch (error) {
      if (controller.signal.aborted) return;
      const status = (error as { response?: { status: number } })?.response?.status;
      if (status === 401 || status === 403 || status === 404) {
        setResult(undefined);
        setUploads([]);
        setFailed(true);
      }
      setMessage(status === 415 ? "Check the file name and format. Choose a JPEG, PNG, WebP or PDF."
        : status === 409 ? "File integrity check failed. This file cannot be opened."
        : "Could not verify the transfer. Refresh files before retrying.");
    } finally {
      operation.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function upload(selection: File[], previous: UploadResult[] = []) {
    if (!canManage || !result || !selection.length || operation.current) return;
    const outcomes = previous.filter(item => !item.retry);
    const files = selection.filter(({ name, size }) => {
      if (size && size <= limit && /\.(png|jpe?g|webp|pdf)$/i.test(name)) return true;
      outcomes.push({ name, outcome: "Choose a non-empty JPEG, PNG, WebP or PDF up to 10 MiB." });
      return false;
    });
    setUploads([...outcomes]);
    if (!files.length) return;
    void transfer(async signal => {
      let savedCount = 0;
      for (const [index, file] of files.entries()) {
        if (signal.aborted) return;
        setMessage(`Checking file ${index + 1} of ${files.length}…`);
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
          if (!saved.id || !saved.filename || saved.size_bytes !== file.size || saved.sha256 !== hash
            || (response.status !== 200 && response.status !== 201)) throw new Error();
          outcomes.push({ name, outcome: response.status === 201 ? `Saved ${saved.filename}.` : `Already saved as ${saved.filename}.` });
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
      if (savedCount) {
        setInput("");
        loadFiles(1, "");
      } else {
        setMessage("");
      }
    });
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
      const type = /^image\/(jpeg|png|webp)$/.test(file.media_type) ? file.media_type : "application/octet-stream";
      setOpen({ file, url: URL.createObjectURL(new Blob([data], { type })) });
    });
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
        <Button type="submit" variant="outline" disabled={busy}>Search files</Button>
        {filename && <Button type="button" variant="ghost" disabled={busy} onClick={() => {
          setInput("");
          loadFiles(1, "");
        }}>Clear file search</Button>}
      </form>
      <p role="status">{message || (busy ? "Checking file…" : "")}</p>
      {canManage && uploads.length > 0 && <section aria-label="Upload results" className="my-3 text-sm">
        <ul className="max-h-56 space-y-1 overflow-auto">
          {uploads.map(({ name, outcome }, index) => <li key={index} className="break-all">
            <span>{name} · </span><span>{outcome}</span>
          </li>)}
        </ul>
        <div className="mt-2 flex flex-wrap gap-2">
          {uploads.some(item => item.retry) && <Button type="button" variant="outline" disabled={busy || !result}
            onClick={() => upload(uploads.flatMap(item => item.retry ? [item.retry] : []), uploads)}>Retry unverified files</Button>}
          <Button type="button" variant="ghost" disabled={busy} onClick={() => setUploads([])}>Dismiss results</Button>
        </div>
      </section>}
      {failed ? <p role="alert">Could not load customer files. Refresh files to try again.</p> : !result ? <p>Loading files…</p> :
        <>
          {!result.items.length && <p className="mt-3">{page > 1 ? "No more files." : filename ? "No files match this name." : "No files saved here yet."}</p>}
          {result.items.map(file => <div key={file.id} className="mt-3 border-t border-stroke pt-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0"><p className="break-all font-medium">{file.filename}</p>
                <p className="text-sm text-content-muted">{new Date(file.created_at).toLocaleString()} · {Math.ceil(file.size_bytes / 1024)} KiB</p></div>
              {open?.file.id === file.id ? <div className="flex gap-3">
                <a className="text-action-primary underline" href={open.url} download={file.filename}>Download</a>
                <button type="button" onClick={() => setOpen(undefined)}>Close</button></div> :
                <Button type="button" variant="outline" disabled={busy} onClick={() => view(file)}>{file.media_type === "application/pdf" ? "Prepare download" : "View photo"}</Button>}
            </div>
            {open?.file.id === file.id && /^image\/(jpeg|png|webp)$/.test(file.media_type) &&
              <img src={open.url} alt={file.filename} className="mt-3 max-h-96 max-w-full object-contain" />}
          </div>)}
          <div className="mt-2 flex gap-3">
            {page > 1 && <Button type="button" variant="outline" disabled={busy} onClick={() => loadFiles(page - 1)}>Previous files</Button>}
            {result.has_more && <Button type="button" variant="outline" disabled={busy} onClick={() => loadFiles(page + 1)}>More files</Button>}
          </div>
        </>}
    </section>
  </Card>;
}
