import { Link } from "react-router";

import { customerDetailPath } from "../../routing/paths";
import { type NativeBinding, nativeCustomerTarget, nativeLinkNotice } from "./nativeCustomerTarget";

export function NativeCustomerLink({ match, rosterKey }: { match: NativeBinding; rosterKey: string }) {
  const target = nativeCustomerTarget(match);
  return <>
    {match.customer_evidence_disposition === "HELD_CURRENT_CUSTOMER_PAYLOAD_UNAVAILABLE" &&
      <span className="text-sm text-status-warning">Current Housecall Pro customer profile unavailable.</span>}
    {target
    ? <Link className="underline" state={{ rosterKey }} to={customerDetailPath(target)}>Open linked customer</Link>
    : <span className="text-sm text-content-muted">{nativeLinkNotice(match)}</span>}
  </>;
}
