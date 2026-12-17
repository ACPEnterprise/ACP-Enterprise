import { useEffect, useState } from "react";
import { Link } from "react-router";

import { apiClient } from "../../api/client";
import { useCustomerRosterState } from "../../hooks/useCustomerRosterState";
import { customerDetailPath, jobDetailPath } from "../../routing/paths";
import { Button, Input } from "../../ui";

type FileIdentity = {
  id: string; customer_id: string; branch_id: string; filename: string;
  archived?: boolean; archive_version?: number;
};
type Job = { id: string; job_number: string; linked: boolean };
type Page = {
  file_id: string; customer_id: string; branch_id: string; archived: boolean; archive_version: number;
  page: number; job_number: string; items: Job[]; has_more: boolean;
};
type Props = {
  file: FileIdentity; confirming: boolean; canManage: boolean; busy: boolean;
  change: (jobId: string, adding: boolean) => void;
};

export function FileJobLinks(props: Props) {
  const { file, confirming } = props;
  const [open, setOpen] = useState(false);
  if (confirming) return <JobList {...props} key="confirmation" />;
  return <div className="text-sm">
    <Button type="button" variant="ghost" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? "Hide linked jobs" : "View linked jobs"}<span className="sr-only"> for {file.filename}</span>
    </Button>
    {open && <JobList {...props} />}
  </div>;
}

function JobList(props: Props) {
  const { file, canManage, confirming } = props;
  const [input, setInput] = useState("");
  const [number, setNumber] = useState("");
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const term = input.trim().toUpperCase();
  return <section className="my-2 space-y-2 rounded border border-stroke p-3 text-sm"
    aria-label={`Job links for ${file.filename}`}>
    <p className="font-medium">{number ? "Job lookup" : "Linked jobs"}</p>
    {!confirming && !file.archived && canManage && <form className="flex flex-wrap gap-2" onSubmit={event => {
      event.preventDefault();
      if (!/^JOB-[0-9]{6,}$/.test(term)) return;
      setNumber(term);
      setPage(1);
      setRevision(value => value + 1);
    }}>
      <Input aria-label={`Job number for ${file.filename}`} placeholder="JOB-000123" value={input} maxLength={24}
        onChange={event => setInput(event.target.value)} />
      <Button type="submit" disabled={!/^JOB-[0-9]{6,}$/.test(term)}>Find job to link</Button>
      {number && <Button type="button" variant="ghost" onClick={() => { setNumber(""); setInput(""); }}>Show linked jobs</Button>}
    </form>}
    <JobPage {...props} key={JSON.stringify([number, page, revision])} page={page} number={number}
      setPage={setPage} retry={() => setRevision(value => value + 1)} />
  </section>;
}

function JobPage({ file, page, setPage, number, retry, confirming, canManage, busy, change }: Props & {
  page: number; number: string; setPage: (page: number) => void; retry: () => void;
}) {
  const state = useCustomerRosterState();
  const [result, setResult] = useState<Page | null>();
  const customer = customerDetailPath(encodeURIComponent(file.customer_id));
  const back = customer + (file.archived ? "" : "#file-" + file.id);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const url = `/api/v1/customers/${encodeURIComponent(file.customer_id)}/files/${encodeURIComponent(file.id)}/jobs`;
    void apiClient.get<Page>(url, {
      params: { branch_id: file.branch_id, page, job_number: number || undefined }, signal,
    }).then(({ data }) => {
      if (signal.aborted) return;
      if (data?.customer_id !== file.customer_id || data.branch_id !== file.branch_id || data.file_id !== file.id
        || data.archived !== file.archived || data.archive_version !== file.archive_version
        || data.page !== page || data.job_number !== number || typeof data.has_more !== "boolean"
        || !Array.isArray(data.items) || data.items.length > 20 || (number && (data.has_more || data.items.length > 1))
        || new Set(data.items.map(job => job.id)).size !== data.items.length
        || data.items.some(job => typeof job.id !== "string" || !/^[a-zA-Z0-9_-]+$/.test(job.id)
          || typeof job.job_number !== "string" || !/^JOB-[0-9]{6,}$/.test(job.job_number)
          || typeof job.linked !== "boolean" || (number ? job.job_number !== number : !job.linked))) {
        throw new Error("Unexpected file links");
      }
      setResult(data);
    }).catch(() => { if (!signal.aborted) setResult(null); });
    return () => controller.abort();
  }, [file, page, number]);
  if (result === undefined) return <p role="status">Loading job links…</p>;
  if (!result) return <p role="alert">Job links unavailable. Check the customer and refresh files.
    <Button type="button" variant="ghost" onClick={retry}>Retry job links</Button>
  </p>;
  return <>
    {!result.items.length && <p>{number ? "No matching job for this customer in this branch."
      : page > 1 ? "No more job links." : "No linked jobs."}</p>}
    <ul>{result.items.map(job => <li key={job.id} className="flex flex-wrap items-center gap-3">
      <Link className="text-action-primary underline" state={state}
        to={jobDetailPath(job.id) + "?returnTo=" + encodeURIComponent(back)}>{job.job_number}</Link>
      {number && <span>{job.linked ? "Already linked" : "Not linked"}</span>}
      {!confirming && canManage && !file.archived && <Button type="button" variant="outline" disabled={busy}
        aria-label={`${job.linked ? "Unlink" : "Link"} ${file.filename} ${job.linked ? "from" : "to"} ${job.job_number}`}
        onClick={() => change(job.id, !job.linked)}>{job.linked ? "Remove job link" : "Link file to job"}</Button>}
    </li>)}</ul>
    <div className="flex flex-wrap gap-2">
      {page > 1 && <Button type="button" variant="outline" onClick={() => setPage(page - 1)}>Previous linked jobs</Button>}
      {result.has_more && <Button type="button" variant="outline" onClick={() => setPage(page + 1)}>More linked jobs</Button>}
    </div>
  </>;
}
