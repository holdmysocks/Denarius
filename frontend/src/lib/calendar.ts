/** Pure helpers for laying ISO dates (YYYY-MM-DD) out as month grids. */

export interface MonthGrid<T> {
  /** YYYY-MM */
  key: string;
  label: string;
  /** Rows of seven cells, Sunday first. `null` pads before the 1st / after the last day. */
  weeks: Array<Array<{ date: string; day: number; item: T | null } | null>>;
}

const MONTHS = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

function pad(n: number): string {
  return String(n).padStart(2, "0");
}

/** Days in a month; `month` is 1-12. */
export function daysInMonth(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

/** 0 = Sunday. Computed in UTC so the viewer's timezone can never shift it. */
export function weekdayOf(isoDate: string): number {
  const [y, m, d] = isoDate.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).getUTCDay();
}

/**
 * One grid per calendar month touched by `items`, each showing the whole
 * month; days without an item (outside the projected range) carry `null`.
 */
export function buildMonthGrids<T extends { date: string }>(items: T[]): MonthGrid<T>[] {
  const byDate = new Map(items.map((item) => [item.date, item]));
  const monthKeys = [...new Set(items.map((item) => item.date.slice(0, 7)))].sort();

  return monthKeys.map((key) => {
    const [year, month] = key.split("-").map(Number);
    const cells: MonthGrid<T>["weeks"][number] = [];
    for (let i = 0; i < weekdayOf(`${key}-01`); i++) cells.push(null);
    for (let day = 1; day <= daysInMonth(year, month); day++) {
      const date = `${key}-${pad(day)}`;
      cells.push({ date, day, item: byDate.get(date) ?? null });
    }
    while (cells.length % 7 !== 0) cells.push(null);

    const weeks: MonthGrid<T>["weeks"] = [];
    for (let i = 0; i < cells.length; i += 7) weeks.push(cells.slice(i, i + 7));
    return { key, label: `${MONTHS[month - 1]} ${year}`, weeks };
  });
}

/** "$1.2k" style figure for cramped calendar cells. */
export function compactCurrency(amount: number): string {
  const sign = amount < 0 ? "-" : "";
  const abs = Math.abs(amount);
  if (abs >= 1_000_000) return `${sign}$${(abs / 1_000_000).toFixed(1)}M`;
  if (abs >= 100_000) return `${sign}$${Math.round(abs / 1000)}k`;
  if (abs >= 1000) return `${sign}$${(abs / 1000).toFixed(1)}k`;
  return `${sign}$${Math.round(abs)}`;
}
