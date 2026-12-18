import { useMemo, useRef, useState } from "react";
import { NavLink } from "react-router";
import { ArrowDown, ArrowUp, GripVertical, MoreHorizontal, Pencil, RotateCcw, X } from "lucide-react";

import type { NavigationPreferences, NavigationPreferencesInput } from "../types/navigation";
import { classNames } from "../ui/utilities/classNames";
import type { NavigationGroup, NavigationItem, NavigationItemId } from "./types";

interface PreferenceMutations {
  readonly save: { readonly mutateAsync: (input: NavigationPreferencesInput) => Promise<NavigationPreferences>; readonly isPending: boolean; readonly isError: boolean };
  readonly restore: { readonly mutateAsync: () => Promise<unknown>; readonly isPending: boolean; readonly isError: boolean };
}

interface PrimaryNavigationProps {
  readonly groups: readonly NavigationGroup[];
  readonly items?: readonly NavigationItem[];
  readonly preferences?: NavigationPreferences;
  readonly preferenceMutations?: PreferenceMutations;
  readonly onNavigate?: () => void;
}

const noOpPreferenceMutations: PreferenceMutations = {
  save: { mutateAsync: async () => ({ user_id: "", company_id: "", item_order: [], more_item_ids: [], version: 0, updated_at: null }), isPending: false, isError: false },
  restore: { mutateAsync: async () => undefined, isPending: false, isError: false },
};

function orderedIds(items: readonly NavigationItem[], savedOrder?: readonly string[]) {
  const allowed = new Set(items.map((item) => item.id));
  const saved = (savedOrder ?? []).filter((id): id is NavigationItemId => allowed.has(id as NavigationItemId));
  const seen = new Set(saved);
  return [...saved, ...items.map((item) => item.id).filter((id) => !seen.has(id))];
}

function NavEntry({ item, onNavigate }: { readonly item: NavigationItem; readonly onNavigate?: () => void }) {
  const Icon = item.icon;
  if (item.availability === "coming-soon") {
    return <div aria-disabled="true" aria-label={`${item.label}, Coming Soon`} title={`${item.label}, Coming Soon`} className="flex min-h-11 min-w-0 cursor-not-allowed items-center gap-ui-3 rounded-md px-ui-3 text-body-s text-navigation-content/50"><Icon aria-hidden="true" className="size-[var(--icon-medium)] shrink-0" /><span className="theme-navigation-item-label min-w-0 flex-1 whitespace-nowrap">{item.label}</span><span className="theme-navigation-soon-label shrink-0 text-[0.625rem] font-semibold uppercase tracking-wide">Soon</span></div>;
  }
  return <NavLink to={item.path} end={item.path === "/"} onClick={onNavigate} aria-label={item.label} title={item.label} className={({ isActive }) => classNames("flex min-h-11 min-w-0 items-center gap-ui-3 rounded-md px-ui-3 text-body-s font-semibold text-navigation-content transition-colors hover:bg-surface-muted focus-visible:outline-offset-0 motion-reduce:transition-none", isActive && "bg-navigation-active text-content-inverse")}><Icon aria-hidden="true" className="size-[var(--icon-medium)] shrink-0" /><span className="theme-navigation-item-label min-w-0 whitespace-nowrap">{item.label}</span></NavLink>;
}

