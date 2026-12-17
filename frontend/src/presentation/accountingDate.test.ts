import { describe, expect, it } from "vitest";
import { accountingDate, addCalendarDays, startOfAccountingDay } from "./accountingDate";

describe("accounting calendar", () => {
  it("uses the company day at the UTC year boundary", () => {
    const now = Date.parse("2027-01-01T03:00:00Z");
    expect(accountingDate("America/New_York", now)).toBe("2026-12-31");
    expect(accountingDate("Asia/Tokyo", now)).toBe("2027-01-01");
    expect(addCalendarDays("2026-12-31", 30)).toBe("2027-01-30");
  });

  it("uses the next local midnight as the exclusive end of an audit day", () => {
    const start = (value: string) => startOfAccountingDay(value, "America/New_York");
    expect(start("2026-03-08")).toBe("2026-03-08T05:00:00.000Z");
    expect(start("2026-03-09")).toBe("2026-03-09T04:00:00.000Z");
    expect(start("2026-11-01")).toBe("2026-11-01T04:00:00.000Z");
    expect(start("2026-11-02")).toBe("2026-11-02T05:00:00.000Z");
    expect(start("")).toBe("");
    expect(startOfAccountingDay("2011-12-30", "Pacific/Apia")).toBe("");
  });
});
