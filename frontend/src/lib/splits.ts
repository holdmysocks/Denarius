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

export type SplitStatus =
  /** The total is positive, every row has a positive amount and they add up. */
  | { kind: "complete" }
  /** Nothing meaningful to report yet: no total, or the sum fits but a row is still blank. */
  | { kind: "incomplete"; hint: string }
  | { kind: "short"; cents: number }
  | { kind: "over"; cents: number };

/** Where the allocation stands, for the editor's running status line. */
export function splitStatus(total: string, rows: SplitRow[]): SplitStatus {
  if (toNumber(total) <= 0) return { kind: "incomplete", hint: "Enter the transaction amount first" };
  const remaining = splitRemaining(total, rows);
  if (remaining > 0) return { kind: "short", cents: remaining };
  if (remaining < 0) return { kind: "over", cents: -remaining };
  if (rows.some((row) => toNumber(row.amount) <= 0)) {
    return { kind: "incomplete", hint: "Enter an amount for every split" };
  }
  return { kind: "complete" };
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
