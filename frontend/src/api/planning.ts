import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import api from "./client";
import type { RecurringFrequency } from "./recurring";

// ── Sinking funds ────────────────────────────────────────────────────────────

export type FundStatus = "complete" | "no_deadline" | "overdue" | "on_track" | "behind";

type Money = number | string;

interface FundResponse {
  id: string;
  name: string;
  account_id: string;
  account_name: string;
  target_amount: Money;
  target_date: string | null;
  start_date: string;
  allocated_amount: Money;
  notes: string | null;
  remaining: Money;
  progress_percent: number;
  required_monthly: Money | null;
  contributions_left: number | null;
  expected_allocation: Money | null;
  status: FundStatus;
}

export interface Fund
  extends Omit<
    FundResponse,
    "target_amount" | "allocated_amount" | "remaining" | "required_monthly" | "expected_allocation"
  > {
  target_amount: number;
  allocated_amount: number;
  remaining: number;
  required_monthly: number | null;
  expected_allocation: number | null;
}

export interface FundAccountSummary {
  account_id: string;
  account_name: string;
  balance: number;
  allocated: number;
  unallocated: number;
  over_allocated: boolean;
}

export interface FundsOverview {
  as_of: string;
  funds: Fund[];
  accounts: FundAccountSummary[];
  total_allocated: number;
  total_target: number;
}

export interface FundInput {
  name: string;
  account_id: string;
  target_amount: number;
  target_date: string | null;
  notes: string | null;
  initial_allocation?: number;
}

export interface ContributionInput {
  kind: "allocate" | "withdraw";
  amount: number;
  date?: string | null;
  note?: string | null;
}

export interface FundContribution {
  id: string;
  fund_id: string;
  /** Positive = allocated, negative = withdrawn. */
  amount: number;
  date: string;
  note: string | null;
  created_at: string;
}

const num = (v: Money | null): number | null => (v == null ? null : Number(v));

export function normalizeFund(f: FundResponse): Fund {
  return {
    ...f,
    target_amount: Number(f.target_amount),
    allocated_amount: Number(f.allocated_amount),
    remaining: Number(f.remaining),
    required_monthly: num(f.required_monthly),
    expected_allocation: num(f.expected_allocation),
  };
}

const fundsKey = ["funds"] as const;

function usePlanningInvalidation() {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: fundsKey });
    qc.invalidateQueries({ queryKey: ["safe-to-spend"] });
  };
}

export function useFunds() {
  return useQuery<FundsOverview>({
    queryKey: fundsKey,
    queryFn: async () => {
      const { data } = await api.get("/funds");
      return {
        as_of: data.as_of,
        funds: data.funds.map(normalizeFund),
        accounts: data.accounts.map((a: Record<string, Money> & { over_allocated: boolean }) => ({
          ...a,
          balance: Number(a.balance),
          allocated: Number(a.allocated),
          unallocated: Number(a.unallocated),
        })),
        total_allocated: Number(data.total_allocated),
        total_target: Number(data.total_target),
      };
    },
  });
}

export function useSaveFund() {
  const invalidate = usePlanningInvalidation();
  return useMutation<Fund, Error, { id?: string } & FundInput>({
    mutationFn: async ({ id, ...data }) => {
      const res = id
        ? await api.put<FundResponse>(`/funds/${id}`, {
            name: data.name,
            account_id: data.account_id,
            target_amount: data.target_amount,
            target_date: data.target_date,
            notes: data.notes,
          })
        : await api.post<FundResponse>("/funds", data);
      return normalizeFund(res.data);
    },
    onSuccess: invalidate,
  });
}

export function useDeleteFund() {
  const invalidate = usePlanningInvalidation();
  return useMutation<void, Error, string>({
    mutationFn: async (id) => {
      await api.delete(`/funds/${id}`);
    },
    onSuccess: invalidate,
  });
}

