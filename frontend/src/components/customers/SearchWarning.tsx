import { Alert, Button } from "../../ui";

export function SearchWarning({ count, label, empty, retry }: {
  count: number; label: string; empty: boolean; retry: () => void;
}) {
  if (!count) return null;
  return <Alert variant="warning" title={label + (empty ? " unavailable" : " incomplete")}
    action={<Button type="button" onClick={retry}>Retry {label.toLowerCase()}</Button>}>
    {count === 1 ? "1 result was withheld" : count + " results were withheld"} on this page because the record details could not be verified.
  </Alert>;
}
