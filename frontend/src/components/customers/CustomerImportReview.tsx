import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { getImportReview } from "../../api/customerImports";
import { useCustomerScope } from "../../hooks/useCustomerScope";
import { Alert, Button } from "../../ui";

const reasons = new Map([
  ["duplicate_source_identity_in_file", "Source ID appears more than once"],
  ["missing_source_record_id", "Missing source ID"],
  ["missing_customer_identity_fields", "Missing customer details"],
  ["missing_customer_name", "Missing customer name"],
  ["incomplete_service_address", "Incomplete service address"],
  ["ambiguous_existing_customer_match", "Possible match needs confirmation"],
  ["unverified_new_customer_identity", "Insufficient evidence for a new customer"],
  ["duplicate_existing_customer_target", "Customer already linked to another source ID"],
]);

export function CustomerImportReview({ batchId }: { batchId: string }) {
  const scope = useCustomerScope();
  const [page, setPage] = useState(0);
  const review = useQuery({
    queryKey: ["customer-import-review", scope, batchId, page],
    queryFn: ({ signal }) => getImportReview(batchId, page, signal),
    enabled: page > 0,
    gcTime: 0,
    retry: false,
  });
  return (
    <section aria-label="Import exceptions" className="mt-3 space-y-3">
      <Button type="button" variant="outline" aria-expanded={page > 0}
        onClick={() => setPage(page ? 0 : 1)}>{page ? "Hide review rows" : "Show review rows"}</Button>
      {page > 0 && (review.isError ? (
        <Alert variant="warning" title="Review rows unavailable"
          action={<Button type="button" onClick={() => void review.refetch()}>Retry review</Button>}>
          The import result is still available.
        </Alert>
      ) : !review.data ? <p role="status">Loading review rows…</p> : (
        <>
          {review.data.rows.length === 0 ? <p>No review rows on this page.</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-body-s">
                <caption className="text-left">Source rows requiring review · Page {page}</caption>
                <thead><tr><th>Row</th><th>Source ID</th><th>Status</th><th>Reason</th></tr></thead>
                <tbody>{review.data.rows.map(row => (
                  <tr key={row.row_number} className="border-t border-stroke">
                    <td className="py-2">{row.row_number}</td>
                    <td className="break-all px-2">{row.source_record_id || "Missing"}</td>
                    <td className="pr-2 capitalize">{row.disposition}</td>
                    <td>{reasons.get(row.reason_code ?? "") ?? "Check the original customer fields"}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            {page > 1 && <Button type="button" onClick={() => setPage(page - 1)}>Previous review rows</Button>}
            {review.data.has_more && <Button type="button" onClick={() => setPage(page + 1)}>More review rows</Button>}
          </div>
        </>
      ))}
    </section>
  );
}
