import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { apiClient } from "../../api/client";
import { searchRows } from "../../api/searchRows";
import { useAuth, useHasPermission } from "../../auth";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { Alert, Button, Input, Spinner } from "../../ui";
import { EstimateOptions } from "./EstimateOptions";
import { HistoryBoundary } from "./HistoryBoundary";
import { HistoricalSiteFilter } from "./HistoricalSiteFilter";
import { historicalSearchText, matchesHistoricalSite } from "./historicalSearchText";
import { type EstimateOption, validEstimateOptions } from "./validateEstimateOptions";

type Selection = { savedLocationId?: string; locationId?: never; customerId: string; sourceId?: never; manifest?: never }
  | { savedLocationId?: never; locationId?: string; customerId?: never; sourceId: string; manifest: string };
type Version = {
  id: string; customer_id: string; number: string | null; status: string | null;
  created_at: string | null; updated_at: string | null; address: string | null;
  location_id: string | null; options: EstimateOption[];
};
type Estimate = Version & { earlier_cutoff?: string; earlier?: Version & { cutoff: string } };
type History = {
  unlinked_estimate_count?: number; missing_location_id?: boolean;
  native_location_id?: string; location_id?: string; contract: string; mutation_authority: string; native_customer_id?: string;
  source_customer_id: string; source_manifest_sha256: string; branch_id: string;
  customer_evidence_disposition?: string; withheld: number; items: Estimate[];
};

function validVersion(row: Version, owner: string) {
  return row?.customer_id === owner && typeof row.id === "string" && !!row.id.trim()
    && [row.number, row.status, row.created_at, row.updated_at, row.address, row.location_id]
      .every(value => value == null || typeof value === "string")
    && (row.location_id == null || (!!row.location_id && row.location_id.trim() === row.location_id))
    && validEstimateOptions(row.options);
}

function atSite(item: Estimate, site: string): Estimate[] {
  if (!site) return [item];
  const { earlier, ...current } = item;
  const previous = earlier && matchesHistoricalSite(site, earlier.location_id) ? earlier : undefined;
  if (matchesHistoricalSite(site, item.location_id)) return [{ ...current, earlier: previous }];
  if (!previous) return [];
  const { cutoff, ...version } = previous;
  return [{ ...version, earlier_cutoff: cutoff }];
}

function estimateText(row: Version) {
  return historicalSearchText([row.id, row.number, row.status, row.created_at, row.updated_at, row.address, row.location_id,
    ...row.options.flatMap(option => [option.id, option.name, option.status, option.approval_status, ...option.notes])].join(" "));
}

export function ImportedEstimateHistory({ initiallyOpen, propertySearch, ...props }: Selection & { initiallyOpen?: boolean; propertySearch?: boolean }) {
  const scope = useCustomerScope();
  const read = useHasPermission("COMPANY_CUSTOMER_READ");
  const estimates = useHasPermission("COMPANY_ESTIMATE_READ");
  const { activeCompany } = useAuth();
  const branch = activeCompany?.default_branch_id ?? activeCompany?.branches?.[0]?.id;
  if (!read || !estimates) return null;
  if (!branch) return <p>Select a branch to view imported estimates.</p>;
  return <HistoryBoundary key={JSON.stringify([scope, branch, props])}>
    <EstimateDisclosure selection={props} scope={scope} branch={branch} propertySearch={propertySearch} initiallyOpen={!!initiallyOpen} />
  </HistoryBoundary>;
}

type Props = { selection: Selection; branch: string; scope: string };

function EstimateDisclosure({ initiallyOpen, propertySearch, ...props }: Props & { initiallyOpen: boolean; propertySearch?: boolean }) {
  const [open, setOpen] = useState(initiallyOpen);
  return <section aria-label="Imported customer estimates" className="my-4 space-y-3 rounded-xl border border-stroke p-4">
    {!props.selection.locationId &&
    <Button type="button" variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? "Hide" : "View"} {props.selection.savedLocationId ? "imported estimates for this location"
        : propertySearch ? "estimates by property" : "imported estimates"}
    </Button>}
    {(props.selection.locationId || open) && <EstimateList {...props} />}
  </section>;
}

type PropertyContext = { owner: string; location: string; manifest: string };

