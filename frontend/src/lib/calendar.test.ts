import { describe, expect, it } from "vitest";

import { buildMonthGrids, compactCurrency, daysInMonth, weekdayOf } from "./calendar";

describe("daysInMonth", () => {
  it("knows month lengths and leap years", () => {
    expect(daysInMonth(2027, 2)).toBe(28);
    expect(daysInMonth(2028, 2)).toBe(29);
    expect(daysInMonth(2100, 2)).toBe(28);
    expect(daysInMonth(2026, 12)).toBe(31);
    expect(daysInMonth(2027, 4)).toBe(30);
  });
});

describe("weekdayOf", () => {
  it("returns the weekday of the calendar date regardless of local timezone", () => {
    expect(weekdayOf("2026-12-09")).toBe(3); // Wednesday
    expect(weekdayOf("2027-01-01")).toBe(5); // Friday
    expect(weekdayOf("2028-02-29")).toBe(2); // Tuesday
  });
});

describe("buildMonthGrids", () => {
  const range = (start: string, count: number) => {
    const [y, m, d] = start.split("-").map(Number);
    return Array.from({ length: count }, (_, i) => ({
      date: new Date(Date.UTC(y, m - 1, d + i)).toISOString().slice(0, 10),
      n: i,
    }));
  };

  it("builds one full grid per month spanned, across a year end", () => {
    const grids = buildMonthGrids(range("2026-12-09", 60));
    expect(grids.map((g) => g.label)).toEqual(["December 2026", "January 2027", "February 2027"]);

    const december = grids[0].weeks.flat();
    expect(december.length % 7).toBe(0);
    // 1 Dec 2026 is a Tuesday: two leading blanks.
    expect(december.slice(0, 3).map((c) => c?.day ?? null)).toEqual([null, null, 1]);
    expect(december.find((c) => c?.day === 8)?.item).toBeNull(); // before the range
    expect(december.find((c) => c?.day === 9)?.item).toEqual({ date: "2026-12-09", n: 0 });
    expect(december.filter(Boolean)).toHaveLength(31);

    const february = grids[2].weeks.flat();
    expect(february.find((c) => c?.day === 6)?.item?.n).toBe(59);
    expect(february.find((c) => c?.day === 7)?.item).toBeNull(); // after the range
  });

  it("includes 29 February in a leap year", () => {
    const grids = buildMonthGrids(range("2028-02-01", 30));
    const days = grids[0].weeks.flat().filter(Boolean);
    expect(days).toHaveLength(29);
    expect(grids).toHaveLength(2);
    expect(grids[1].label).toBe("March 2028");
  });

  it("returns nothing for no days", () => {
    expect(buildMonthGrids([])).toEqual([]);
  });
});

describe("compactCurrency", () => {
  it("shortens large figures and keeps the sign", () => {
    expect(compactCurrency(0)).toBe("$0");
    expect(compactCurrency(842.4)).toBe("$842");
    expect(compactCurrency(1250)).toBe("$1.3k");
    expect(compactCurrency(-1250)).toBe("-$1.3k");
    expect(compactCurrency(10_260)).toBe("$10.3k");
    expect(compactCurrency(248_300)).toBe("$248k");
    expect(compactCurrency(2_400_000)).toBe("$2.4M");
  });
});
