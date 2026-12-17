import { Link } from "react-router";

import { customerDetailPath } from "../../routing/paths";
import { type NativeBinding, nativeCustomerTarget, nativeLinkNotice } from "./nativeCustomerTarget";

export function NativeCustomerLink({ match, rosterKey }: { match: NativeBinding; rosterKey: string }) {
  const target = nativeCustomerTarget(match);
  return target
    ? <Link className="underline" state={{ rosterKey }} to={customerDetailPath(target)}>Open linked customer</Link>
    : <span className="text-sm text-content-muted">{nativeLinkNotice(match)}</span>;
}
