// Check the response scope before calling this. Ambiguous IDs cannot safely
// identify a detail record, even when just one of the duplicates looks valid.
export function searchRows<T extends { id: string }>(
  rows: T[], valid: (row: T) => boolean, key: (row: T) => string = row => row.id,
) {
  const counts = new Map<string, number>();
  for (const row of rows) {
    if (!row || typeof row.id !== "string") continue;
    const identity = key(row);
    counts.set(identity, (counts.get(identity) ?? 0) + 1);
  }
  const items = rows.filter(row => row && typeof row.id === "string" && counts.get(key(row)) === 1 && valid(row));
  return { items, withheld: rows.length - items.length };
}

// A server can omit unreadable file metadata without changing page offsets.
export function validFileCounts(page: { items: unknown[]; withheld?: number }) {
  const count = page.withheld === undefined ? 0 : page.withheld;
  return Number.isSafeInteger(count) && count >= 0 && page.items.length + count <= 20;
}
