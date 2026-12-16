const DECIMAL = /^(-?)(\d+)(?:\.(\d+))?$/;

type ParsedDecimal = { units: bigint; scale: number };

function parseDecimal(value: string): ParsedDecimal {
  const match = DECIMAL.exec(value.trim());
  if (!match) throw new Error("Invalid decimal money value");
  const fraction = match[3] ?? "";
  const magnitude = BigInt(`${match[2]}${fraction}`);
  return {
    units: match[1] === "-" ? -magnitude : magnitude,
    scale: fraction.length,
  };
}

function scaledUnits(value: ParsedDecimal, scale: number): bigint {
  return value.units * 10n ** BigInt(scale - value.scale);
}

export function sumDecimalMoney(values: readonly string[]): string {
  const parsed = values.map(parseDecimal);
  const scale = Math.max(2, ...parsed.map((value) => value.scale));
  const total = parsed.reduce(
    (sum, value) => sum + scaledUnits(value, scale),
    0n,
  );
  const sign = total < 0n ? "-" : "";
  const digits = (total < 0n ? -total : total).toString().padStart(scale + 1, "0");
  return `${sign}${digits.slice(0, -scale)}.${digits.slice(-scale)}`;
}

export function exactMoney(value: string, currency: string): string {
  return `${currency} ${sumDecimalMoney([value])}`;
}
