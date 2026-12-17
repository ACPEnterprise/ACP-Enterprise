import type { HcpCustomerSourceHistory } from "../../types/hcpSourceHistory";

const ATTACHMENT_ROUTE = "/api/v1/migration/source-history/attachments/";

function validAttachmentViewUrl(viewUrl: string, sourceId: string) {
  try {
    const origin = globalThis.location?.origin;
    if (!origin) return false;
    const parsed = new URL(viewUrl, origin);
    if (
      parsed.origin !== origin
      || parsed.search
      || parsed.hash
      || !parsed.pathname.startsWith(ATTACHMENT_ROUTE)
    ) return false;
    const encodedId = parsed.pathname.slice(ATTACHMENT_ROUTE.length);
    return Boolean(encodedId)
      && !encodedId.includes("/")
      && decodeURIComponent(encodedId) === sourceId;
  } catch {
    return false;
  }
}

export function hasRecoveredMedia(attachment: HcpCustomerSourceHistory["jobs"][number]["attachments"][number]) {
  const expectedDigest = attachment.content_sha256;
  const expectedSize = attachment.size_bytes;
  return attachment.body_available
    && !attachment.conflict_reason
    && attachment.status === "RECOVERED"
    && Boolean(attachment.view_url)
    && typeof attachment.source_id === "string"
    && validAttachmentViewUrl(attachment.view_url ?? "", attachment.source_id)
    && typeof expectedDigest === "string"
    && /^[0-9a-f]{64}$/.test(expectedDigest)
    && typeof expectedSize === "number"
    && Number.isSafeInteger(expectedSize)
    && expectedSize >= 0;
}
