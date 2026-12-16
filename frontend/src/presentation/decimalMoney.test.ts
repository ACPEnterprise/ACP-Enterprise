import { describe, expect, it } from "vitest";
import { exactMoney, isZeroDecimalMoney, sumDecimalMoney } from "./decimalMoney";

describe("decimal money presentation", () => {
  it("sums financial decimals without binary floating-point variance", () => {
    expect(sumDecimalMoney(["0.10", "0.20", "1000000000000000.01"]))
      .toBe("1000000000000000.31");
  });

  it("retains source precision and signs", () => {
    expect(sumDecimalMoney(["1.0050", "-0.0050"])).toBe("1.0000");
    expect(exactMoney("-12.5", "USD")).toBe("USD -12.50");
  });

  it("rejects malformed values instead of coercing them", () => {
    expect(() => sumDecimalMoney(["NaN"])).toThrow("Invalid decimal money value");
  });

  it("checks zero without numeric coercion", () => {
    expect(isZeroDecimalMoney("-0.0000")).toBe(true);
    expect(isZeroDecimalMoney("0.0001")).toBe(false);
  });
});
