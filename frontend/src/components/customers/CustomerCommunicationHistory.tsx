import { useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Mail, MessageSquareText } from "lucide-react";

import { useCustomerScope } from "../../hooks/useCustomerScope";
import { listCustomerCommunicationHistory, type CommunicationCursor } from "../../api/communications";
import { getApiErrorMessage } from "../../api/errors";
import { Alert, Badge, Button, Card, Spinner } from "../../ui";

type Presentation = {
  label: string;
  detail: string;
  badge: "neutral" | "success" | "warning" | "danger";
};

function deliveryPresentation(item: {
  state: string;
  terminal_failure: boolean;
}): Presentation {
  switch (item.state) {
    case "accepted":
      return {
        label: "Pending delivery",
        detail: "The provider accepted this message. Delivery has not been confirmed.",
        badge: "warning",
      };
    case "delivered":
      return {
        label: "Delivered",
        detail: "The provider reported delivery. This does not mean the Customer read or responded to it.",
        badge: "success",
      };
    case "suppressed":
      return {
        label: "Suppressed",
        detail: "Delivery was not attempted because current contact controls do not allow it.",
        badge: "warning",
      };
    case "uncertain":
      return {
        label: "Needs attention",
        detail: "The submission outcome is uncertain. An authorized operator must reconcile it before any new attempt.",
        badge: "danger",
      };
    case "bounced":
    case "rejected":
    case "failed":
      return {
        label: "Needs attention",
        detail: item.terminal_failure
          ? "Delivery failed and will not retry automatically. An authorized operator should review the contact evidence."
          : "Delivery was not completed. The system will preserve the request while recovery is evaluated.",
        badge: "danger",
      };
    case "deferred":
    case "retry_scheduled":
      return {
        label: "Pending delivery",
        detail: "Delivery is delayed. No Customer action is required.",
        badge: "warning",
      };
    case "canceled":
      return {
        label: "Canceled",
        detail: "This request was canceled. Its delivery history remains unchanged.",
        badge: "neutral",
      };
    default:
      return {
        label: "Pending",
        detail: "The communication request is queued for delivery processing.",
        badge: "neutral",
      };
  }
}

export function CustomerCommunicationHistory({ customerId }: { customerId: string }) {
  const scope = useCustomerScope();
  return <DeliveryHistory key={JSON.stringify([scope, customerId])} customerId={customerId} scope={scope} />;
}

function DeliveryHistory({ customerId, scope }: { customerId: string; scope: string }) {
  const [search, setSearch] = useState("");
  const history = useInfiniteQuery({
    queryKey: ["customer-communication-history", customerId, scope],
    initialPageParam: null as CommunicationCursor | null,
    queryFn: ({ pageParam }) => listCustomerCommunicationHistory(customerId, pageParam),
    getNextPageParam: (page) => page.next_cursor,
  });
  const pages = history.isError ? [] : history.data?.pages ?? [];
  const rows = pages.flatMap((page) => page.items);
  const items = rows.filter((item) => item.customer_id === customerId);
  const withheld = pages.reduce((count, page) => count + (page.withheld_count ?? 0), rows.length - items.length);
  const query = search.trim().toLowerCase();
  const matches = items.filter((item) => [
    item.communication_type.replaceAll("_", " "), item.channel, item.recipient_display,
    item.state, deliveryPresentation(item).label, item.source_id, item.source_provider,
    item.created_at.slice(0, 10),
  ].some((field) => field?.toLowerCase().includes(query)));

  return (
    <Card className="p-ui-4 sm:p-ui-6">
      <p className="text-sm text-action-primary">Customer engagement</p>
      <h3 className="mt-1 text-xl font-semibold">Communication history</h3>
      <p className="mt-2 text-sm text-content-muted">Provider-neutral delivery evidence only. This view cannot send or retry a message.</p>
      <div aria-live="polite" aria-atomic="false">
        {history.isLoading && <div className="mt-4"><Spinner label="Loading communication history" /></div>}
        {history.isError && <Alert variant="danger" title="Communication history unavailable">{getApiErrorMessage(history.error)}
          <Button disabled={history.isFetching} onClick={() => void (history.isFetchNextPageError ? history.fetchNextPage() : history.refetch())}>
            Reload communication history
          </Button>
        </Alert>}
      </div>
      {withheld > 0 && <Alert variant="warning" title="Some communication records need reconciliation">
        {withheld} withheld from the loaded history. Other records remain available.
      </Alert>}
      {items.length > 0 && <label className="mt-4 block text-sm">
        Search loaded communications ({matches.length} of {items.length})
        <input type="search" className="mt-1 block w-full rounded-lg border border-stroke bg-surface p-2"
          placeholder="Type, channel, delivery status, recipient or source ID"
          value={search} onChange={(event) => setSearch(event.target.value)} />
      </label>}
      {items.length > 0 && matches.length === 0 && <p>No matches in loaded communications.</p>}
      <div className="mt-5 space-y-3" aria-label="Communication delivery history">
        {matches.map((item) => {
          const presentation = deliveryPresentation(item);
          return <article key={item.id} className="flex min-w-0 gap-3 rounded-xl border border-stroke bg-surface-subtle p-4">
            {item.channel === "email" ? <Mail className="mt-0.5 shrink-0 text-action-primary" size={17} aria-hidden="true" /> : <MessageSquareText className="mt-0.5 shrink-0 text-action-primary" size={17} aria-hidden="true" />}
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-medium">{item.communication_type.replaceAll("_", " ")}</p>
                <Badge variant={presentation.badge}>{presentation.label}</Badge>
              </div>
              <p className="mt-1 break-all text-sm text-content-muted">{item.channel.toUpperCase()} · {item.recipient_display}</p>
              <p className="mt-1 text-xs text-content-muted">Requested {new Date(item.created_at).toLocaleString()}{item.retry_count ? ` · ${item.retry_count} retries` : ""}</p>
              <p className="mt-2 text-xs text-content-muted">{presentation.detail}</p>
              {item.authority === "source_backed_history" && <div className="mt-2 rounded-lg border border-stroke bg-surface p-2 text-xs text-content-muted"><p><strong className="text-content">Historical source evidence</strong> · {item.source_provider ?? "provider unavailable"} · Source ID {item.source_id ?? "unavailable"}</p><p className="mt-1">Evidence {item.evidence_state ?? "unavailable"}{item.evidence_digest ? ` · digest ${item.evidence_digest.slice(0, 12)}…` : " · digest unavailable"}</p><p className="mt-1">Read-only history · no provider write or retry authority</p></div>}
            </div>
          </article>;
        })}
      </div>
      {history.isSuccess && !items.length && !withheld && !history.hasNextPage && <p className="mt-4 text-sm text-content-muted">No communication requests appear in the available records for this customer. Earlier Housecall Pro messages may be missing.</p>}
      {history.isSuccess && items.some((item) => item.authority === "source_backed_history" && (item.evidence_state === "unavailable" || item.evidence_state === "conflicting")) && <Alert variant="warning" title="Historical communication evidence unavailable">At least one historical timeline entry retains its source identity, but its sealed message evidence is missing or conflicting. No message content was fabricated.</Alert>}
      {history.isSuccess && history.hasNextPage && <Button disabled={history.isFetching} onClick={() => void history.fetchNextPage()}>
        {history.isFetchingNextPage ? "Loading older communications" : "Load older communications"}
      </Button>}
    </Card>
  );
}