export function PrimaryNavigation({ groups, items: suppliedItems, preferences, preferenceMutations = noOpPreferenceMutations, onNavigate }: PrimaryNavigationProps) {
  const items = suppliedItems ?? groups.flatMap((group) => group.items);
  const itemById = useMemo(() => new Map(items.map((item) => [item.id, item])), [items]);
  const defaultOrder = useMemo(() => items.map((item) => item.id), [items]);
  const savedOrder = useMemo(() => orderedIds(items, preferences?.item_order), [items, preferences?.item_order]);
  const savedMore = useMemo(() => new Set<NavigationItemId>((preferences?.more_item_ids ?? []).filter((id): id is NavigationItemId => itemById.has(id as NavigationItemId))), [itemById, preferences?.more_item_ids]);
  const [customizing, setCustomizing] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [draftOrder, setDraftOrder] = useState<NavigationItemId[]>(savedOrder);
  const [draftMore, setDraftMore] = useState<Set<NavigationItemId>>(savedMore);
  const [draggedId, setDraggedId] = useState<NavigationItemId | null>(null);
  const draggedIdRef = useRef<NavigationItemId | null>(null);

  const startCustomization = () => { setDraftOrder(savedOrder); setDraftMore(new Set(savedMore)); setCustomizing(true); };
  const cancelCustomization = () => { setDraftOrder(savedOrder); setDraftMore(new Set(savedMore)); setCustomizing(false); setDraggedId(null); };
  const moveItem = (id: NavigationItemId, direction: -1 | 1) => setDraftOrder((current) => { const index = current.indexOf(id); const nextIndex = index + direction; if (index < 0 || nextIndex < 0 || nextIndex >= current.length) return current; const next = [...current]; [next[index], next[nextIndex]] = [next[nextIndex], next[index]]; return next; });
  const saveCustomization = async () => {
    await preferenceMutations.save.mutateAsync({
      item_order: draftOrder,
      more_item_ids: draftOrder.filter((id) => draftMore.has(id)),
      // An unloaded preference query must not be treated as version zero: an
      // existing row may already have a later version. The server remains the
      // authority and returns the current version after the save.
      expected_version: preferences?.version,
    });
    setCustomizing(false);
  };
  const restoreDefaults = async () => { await preferenceMutations.restore.mutateAsync(); setDraftOrder(defaultOrder); setDraftMore(new Set()); setCustomizing(false); };

  const displayedGroups = groups.map((group) => ({ ...group, items: group.items.filter((item) => !savedMore.has(item.id)).sort((a, b) => savedOrder.indexOf(a.id) - savedOrder.indexOf(b.id)) })).filter((group) => group.items.length > 0);
  const moreItems = savedOrder.map((id) => itemById.get(id)).filter((item): item is NavigationItem => Boolean(item && savedMore.has(item.id)));

  if (customizing) {
    return <nav aria-label="Customize primary navigation" className="theme-primary-navigation min-w-0 flex-1 overflow-y-auto p-ui-3">
      <div className="mb-ui-4 flex items-center justify-between gap-ui-2"><h2 className="text-body-s font-semibold text-navigation-content">Customize Navigation</h2><button type="button" aria-label="Cancel navigation customization" onClick={cancelCustomization} className="rounded-md p-ui-1 text-navigation-content hover:bg-surface-muted focus-visible:outline-offset-2"><X aria-hidden="true" className="size-4" /></button></div>
      <p className="mb-ui-3 text-caption text-navigation-content/70">Use the arrows or drag handles to reorder. Move infrequently used links to More.</p>
      <ol aria-label="Navigation links to reorder" className="flex flex-col gap-ui-1">{draftOrder.map((id, index) => { const item = itemById.get(id); if (!item) return null; return <li key={id} draggable onDragStart={() => { draggedIdRef.current = id; setDraggedId(id); }} onDragEnd={() => { draggedIdRef.current = null; setDraggedId(null); }} onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = "move"; }} onDrop={() => { const sourceId = draggedIdRef.current ?? draggedId; if (!sourceId || sourceId === id) return; setDraftOrder((current) => { const next = [...current]; const from = next.indexOf(sourceId); const to = next.indexOf(id); if (from < 0 || to < 0) return current; next.splice(from, 1); next.splice(to, 0, sourceId); return next; }); draggedIdRef.current = null; setDraggedId(null); }} className={classNames("rounded-md border border-stroke bg-surface p-ui-2", draggedId === id && "opacity-50")}><div className="flex items-center gap-ui-2"><GripVertical aria-hidden="true" className="size-4 shrink-0 text-navigation-content/50" /><span className="min-w-0 flex-1 text-body-s text-navigation-content">{item.label}</span><button type="button" aria-label={`Move ${item.label} up`} disabled={index === 0} onClick={() => moveItem(id, -1)} className="rounded p-1 text-navigation-content disabled:opacity-30"><ArrowUp aria-hidden="true" className="size-4" /></button><button type="button" aria-label={`Move ${item.label} down`} disabled={index === draftOrder.length - 1} onClick={() => moveItem(id, 1)} className="rounded p-1 text-navigation-content disabled:opacity-30"><ArrowDown aria-hidden="true" className="size-4" /></button><button type="button" aria-label={`${draftMore.has(id) ? "Keep" : "Move"} ${item.label} ${draftMore.has(id) ? "visible" : "to More"}`} onClick={() => setDraftMore((current) => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next; })} className="rounded px-2 py-1 text-caption font-semibold text-navigation-content hover:bg-surface-muted">{draftMore.has(id) ? "Keep visible" : "Move to More"}</button></div></li>; })}</ol>
      {(preferenceMutations.save.isError || preferenceMutations.restore.isError) && <p role="alert" className="mt-ui-3 text-caption text-danger">Navigation preferences could not be saved. Try again.</p>}
      <div className="mt-ui-4 flex flex-wrap gap-ui-2"><button type="button" onClick={() => void saveCustomization()} disabled={preferenceMutations.save.isPending} className="rounded-md bg-navigation-active px-ui-3 py-ui-2 text-caption font-semibold text-content-inverse disabled:opacity-50">{preferenceMutations.save.isPending ? "Saving…" : "Save layout"}</button><button type="button" onClick={() => void restoreDefaults()} disabled={preferenceMutations.restore.isPending} className="inline-flex items-center gap-1 rounded-md border border-stroke px-ui-3 py-ui-2 text-caption font-semibold text-navigation-content disabled:opacity-50"><RotateCcw aria-hidden="true" className="size-3.5" />Restore Default Layout</button><button type="button" onClick={cancelCustomization} className="rounded-md px-ui-3 py-ui-2 text-caption font-semibold text-navigation-content">Cancel</button></div>
    </nav>;
  }

  return <nav aria-label="Primary navigation" className="theme-primary-navigation min-w-0 flex-1 overflow-y-auto p-ui-3">
    <div className="mb-ui-3 flex justify-end"><button type="button" onClick={startCustomization} className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-caption font-semibold text-navigation-content/75 hover:bg-surface-muted focus-visible:outline-offset-2"><Pencil aria-hidden="true" className="size-3.5" />Customize Navigation</button></div>
    <div className="flex flex-col gap-ui-5">{displayedGroups.map((group) => <section aria-labelledby={`navigation-${group.id}`} key={group.id}><h2 id={`navigation-${group.id}`} className="theme-navigation-section-label mb-ui-2 px-ui-3 text-overline uppercase text-navigation-content/60">{group.label}</h2><ul className="flex flex-col gap-ui-1">{group.items.map((item) => <li key={item.id}><NavEntry item={item} onNavigate={onNavigate} /></li>)}</ul></section>)}{moreItems.length > 0 && <details open={moreOpen} onToggle={(event) => setMoreOpen(event.currentTarget.open)}><summary className="flex min-h-11 cursor-pointer list-none items-center gap-ui-3 rounded-md px-ui-3 text-body-s font-semibold text-navigation-content hover:bg-surface-muted"><MoreHorizontal aria-hidden="true" className="size-[var(--icon-medium)]" />More</summary><ul className="mt-ui-1 flex flex-col gap-ui-1 pl-ui-3">{moreItems.map((item) => <li key={item.id}><NavEntry item={item} onNavigate={onNavigate} /></li>)}</ul></details>}</div>
  </nav>;
}
