import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { invalidateDerivedFigures } from "./invalidate";
import api from "./client";
import type { RecurringCreateInput, RecurringFrequency, RecurringItemOut, RecurringType } from "./recurring";

export interface PriceDrift {
  old_amount: number;
  new_amount: number;
  change: number;
  percent_change: number;
  annual_impact: number;
  direction: "increase" | "decrease";
  since_date: string;
  occurrences: number;
  previous_amount: number | null;
}

export interface SubscriptionCost {
  id: string;
  name: string;
  type: RecurringType;
  frequency: RecurringFrequency;
  amount: number;
  monthly_cost: number;
  yearly_cost: number;
  next_due_date: string;
  category_id: string | null;
  drift: PriceDrift | null;
}

export interface SubscriptionOverview {
  total_monthly: number;
  total_yearly: number;
  drift_count: number;
  items: SubscriptionCost[];
}

export interface SubscriptionSuggestion {
  key: string;
  name: string;
  frequency: RecurringFrequency;
  typical_amount: number;
  last_amount: number;
  last_date: string;
  next_expected_date: string;
  occurrences: number;
  monthly_cost: number;
  yearly_cost: number;
  account_id: string | null;
  category_id: string | null;
  expense_account_id: string | null;
  category_conflict: boolean;
}

export interface Dismissal {
  id: string;
  kind: "drift" | "suggestion";
  key: string;
  label: string | null;
  recurring_item_id: string | null;
  created_at: string;
}

export type SuggestionCreateInput = RecurringCreateInput & { key: string };

/** "+12.5%" / "-3%": signed, without trailing ".0". */
export function formatPercentChange(percent: number): string {
  const rounded = Math.round(percent * 10) / 10;
  return `${rounded > 0 ? "+" : ""}${rounded}%`;
}

/** Tidy a bank-style description into a name: "NETFLIX.COM *4821" -> "Netflix.com". */
export function suggestionDisplayName(raw: string): string {
  const words = raw
    .split(/\s+/)
    .filter((w) => w && !/\d/.test(w) && /[a-z]/i.test(w))
    .map((w) => (w.length > 3 && w === w.toUpperCase() ? w.charAt(0) + w.slice(1).toLowerCase() : w));
  return (words.join(" ") || raw.trim()).slice(0, 100);
}

/** Pre-filled recurring item for a suggestion; account_id is "" when the suggestion has none. */
export function suggestionToCreateInput(s: SubscriptionSuggestion): SuggestionCreateInput {
  const name = suggestionDisplayName(s.name);
  return {
    key: s.key,
    name,
    amount: s.last_amount,
    type: "subscription",
    frequency: s.frequency,
    next_due_date: s.next_expected_date,
    account_id: s.account_id ?? "",
    category_id: s.category_id,
    expense_account_id: s.expense_account_id,
    auto_match: true,
    // Commas separate keywords and * ? are wildcards in keyword_match.
    keyword_match: name.replace(/[,*?]/g, " ").replace(/\s+/g, " ").trim(),
  };
}

/** Drift per recurring item id, for badges on the item cards. */
export function driftByItem(overview: SubscriptionOverview | undefined): Map<string, PriceDrift> {
  const map = new Map<string, PriceDrift>();
  for (const item of overview?.items ?? []) {
    if (item.drift) map.set(item.id, item.drift);
  }
  return map;
}

function invalidateAll(qc: QueryClient) {
  qc.invalidateQueries({ queryKey: ["recurring"] });
  // Accepting a price change or adding an item moves the projections too.
  invalidateDerivedFigures(qc);
}

export function useSubscriptionOverview() {
  return useQuery<SubscriptionOverview>({
    queryKey: ["subscriptions", "overview"],
    queryFn: () => api.get<SubscriptionOverview>("/subscriptions/overview").then((r) => r.data),
  });
}

export function useSubscriptionSuggestions() {
  return useQuery<SubscriptionSuggestion[]>({
    queryKey: ["subscriptions", "suggestions"],
    queryFn: () => api.get<SubscriptionSuggestion[]>("/subscriptions/suggestions").then((r) => r.data),
  });
}

export function useDismissals(enabled: boolean) {
  return useQuery<Dismissal[]>({
    queryKey: ["subscriptions", "dismissals"],
    queryFn: () => api.get<Dismissal[]>("/subscriptions/dismissals").then((r) => r.data),
    enabled,
  });
}

export function useAcceptDrift() {
  const qc = useQueryClient();
  return useMutation<RecurringItemOut, Error, string>({
    mutationFn: (itemId) =>
      api.post<RecurringItemOut>(`/subscriptions/drift/${itemId}/accept`).then((r) => r.data),
    onSuccess: () => {
      invalidateAll(qc);
      qc.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });
}

export function useDismissDrift() {
  const qc = useQueryClient();
  return useMutation<void, Error, string>({
    mutationFn: async (itemId) => {
      await api.post(`/subscriptions/drift/${itemId}/dismiss`);
    },
    onSuccess: () => invalidateAll(qc),
  });
}

export function useIgnoreSuggestion() {
  const qc = useQueryClient();
  return useMutation<void, Error, string>({
    mutationFn: async (key) => {
      await api.post("/subscriptions/suggestions/ignore", { key });
    },
    onSuccess: () => invalidateAll(qc),
  });
}

export function useCreateFromSuggestion() {
  const qc = useQueryClient();
  return useMutation<RecurringItemOut, Error, SuggestionCreateInput>({
    mutationFn: (data) =>
      api.post<RecurringItemOut>("/subscriptions/suggestions/create", data).then((r) => r.data),
    onSuccess: () => {
      invalidateAll(qc);
      qc.invalidateQueries({ queryKey: ["transactions"] });
      qc.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });
}

export function useRestoreDismissal() {
  const qc = useQueryClient();
  return useMutation<void, Error, string>({
    mutationFn: async (id) => {
      await api.delete(`/subscriptions/dismissals/${id}`);
    },
    onSuccess: () => invalidateAll(qc),
  });
}
