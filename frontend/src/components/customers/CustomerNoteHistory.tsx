import { useMemo, useState } from "react";
import type { CustomerNote } from "../../types/customers";
import { Button, Input } from "../../ui";
import { historyTime } from "./customerHistory";

const pageSize = 10;

function searchable(value: string) {
  return value.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
}

function localDate(value: string) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  return [date.getFullYear(), date.getMonth() + 1, date.getDate()].map(n => String(n).padStart(2, "0")).join("-");
}

function focusNote(node: HTMLElement | null) {
  if (!node) return;
  node.focus({ preventScroll: true });
  node.scrollIntoView?.({ block: "center" });
}

export function CustomerNoteHistory({ customerId, notes, partial, selectedId, focusSelection, onActivity }: {
  onActivity?: (id: string) => void;
  customerId: string;
  notes: CustomerNote[];
  partial?: boolean;
  selectedId?: string;
  focusSelection: boolean;
}) {
  const [query, setQuery] = useState("");
  const [selectedPage, setSelectedPage] = useState<number>();
  const ordered = useMemo(() => notes.filter(note => note.customer_id === customerId).sort((left, right) =>
    historyTime(right.created_at) - historyTime(left.created_at) || right.id.localeCompare(left.id)), [notes, customerId]);
  const target = selectedId ? ordered.findIndex(note => note.id === selectedId) : -1;
  const words = searchable(query.trim()).split(/\s+/).filter(Boolean);
  const matches = words.length ? ordered.filter(note => {
    const text = searchable([note.body, note.author_display_name, localDate(note.created_at), note.created_at.slice(0, 10)].join(" "));
    return words.every(word => text.includes(word));
  }) : ordered;
  const last = Math.max(0, Math.ceil(matches.length / pageSize) - 1);
  const page = Math.min(last, selectedPage ?? Math.floor(Math.max(target, 0) / pageSize));
  const offset = page * pageSize;
  const search = (value: string) => {
    setQuery(value);
    setSelectedPage(0);
  };

  return <section aria-label="Internal note history" className="mt-5 space-y-3">
    {selectedId && target < 0 && <p role="status">The selected note is unavailable in this record.</p>}
    {ordered.length === 0 ? <p>{partial ? "Internal notes are unavailable pending review." : "No internal notes have been added."}</p> : <>
      <Input type="search" aria-label="Search customer notes" placeholder="Search notes, author or date (YYYY-MM-DD)"
        value={query} onChange={event => search(event.target.value)} />
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span role="status">{matches.length ? `${offset + 1}–${Math.min(offset + pageSize, matches.length)} of ${matches.length} notes` : partial ? "No matches in the available notes." : "No matching notes."}</span>
        {query && <Button variant="ghost" type="button" onClick={() => search("")}>Clear note search</Button>}
        {last > 0 && <>
          <Button type="button" variant="outline" disabled={!page} onClick={() => setSelectedPage(page - 1)}>Previous notes</Button>
          <Button type="button" variant="outline" disabled={page === last} onClick={() => setSelectedPage(page + 1)}>More notes</Button>
        </>}
      </div>
      {matches.slice(offset, offset + pageSize).map(note => {
        const selected = selectedPage === undefined && note.id === selectedId;
        return <article key={note.id} id={`note-${note.id}`} tabIndex={-1} ref={selected && focusSelection ? focusNote : undefined}
          className="scroll-mt-24 rounded-xl border border-stroke bg-surface-subtle p-4 focus:outline focus:outline-2 focus:outline-focus">
          <p className="whitespace-pre-wrap break-words text-sm">{note.body}</p>
          <p className="mt-2 text-xs text-content-muted">
            {Number.isFinite(historyTime(note.created_at)) ? new Date(note.created_at).toLocaleString() : "Date unavailable"}
            {" · "}{note.author_display_name?.trim() || "Author unavailable"}
          </p>
          {onActivity && <Button type="button" variant="ghost" onClick={() => onActivity(note.id)}>View note activity</Button>}
        </article>;
      })}
    </>}
  </section>;
}
