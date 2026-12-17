import { historicalSearchText } from "./historicalSearchText";
import { proposeUploadName } from "./customerUploadName";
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

type Attachment = HcpCustomerSourceHistory["jobs"][number]["attachments"][number];

export function validMediaDigest(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
}

function validContent(attachment: Attachment) {
  const expectedDigest = attachment.content_sha256;
  const expectedSize = attachment.size_bytes;
  return !attachment.conflict_reason
    && validMediaDigest(expectedDigest)
    && (attachment.verification_key === undefined || validMediaDigest(attachment.verification_key))
    && typeof expectedSize === "number"
    && Number.isSafeInteger(expectedSize)
    && expectedSize >= 0;
}

export function hasRecoveredMedia(attachment: Attachment) {
  return attachment.body_available
    && attachment.status === "RECOVERED"
    && typeof attachment.source_id === "string"
    && validAttachmentViewUrl(attachment.view_url ?? "", attachment.source_id)
    && validContent(attachment);
}

export function pendingMediaUrl(attachment: Attachment) {
  if (attachment.status !== "VERIFICATION_PENDING" || attachment.body_available !== false
    || attachment.view_url !== null || !validContent(attachment)
    || !validMediaDigest(attachment.verification_key)
    || typeof attachment.source_id !== "string" || !attachment.source_id.trim()
    || attachment.source_id.includes("/") || attachment.source_id.includes(String.fromCharCode(92))) return null;
  try {
    const url = ATTACHMENT_ROUTE + encodeURIComponent(attachment.source_id);
    return validAttachmentViewUrl(url, attachment.source_id) ? url : null;
  } catch {
    return null;
  }
}

export function historicalFileName(file: Attachment) {
  const leaf = typeof file.file_name === "string" && file.file_name.split(/[\\/]/).pop()?.trim();
  return !leaf || leaf === "." || leaf === ".." ? file.source_id || "attachment" : leaf;
}

export function historicalFileText(file: Attachment) {
  if (!file?.source_id) return "";
  return historicalSearchText([historicalFileName(file), file.source_id, file.file_type].join(" "));
}

// Suggest a local name only after checking the exact bytes. Never change the
// source declaration, preview permissions or the file identity.
export function verifiedDownloadName(name: string, media: string, bytes: ArrayBuffer) {
  if (/\.[^.]+$/u.test(name)) return name;
  const suggestion = proposeUploadName(name, bytes);
  if (!suggestion) return name;
  const type = media.split(";")[0].trim();
  const extension = suggestion.extension;
  const detected = extension === ".jpg" ? "image/jpeg"
    : extension === ".pdf" ? "application/pdf" : "image/" + extension.slice(1);
  return !type || type === "application/octet-stream" || type === detected
    ? suggestion.stem + extension : name;
}