export function useContribute() {
  const invalidate = usePlanningInvalidation();
  const qc = useQueryClient();
  return useMutation<Fund, Error, { fundId: string } & ContributionInput>({
    mutationFn: async ({ fundId, ...data }) =>
      normalizeFund((await api.post<FundResponse>(`/funds/${fundId}/contributions`, data)).data),
    onSuccess: (_fund, vars) => {
      invalidate();
      qc.invalidateQueries({ queryKey: ["fund-contributions", vars.fundId] });
    },
  });
}

export function useFundContributions(fundId: string | null) {
  return useQuery<FundContribution[]>({
    queryKey: ["fund-contributions", fundId],
    enabled: fundId !== null,
    queryFn: async () => {
      const { data } = await api.get<Array<Omit<FundContribution, "amount"> & { amount: Money }>>(
        `/funds/${fundId}/contributions`,
      );
      return data.map((c) => ({ ...c, amount: Number(c.amount) }));
    },
  });
}

// ── Safe to spend ────────────────────────────────────────────────────────────

export interface SafeToSpend {
  as_of: string;
  amount: number;
  liquid_balance: number;
  fund_allocations: number;
  upcoming_bills: number;
  credit_card_due: number;
  include_credit_cards: boolean;
  next_income_date: string | null;
  window_end: string;
  bills: Array<{ name: string; account_id: string; date: string; amount: number }>;
  formula: string;
}

export function useSafeToSpend(includeCreditCards = false) {
  return useQuery<SafeToSpend>({
    queryKey: ["safe-to-spend", includeCreditCards],
    queryFn: async () =>
      (
        await api.get<SafeToSpend>("/cashflow/safe-to-spend", {
          params: { include_credit_cards: includeCreditCards },
        })
      ).data,
    placeholderData: (previous) => previous,
    refetchInterval: 60_000,
  });
}

// ── Cash-flow calendar ───────────────────────────────────────────────────────

export interface CalendarEvent {
  id: string;
  name: string;
  account_id: string;
  /** Signed: positive in, negative out. */
  amount: number;
  kind: string;
}

export interface CalendarAccountDay {
  inflow: number;
  outflow: number;
  balance: number;
  is_low: boolean;
}

export interface CalendarDay extends CalendarAccountDay {
  date: string;
  accounts: Record<string, CalendarAccountDay>;
  events: CalendarEvent[];
}

export interface CalendarAccount {
  id: string;
  name: string;
  type: string;
  color: string;
  start_balance: number;
  low_balance_threshold: number | null;
  in_total: boolean;
  min_balance: number;
  min_balance_date: string;
  first_low_date: string | null;
}

export interface CashFlowCalendar {
  start: string;
  end: string;
  start_balance: number;
  min_balance: number;
  min_balance_date: string;
  accounts: CalendarAccount[];
  days: CalendarDay[];
}

export function useCashFlowCalendar(days: number) {
  return useQuery<CashFlowCalendar>({
    queryKey: ["cashflow-calendar", days],
    queryFn: async () =>
      (await api.get<CashFlowCalendar>("/cashflow/calendar", { params: { days } })).data,
  });
}

export function useSetLowBalanceThreshold() {
  const qc = useQueryClient();
  return useMutation<void, Error, { accountId: string; threshold: number | null }>({
    mutationFn: async ({ accountId, threshold }) => {
      await api.put(`/cashflow/thresholds/${accountId}`, { threshold });
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["cashflow-calendar"] }),
  });
}

// ── What-if scenarios ────────────────────────────────────────────────────────

export type Direction = "expense" | "income";

export type Adjustment =
  | { type: "income_change"; recurring_item_id: string; new_amount: number; start_date: string }
  | { type: "remove_recurring"; recurring_item_id: string; start_date: string | null }
  | {
      type: "one_off";
      name: string;
      account_id: string;
      amount: number;
      direction: Direction;
      date: string;
    }
  | {
      type: "add_recurring";
      name: string;
      account_id: string;
      amount: number;
      direction: Direction;
      frequency: RecurringFrequency;
      start_date: string;
      end_date: string | null;
    }
  | {
      type: "extra_loan_payment";
      loan_account_id: string;
      amount: number;
      frequency: "once" | "monthly";
      start_date: string;
      source_account_id: string | null;
    };

