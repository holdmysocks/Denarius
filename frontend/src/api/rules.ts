import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import api from "./client";
import type { CategoryOut } from "./categories";

export type RuleMatchType = "contains" | "equals" | "starts_with";

export const MATCH_TYPE_LABELS: Record<RuleMatchType, string> = {
  contains: "contains",
  equals: "is exactly",
  starts_with: "starts with",
};

export interface RuleOut {
  id: string;
  name: string | null;
  match_type: RuleMatchType;
  pattern: string;
  amount_min: number | null;
  amount_max: number | null;
  category_id: string;
  account_id: string | null;
  expense_account_id: string | null;
  priority: number;
  is_enabled: boolean;
  category: CategoryOut | null;
  account_name: string | null;
  expense_account_name: string | null;
}

export interface RuleInput {
  name?: string | null;
  match_type: RuleMatchType;
  pattern: string;
  amount_min?: number | null;
  amount_max?: number | null;
  category_id: string;
  account_id?: string | null;
  expense_account_id?: string | null;
  is_enabled?: boolean;
}

export interface RuleMatch {
  rule_id: string;
  category_id: string;
  account_id: string | null;
  expense_account_id: string | null;
}

const rulesKey = ["rules"] as const;

export function useRules() {
  return useQuery<RuleOut[]>({
    queryKey: rulesKey,
    queryFn: () => api.get<RuleOut[]>("/rules").then((r) => r.data),
  });
}

function useRuleMutation<TInput, TResult = RuleOut>(run: (input: TInput) => Promise<TResult>) {
  const qc = useQueryClient();
  return useMutation<TResult, Error, TInput>({
    mutationFn: run,
    onSuccess: () => qc.invalidateQueries({ queryKey: rulesKey }),
  });
}

export function useCreateRule() {
  return useRuleMutation<RuleInput>((data) => api.post<RuleOut>("/rules", data).then((r) => r.data));
}

export function useUpdateRule() {
  return useRuleMutation<{ id: string; data: Partial<RuleInput> }>(({ id, data }) =>
    api.put<RuleOut>(`/rules/${id}`, data).then((r) => r.data),
  );
}

export function useDeleteRule() {
  return useRuleMutation<string, void>((id) => api.delete(`/rules/${id}`).then(() => undefined));
}

export function useReorderRules() {
  return useRuleMutation<string[], void>((ids) =>
    api.post("/rules/reorder", { ids }).then(() => undefined),
  );
}

/** How many uncategorised transactions the rules (or one rule) would categorise. */
export function useApplyPreview(ruleId: string | null, enabled: boolean) {
  return useQuery<{ count: number }>({
    queryKey: [...rulesKey, "apply-preview", ruleId],
    queryFn: () =>
      api
        .get<{ count: number }>("/rules/apply-preview", { params: ruleId ? { rule_id: ruleId } : {} })
        .then((r) => r.data),
    enabled,
    staleTime: 0,
    gcTime: 0,
  });
}

export function useApplyRules() {
  const qc = useQueryClient();
  return useMutation<{ count: number }, Error, string | null>({
    mutationFn: (ruleId) =>
      api
        .post<{ count: number }>("/rules/apply", null, { params: ruleId ? { rule_id: ruleId } : {} })
        .then((r) => r.data),
    onSuccess: () => {
      for (const key of ["transactions", "dashboard", "budgets", "reports", "rules"]) {
        qc.invalidateQueries({ queryKey: [key] });
      }
    },
  });
}

/** What the rules would fill in for a transaction being typed, or null. */
export function useRuleMatch(description: string, amount: number | null, type: "expense" | "income") {
  const text = description.trim();
  return useQuery<RuleMatch | null>({
    queryKey: [...rulesKey, "match", text.toLowerCase(), amount, type],
    queryFn: () =>
      api
        .post<RuleMatch | null>("/rules/match", { description: text, amount, type })
        .then((r) => r.data ?? null),
    enabled: text.length > 0,
    staleTime: 30_000,
  });
}
