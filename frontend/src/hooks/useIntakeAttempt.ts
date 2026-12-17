import { useRef } from "react";
import type { CustomerIntakeInput, DuplicateCheckInput, DuplicateMatch } from "../types/customers";

export function intakeMatch(input: CustomerIntakeInput): DuplicateCheckInput {
  const site = input.initial_location;
  return {
    include_archived: true,
    first_name: input.first_name, last_name: input.last_name, business_name: input.business_name,
    phone: input.primary_phone, secondary_phone: input.secondary_phone, email: input.email,
    address_line_1: site?.address, address_line_2: site?.address_line_2,
    city: site?.city, state: site?.state, postal_code: site?.postal_code,
  };
}

// A contact or site can change the reasons for a match without changing its ID.
export function needsDuplicateReview(matches: DuplicateMatch[], previous: DuplicateMatch[]) {
  const signature = (row: DuplicateMatch) => JSON.stringify([
    row.id, row.customer_number, row.display_name, row.status, row.archived_at, row.updated_at,
    [...row.reasons].sort(),
  ]);
  const reviewed = new Set(previous.map(signature));
  return matches.some(row => !reviewed.has(signature(row)));
}

// Keep an unconfirmed command inside the current scoped form. Rechecking the
// directory first could mistake our own committed customer for a new duplicate.
export function useIntakeAttempt() {
  const pending = useRef<{ draft: string; command: CustomerIntakeInput } | null>(null);
  return {
    retry(input: CustomerIntakeInput) {
      return pending.current?.draft === JSON.stringify(input) ? pending.current.command : null;
    },
    prepare(input: CustomerIntakeInput, matches: DuplicateMatch[]) {
      const command = {
        ...input, reviewed_duplicate_ids: matches.filter(row => !row.archived_at).map(row => row.id), request_id: crypto.randomUUID(),
      };
      pending.current = { draft: JSON.stringify(input), command };
      return command;
    },
    reject(error: unknown) {
      const status = (error as { response?: { status?: number } })?.response?.status;
      if (status === 409 || status === 422) pending.current = null;
    },
    clear() { pending.current = null; },
  };
}