function EstimateList(props: Props) {
  const [unlinked, setUnlinked] = useState<PropertyContext>();
  return <>
    {unlinked ? <>
      <p role="status">Customer estimates without location IDs. The source does not establish which property these estimates belong to.</p>
      <Button type="button" variant="outline" onClick={() => setUnlinked(undefined)}>Return to property estimates</Button>
    </> : props.selection.locationId && <p className="break-all">Estimates at HCP location {props.selection.locationId}</p>}
    <EstimateRecords key={unlinked ? "unlinked" : "property"} {...props} unlinked={unlinked} showUnlinked={setUnlinked} />
  </>;
}

function EstimateRecords({ selection, branch, scope, unlinked, showUnlinked }: Props & {
  unlinked?: PropertyContext; showUnlinked: (context: PropertyContext) => void;
}) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [site, setSite] = useState("");
  const history = useQuery({
    queryKey: ["imported-customer-estimates", scope, branch, selection, unlinked],
    retry: false, gcTime: 0, refetchOnMount: "always",
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.get<History>("/api/v1/migration/source-history/estimates", {
        params: {
          ...(selection.customerId ? {
            customer_id: selection.customerId,
            ...(selection.savedLocationId && { native_location_id: selection.savedLocationId }),
          } : {
            source_customer_id: selection.sourceId, expected_pin: selection.manifest,
            ...(selection.locationId && { location_id: selection.locationId }),
          }),
          ...(unlinked && { missing_location_id: true, expected_pin: unlinked.manifest }),
        },
        signal, timeout: 90000,
      });
      if (data?.mutation_authority !== "none" || data.native_customer_id !== selection.customerId) {
        throw new Error("Unexpected estimate owner");
      }
      if (data.contract === "hcp-customer-history-unlinked/v1" && selection.customerId && !selection.savedLocationId) return null;
      const location = selection.savedLocationId ? data.location_id : selection.locationId;
      if (data.native_location_id !== selection.savedLocationId || (selection.savedLocationId &&
          (typeof location !== "string" || !location || location.trim() !== location))) {
        throw new Error("Unexpected estimate location");
      }
      if (data.contract !== "hcp-customer-estimates/v1" || data.branch_id !== branch || data.location_id !== location
        || typeof data.source_customer_id !== "string" || !data.source_customer_id.trim()
        || !/^[a-f0-9]{64}$/.test(data.source_manifest_sha256)
        || (selection.sourceId && (data.source_customer_id !== selection.sourceId || data.source_manifest_sha256 !== selection.manifest))
        || !Number.isSafeInteger(data.withheld) || data.withheld < 0 || !Array.isArray(data.items)) {
        throw new Error("Unexpected estimate scope");
      }
      if ((data.missing_location_id ?? false) !== !!unlinked || (unlinked && (
        location !== unlinked.location || data.source_customer_id !== unlinked.owner
        || data.source_manifest_sha256 !== unlinked.manifest))) {
        throw new Error("Property estimate context changed");
      }
      const valid = (row: Version) => validVersion(row, data.source_customer_id)
        && (unlinked ? row.location_id === null : !location || row.location_id === location);
      const validCutoff = (value: unknown) => typeof value === "string" && Number.isFinite(Date.parse(value));
      const checked = searchRows(data.items, row => valid(row)
        && (row.earlier_cutoff === undefined || (!!location && !row.earlier && validCutoff(row.earlier_cutoff))));
      let withheld = checked.withheld + data.withheld;
      const items = checked.items.map(({ earlier, ...row }): Estimate => {
        if (!earlier) return row;
        if (valid(earlier) && earlier.id === row.id && validCutoff(earlier.cutoff)) {
          return { ...row, earlier };
        }
        withheld++;
        return row;
      });
      return { ...data, withheld, items };
    },
  });
  if (history.isFetching) return <Spinner label="Loading imported estimates" />;
  if (history.isError || history.data === undefined) return <Alert variant="warning" title="Imported estimate history unavailable"
    action={<Button onClick={() => void history.refetch()}>Retry estimate history</Button>}>
    {selection.savedLocationId ? "The imported estimate link for this location could not be verified. Saved records remain available."
      : "Check the selected customer and refresh the directory if the source changed."}
  </Alert>;
  if (!history.data) return <p>No Housecall Pro estimates are linked to this customer in this branch.</p>;
  const { items, withheld, source_customer_id: owner, location_id: location,
    unlinked_estimate_count: count, source_manifest_sha256: manifest } = history.data;
  const terms = historicalSearchText(query).trim().replace(/^#/, "").split(/\s+/).filter(Boolean);
  const sites = items.flatMap(row => [row, ...(row.earlier ? [row.earlier] : [])])
    .map(version => ({ id: version.location_id, label: version.address || "Address unavailable" }));
  const matches = items.flatMap(row => atSite(row, site)).filter(row => [row, row.earlier].some(version => {
    if (!version) return false;
    const text = estimateText(version);
    return terms.every(term => text.includes(term));
  })).sort((left, right) => (Date.parse(right.updated_at || right.created_at || "") || 0)
    - (Date.parse(left.updated_at || left.created_at || "") || 0) || left.id.localeCompare(right.id));
  const start = Math.min(page, Math.max(0, Math.ceil(matches.length / 10) - 1)) * 10;
  return <>
    <p>Read-only Housecall Pro estimates · Customer {owner}</p>
    {history.data.customer_evidence_disposition === "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE" &&
      <p role="status">Current customer profile missing from the import.</p>}
    {withheld > 0 && <Alert variant="warning" title="Estimate history is incomplete">
      Records or earlier versions withheld for reconciliation · {withheld}
    </Alert>}
    {!unlinked && selection.savedLocationId && <p>Housecall Pro location · {location}</p>}
    {!unlinked && location && Number.isSafeInteger(count) && (count ?? 0) > 0 &&
      <Button type="button" variant="outline" onClick={() => showUnlinked({ owner, location, manifest })}>
        View customer estimates without location IDs ({count})
      </Button>}
    {!history.data.location_id && <HistoricalSiteFilter estimates sites={sites} selection={site}
      select={value => { setSite(value); setPage(0); }} />}
    {items.length > 0 && <Input type="search" aria-label="Filter imported estimates" value={query}
      placeholder="Number, date, address, option or note" onChange={event => { setQuery(event.target.value); setPage(0); }} />}
    <div className="flex flex-wrap items-center gap-2">
      <span role="status">{matches.length ? `${start + 1}–${Math.min(matches.length, start + 10)} of ${matches.length} imported estimates`
        : terms.length || site ? "No matches in available estimates." : withheld ? "No verified estimates to display."
        : unlinked ? "No verified estimates without location IDs."
        : location ? "No imported estimates at this location." : "No estimates in this source record."}</span>
      {start > 0 && <Button onClick={() => setPage(start / 10 - 1)}>Previous imported estimates</Button>}
      {start + 10 < matches.length && <Button onClick={() => setPage(start / 10 + 1)}>More imported estimates</Button>}
      <Button variant="ghost" onClick={() => void history.refetch()}>Refresh estimates</Button>
    </div>
    {matches.slice(start, start + 10).map(row => <details key={JSON.stringify([row.id, site, row.earlier_cutoff])} className="break-words border-t border-stroke py-2">
      <summary className="cursor-pointer">{row.earlier_cutoff ? "Earlier estimate" : "Estimate"} {row.number || row.id} · {row.status || "Status unavailable"}
        {row.address && " · " + row.address}{row.earlier && " · Earlier version available"}</summary>
      {row.earlier_cutoff && <p>Earlier version · Source cutoff {row.earlier_cutoff}</p>}
      <EstimateVersion row={row} />
      {row.earlier && <div className="mt-3 border-l-2 border-stroke pl-3">
        <h5 className="font-medium">Earlier estimate {row.earlier.number || row.id} · Source cutoff {row.earlier.cutoff}</h5>
        <p>{[row.earlier.status, row.earlier.address].filter(Boolean).join(" · ")}</p>
        <EstimateVersion row={row.earlier} />
      </div>}
    </details>)}
  </>;
}

function EstimateVersion({ row }: { row: Version }) {
  return <div className="mt-2 space-y-2 text-sm">
    <p>Source estimate · {row.id}{row.location_id && " · Location " + row.location_id}</p>
    {row.created_at && <p>Created · {row.created_at}</p>}
    {row.updated_at && <p>Updated · {row.updated_at}</p>}
    <EstimateOptions options={row.options} />
  </div>;
}
