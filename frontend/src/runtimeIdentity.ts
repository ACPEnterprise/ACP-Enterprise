const SHA40 = /^[0-9a-f]{40}$/;
const ACCEPTANCE_ENVIRONMENT = "preview";

type RuntimeIdentity = {
  application: string;
  environment: string;
  status: "alive";
  version: string;
};

type FetchRuntimeIdentity = (
  input: RequestInfo | URL,
  init?: RequestInit,
) => Promise<Response>;

function parseRuntimeIdentity(value: unknown): RuntimeIdentity | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const candidate = value as Record<string, unknown>;
  if (
    candidate.status !== "alive" ||
    typeof candidate.application !== "string" ||
    typeof candidate.environment !== "string" ||
    candidate.environment !== ACCEPTANCE_ENVIRONMENT ||
    typeof candidate.version !== "string" ||
    !SHA40.test(candidate.version)
  ) {
    return null;
  }
  return {
    application: candidate.application,
    environment: candidate.environment,
    status: "alive",
    version: candidate.version,
  };
}

export async function readRuntimeServingIdentity(
  fetchRuntimeIdentity: FetchRuntimeIdentity = globalThis.fetch,
): Promise<RuntimeIdentity | null> {
  const controller = new AbortController();
  const timeout = globalThis.setTimeout(() => controller.abort(), 5_000);
  try {
    const response = await fetchRuntimeIdentity("/health/live", {
      cache: "no-store",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    if (!response.ok) return null;
    return parseRuntimeIdentity(await response.json());
  } finally {
    globalThis.clearTimeout(timeout);
  }
}

export function exposeRuntimeServingIdentity(
  identity: RuntimeIdentity,
  documentTarget: Document = document,
): void {
  let marker = documentTarget.querySelector<HTMLMetaElement>(
    'meta[name="application-sha"]',
  );
  if (!marker) {
    marker = documentTarget.createElement("meta");
    marker.name = "application-sha";
    documentTarget.head.append(marker);
  }
  marker.content = identity.version;
  documentTarget.documentElement.dataset.servingSha = identity.version;
  documentTarget.documentElement.dataset.servingEnvironment = identity.environment;
}

export function clearRuntimeServingIdentity(
  documentTarget: Document = document,
): void {
  documentTarget.querySelector('meta[name="application-sha"]')?.remove();
  delete documentTarget.documentElement.dataset.servingSha;
  delete documentTarget.documentElement.dataset.servingEnvironment;
}

export async function bindRuntimeServingIdentity(
  fetchRuntimeIdentity: FetchRuntimeIdentity = globalThis.fetch,
  documentTarget: Document = document,
): Promise<RuntimeIdentity | null> {
  clearRuntimeServingIdentity(documentTarget);
  const identity = await readRuntimeServingIdentity(fetchRuntimeIdentity);
  if (identity) exposeRuntimeServingIdentity(identity, documentTarget);
  return identity;
}
