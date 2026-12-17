export function historicalSearchText(value: string) {
  return value.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().replaceAll(",", " ");
}

export function historicalLabels(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string" && !!item.trim()) : [];
}

export function matchesHistoricalSite(selection: string, id: string | null | undefined) {
  return !selection || (selection === "missing" ? !id : Boolean(id) && selection === "id:" + id);
}

// When an appointment supplies part of a match, its own date must also match.
export function matchesVisit(terms: string[], missing: string[], visitText: string) {
  return missing.every(term => visitText.includes(term))
    && terms.every(term => !/^\d{4}-\d{2}-\d{2}$/.test(term) || visitText.includes(term));
}
