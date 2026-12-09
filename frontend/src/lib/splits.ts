import { splitRemainingCents, type TransactionSplitInput } from "@/api/transactions";

/** One row of the split editor; amounts stay as typed until saved. */
export interface SplitRow {
  category_id: string;
  amount: string;
}

export const emptySplitRow = (): SplitRow => ({ category_id: "", amount: "" });

const toNumber = (value: string) => {
  const parsed = parseFloat(value);
  return Number.isFinite(parsed) ? parsed : 0;
};

/** Cents still to allocate (negative = over-allocated). */
export function splitRemaining(total: string, rows: SplitRow[]): number {
  return splitRemainingCents(toNumber(total), rows.map((row) => toNumber(row.amount)));
}

/** Why the split cannot be saved yet, or null when it is valid. */
export function splitError(total: string, rows: SplitRow[]): string | null {
  if (rows.length < 2) return "A split needs at least two categories.";
  if (rows.some((row) => !row.category_id)) return "Choose a category for every split.";
  if (rows.some((row) => toNumber(row.amount) <= 0)) return "Every split needs an amount above zero.";
  const remaining = splitRemaining(total, rows);
  if (remaining !== 0) {
    const amount = (Math.abs(remaining) / 100).toFixed(2);
    return remaining > 0
      ? `Splits are ${amount} short of the total.`
      : `Splits are ${amount} over the total.`;
  }
  return null;
}

export function toSplitInputs(rows: SplitRow[]): TransactionSplitInput[] {
  return rows.map((row) => ({
    category_id: row.category_id,
    amount: Math.round(toNumber(row.amount) * 100) / 100,
  }));
}
