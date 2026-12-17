// Calendar arithmetic uses UTC only as a representation of an ISO date.
// Local days can be shorter or longer than 24 hours.
function formatter(timeZone = "UTC") {
  return new Intl.DateTimeFormat("en-US", {
    timeZone, calendar: "iso8601", numberingSystem: "latn",
    year: "numeric", month: "2-digit", day: "2-digit",
  });
}

function isoDay(format: Intl.DateTimeFormat, instant: number) {
  const parts = format.formatToParts(instant);
  return ["year", "month", "day"]
    .map((field) => parts.find(({ type }) => type === field)!.value)
    .join("-");
}

export function accountingDate(timeZone?: string, instant = Date.now()) {
  return isoDay(formatter(timeZone), instant);
}

export function addCalendarDays(date: string, days: number) {
  const cursor = new Date(date + "T00:00:00Z");
  cursor.setUTCDate(cursor.getUTCDate() + days);
  return cursor.toISOString().slice(0, 10);
}

// Find the first instant of this civil date, including zones where midnight
// is skipped or repeated. A completely skipped calendar day is invalid.
export function startOfAccountingDay(date: string, timeZone?: string) {
  const format = formatter(timeZone);
  const center = Date.parse(date + "T00:00:00Z");
  let left = center - 86_400_000;
  let right = center + 86_400_000;
  while (left < right) {
    const middle = Math.floor((left + right) / 2);
    if (isoDay(format, middle) < date) left = middle + 1;
    else right = middle;
  }
  if (!Number.isFinite(left) || isoDay(format, left) !== date) return "";
  return new Date(left).toISOString();
}