export type AdjustmentType = Adjustment["type"];

export interface Scenario {
  id: string;
  name: string;
  description: string | null;
  adjustments: Adjustment[];
}

export interface ScenarioInput {
  name: string;
  description: string | null;
  adjustments: Adjustment[];
}

export interface ProjectionPoint {
  date: string;
  baseline_liquid: number;
  scenario_liquid: number;
  baseline_net_worth: number;
  scenario_net_worth: number;
}

export interface ProjectionLoan {
  account_id: string;
  name: string;
  baseline_payoff_date: string | null;
  scenario_payoff_date: string | null;
  months_saved: number;
  baseline_interest: number;
  scenario_interest: number;
  interest_saved: number;
}

export interface ScenarioProjection {
  start: string;
  end: string;
  months: number;
  points: ProjectionPoint[];
  summary: {
    liquid_baseline: number;
    liquid_scenario: number;
    liquid_delta: number;
    net_worth_baseline: number;
    net_worth_scenario: number;
    net_worth_delta: number;
    min_liquid_baseline: number;
    min_liquid_baseline_date: string;
    min_liquid_scenario: number;
    min_liquid_scenario_date: string;
  };
  loans: ProjectionLoan[];
}

/** Decimals arrive as strings; the editor and the engine both want numbers. */
export function normalizeAdjustment(a: Adjustment): Adjustment {
  if (a.type === "income_change") return { ...a, new_amount: Number(a.new_amount) };
  if (a.type === "remove_recurring") return a;
  return { ...a, amount: Number(a.amount) };
}

const scenariosKey = ["scenarios"] as const;

export function useScenarios() {
  return useQuery<Scenario[]>({
    queryKey: scenariosKey,
    queryFn: async () =>
      (await api.get<Scenario[]>("/scenarios")).data.map((s) => ({
        ...s,
        adjustments: s.adjustments.map(normalizeAdjustment),
      })),
  });
}

export function useSaveScenario() {
  const qc = useQueryClient();
  return useMutation<Scenario, Error, { id?: string } & ScenarioInput>({
    mutationFn: async ({ id, ...data }) =>
      (id ? await api.put<Scenario>(`/scenarios/${id}`, data) : await api.post<Scenario>("/scenarios", data))
        .data,
    onSuccess: () => qc.invalidateQueries({ queryKey: scenariosKey }),
  });
}

export function useDeleteScenario() {
  const qc = useQueryClient();
  return useMutation<void, Error, string>({
    mutationFn: async (id) => {
      await api.delete(`/scenarios/${id}`);
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: scenariosKey }),
  });
}

export interface ScenarioProjectionOptions {
  includeExtraExpenses?: boolean;
  includeBudgets?: boolean;
  excludeOverlappingBudgets?: boolean;
}

/** Baseline vs. the given adjustments. Read-only on the server. */
export function useScenarioProjection(
  adjustments: Adjustment[],
  months: number,
  options: ScenarioProjectionOptions = {},
) {
  const includeExtraExpenses = Boolean(options.includeExtraExpenses);
  const includeBudgets = Boolean(options.includeBudgets);
  const excludeOverlappingBudgets = includeBudgets && Boolean(options.excludeOverlappingBudgets);
  return useQuery<ScenarioProjection>({
    queryKey: [
      "scenario-projection",
      months,
      adjustments,
      includeExtraExpenses,
      includeBudgets,
      excludeOverlappingBudgets,
    ],
    queryFn: async () =>
      (
        await api.post<ScenarioProjection>("/scenarios/project", {
          adjustments,
          months,
          include_extra_expenses: includeExtraExpenses,
          include_budgets: includeBudgets,
          exclude_overlapping_budgets: excludeOverlappingBudgets,
        })
      ).data,
    placeholderData: (previous) => previous,
  });
}
