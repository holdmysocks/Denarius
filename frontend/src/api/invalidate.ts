import type { QueryClient } from "@tanstack/react-query";

/**
 * Query keys of figures computed on the server from transactions, recurring
 * items and account balances. Anything that changes one of those must
 * invalidate them, or the dashboard and planning pages show stale numbers.
 */
export const DERIVED_FIGURE_KEYS = [
  "safe-to-spend",
  "cashflow-calendar",
  "funds",
  "subscriptions",
  "scenario-projection",
] as const;

export function invalidateDerivedFigures(qc: QueryClient): void {
  for (const key of DERIVED_FIGURE_KEYS) {
    qc.invalidateQueries({ queryKey: [key] });
  }
}
