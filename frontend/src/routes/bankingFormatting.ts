export function money(value: string | null, currency = "USD") {
  if (value === null) return "Unavailable";
  const match = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(value);
  if (!match) return "Invalid amount";
  const [, sign, whole, fraction = ""] = match;
  const parts = new Intl.NumberFormat(undefined, {
    style: "currency",
    currency,
  }).formatToParts(BigInt(whole));
  const rendered = parts
    .map((part) =>
      part.type === "fraction" ? fraction.padEnd(2, "0") : part.value,
    )
    .join("");
  return sign ? `-${rendered}` : rendered;
}
