export function historicalSearchText(value: string) {
  return value.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().replaceAll(",", " ");
}

export function historicalLabels(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string" && !!item.trim()) : [];
}

export function matchesHistoricalSite(selection: string, id: string | null | undefined) {
  return !selection || (selection === "missing" ? !id : Boolean(id) && selection === "id:" + id);
}
