import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { apiClient } from "../../api/client";
import { searchRows } from "../../api/searchRows";
import { useAuth, useHasPermission } from "../../auth";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { Alert, Button, Input, Spinner } from "../../ui";
import { EstimateOptions } from "./EstimateOptions";
import { HistoryBoundary } from "./HistoryBoundary";
import { historicalSearchText } from "./historicalSearchText";
import { type EstimateOption, validEstimateOptions } from "./validateEstimateOptions";

type Selection = { customerId: string; sourceId?: never; manifest?: never }
  | { customerId?: never; sourceId: string; manifest: string };
type Version = {
  id: string; customer_id: string; number: string | null; status: string | null;
  created_at: string | null; updated_at: string | null; address: string | null;
  location_id: string | null; options: EstimateOption[];
};
type Estimate = Version & { earlier?: Version & { cutoff: string } };
type History = {
  contract: string; mutation_authority: string; native_customer_id?: string;
  source_customer_id: string; source_manifest_sha256: string; branch_id: string;
  customer_evidence_disposition?: string; withheld: number; items: Estimate[];
};

function validVersion(row: Version, owner: string) {
  return row?.customer_id === owner && typeof row.id === "string" && !!row.id.trim()
    && [row.number, row.status, row.created_at, row.updated_at, row.address, row.location_id]
      .every(value => value == null || typeof value === "string")
    && validEstimateOptions(row.options);
}

function estimateText(row: Version) {
  return historicalSearchText([row.id, row.number, row.status, row.created_at, row.updated_at, row.address, row.location_id,
    ...row.options.flatMap(option => [option.id, option.name, option.status, option.approval_status, ...option.notes])].join(" "));
}

export function ImportedEstimateHistory(props: Selection & { initiallyOpen?: boolean }) {
  const scope = useCustomerScope();
  const read = useHasPermission("COMPANY_CUSTOMER_READ");
  const estimates = useHasPermission("COMPANY_ESTIMATE_READ");
  const { activeCompany } = useAuth();
  const branch = activeCompany?.default_branch_id ?? activeCompany?.branches?.[0]?.id;
  if (!read || !estimates) return null;
  if (!branch) return <p>Select a branch to view imported estimates.</p>;
  return <HistoryBoundary key={JSON.stringify([scope, branch, props])}>
    <EstimateDisclosure selection={props} scope={scope} branch={branch} initiallyOpen={!!props.initiallyOpen} />
  </HistoryBoundary>;
}

type Props = { selection: Selection; branch: string; scope: string };

function EstimateDisclosure({ initiallyOpen, ...props }: Props & { initiallyOpen: boolean }) {
  const [open, setOpen] = useState(initiallyOpen);
  return <section aria-label="Imported customer estimates" className="my-4 space-y-3 rounded-xl border border-stroke p-4">
    <Button type="button" variant="outline" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? "Hide" : "View"} imported estimates
    </Button>
    {open && <EstimateList {...props} />}
  </section>;
}

function EstimateList({ selection, branch, scope }: Props) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const history = useQuery({
    queryKey: ["imported-customer-estimates", scope, selection],
    retry: false, gcTime: 0,
    queryFn: async ({ signal }) => {
      const { data } = await apiClient.get<History>("/api/v1/migration/source-history/estimates", {
        params: selection.customerId ? { customer_id: selection.customerId }
          : { source_customer_id: selection.sourceId, expected_pin: selection.manifest },
        signal, timeout: 90000,
      });
      if (data?.mutation_authority !== "none" || data.native_customer_id !== selection.customerId) {
        throw new Error("Unexpected estimate owner");
      }
      if (data.contract === "hcp-customer-history-unlinked/v1" && selection.customerId) return null;
      if (data.contract !== "hcp-customer-estimates/v1" || data.branch_id !== branch
        || typeof data.source_customer_id !== "string" || !data.source_customer_id.trim()
        || !/^[a-f0-9]{64}$/.test(data.source_manifest_sha256)
        || (selection.sourceId && (data.source_customer_id !== selection.sourceId || data.source_manifest_sha256 !== selection.manifest))
        || !Number.isSafeInteger(data.withheld) || data.withheld < 0 || !Array.isArray(data.items)) {
        throw new Error("Unexpected estimate scope");
      }
      const checked = searchRows(data.items, row => validVersion(row, data.source_customer_id));
      let withheld = checked.withheld + data.withheld;
      const items = checked.items.map(({ earlier, ...row }): Estimate => {
        if (!earlier) return row;
        if (validVersion(earlier, data.source_customer_id) && earlier.id === row.id && typeof earlier.cutoff === "string" && earlier.cutoff.trim()) {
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
    Check the selected customer and refresh the directory if the source changed.
  </Alert>;
  if (!history.data) return <p>No Housecall Pro estimates are linked to this customer in this branch.</p>;
  const { items, withheld, source_customer_id: owner } = history.data;
  const terms = historicalSearchText(query).trim().replace(/^#/, "").split(/\s+/).filter(Boolean);
  const matches = items.filter(row => [row, row.earlier].some(version => {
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
    {items.length > 0 && <Input type="search" aria-label="Filter imported estimates" value={query}
      placeholder="Number, date, address, option or note" onChange={event => { setQuery(event.target.value); setPage(0); }} />}
    <div className="flex flex-wrap items-center gap-2">
      <span role="status">{matches.length ? `${start + 1}–${Math.min(matches.length, start + 10)} of ${matches.length} imported estimates`
        : terms.length ? "No matches in available estimates." : withheld ? "No verified estimates to display." : "No estimates in this source record."}</span>
      {start > 0 && <Button onClick={() => setPage(start / 10 - 1)}>Previous imported estimates</Button>}
      {start + 10 < matches.length && <Button onClick={() => setPage(start / 10 + 1)}>More imported estimates</Button>}
      <Button variant="ghost" onClick={() => void history.refetch()}>Refresh estimates</Button>
    </div>
    {matches.slice(start, start + 10).map(row => <details key={row.id} className="break-words border-t border-stroke py-2">
      <summary className="cursor-pointer">Estimate {row.number || row.id} · {row.status || "Status unavailable"}
        {row.address && " · " + row.address}{row.earlier && " · Earlier version available"}</summary>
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
