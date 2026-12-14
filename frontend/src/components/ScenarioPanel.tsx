import { useMemo, useState } from "react";
import { Pencil, Plus, Trash2, X } from "lucide-react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useAccounts, type AccountOut } from "@/api/accounts";
import { useRecurring, type RecurringFrequency, type RecurringItemOut } from "@/api/recurring";
import {
  useDeleteScenario,
  useSaveScenario,
  useScenarioProjection,
  useScenarios,
  type Adjustment,
  type AdjustmentType,
  type Scenario,
} from "@/api/planning";
import { useSettingsStore } from "@/store/settingsStore";
import { cn, formatCurrency, formatDate, todayString } from "@/lib/utils";

const BASELINE = "baseline";
const NO_ADJUSTMENTS: Adjustment[] = [];

const TYPE_LABELS: Record<AdjustmentType, string> = {
  extra_loan_payment: "Extra mortgage / loan payment",
  income_change: "Change a recurring amount",
  one_off: "One-off purchase or windfall",
  add_recurring: "New recurring item",
  remove_recurring: "Remove a recurring item",
};

const FREQUENCIES: Array<[RecurringFrequency, string]> = [
  ["weekly", "Weekly"],
  ["biweekly", "Every 2 weeks"],
  ["monthly", "Monthly"],
  ["quarterly", "Quarterly"],
  ["semiannually", "Twice a year"],
  ["annually", "Yearly"],
];

const CASH_TYPES = new Set(["checking", "savings", "cash", "credit_card"]);
const LOAN_TYPES = new Set(["mortgage", "loan"]);

function signed(amount: number): string {
  return `${amount > 0 ? "+" : amount < 0 ? "−" : ""}${formatCurrency(Math.abs(amount))}`;
}

function monthLabel(iso: string): string {
  const [y, m] = iso.split("-");
  return new Date(Number(y), Number(m) - 1).toLocaleDateString("en-US", { month: "short", year: "2-digit" });
}

export function describeAdjustment(
  a: Adjustment,
  accounts: Map<string, string>,
  items: Map<string, string>,
): string {
  switch (a.type) {
    case "extra_loan_payment":
      return `${formatCurrency(a.amount)} extra ${a.frequency === "monthly" ? "every month" : "once"} on ${
        accounts.get(a.loan_account_id) ?? "a loan"
      } from ${formatDate(a.start_date)}${
        a.source_account_id ? `, paid from ${accounts.get(a.source_account_id) ?? "an account"}` : ""
      }`;
    case "income_change":
      return `${items.get(a.recurring_item_id) ?? "A recurring item"} becomes ${formatCurrency(a.new_amount)} from ${formatDate(a.start_date)}`;
    case "remove_recurring":
      return `${items.get(a.recurring_item_id) ?? "A recurring item"} stops${a.start_date ? ` from ${formatDate(a.start_date)}` : " now"}`;
    case "one_off":
      return `${a.name}: ${a.direction === "income" ? "+" : "−"}${formatCurrency(a.amount)} on ${formatDate(a.date)} (${accounts.get(a.account_id) ?? "account"})`;
    case "add_recurring":
      return `${a.name}: ${a.direction === "income" ? "+" : "−"}${formatCurrency(a.amount)} ${a.frequency} from ${formatDate(a.start_date)}${
        a.end_date ? ` to ${formatDate(a.end_date)}` : ""
      } (${accounts.get(a.account_id) ?? "account"})`;
  }
}

interface Draft {
  type: AdjustmentType;
  name: string;
  amount: string;
  date: string;
  end_date: string;
  account_id: string;
  loan_account_id: string;
  source_account_id: string;
  recurring_item_id: string;
  direction: "expense" | "income";
  frequency: RecurringFrequency;
  loan_frequency: "once" | "monthly";
}

/** Returns the adjustment, or a message saying what is missing. */
function draftToAdjustment(d: Draft): Adjustment | string {
  const amount = parseFloat(d.amount);
  const needsAmount = d.type !== "remove_recurring";
  if (needsAmount && (!Number.isFinite(amount) || amount < 0 || (amount === 0 && d.type !== "income_change"))) {
    return "Enter an amount greater than zero.";
  }
  if (!d.date && d.type !== "remove_recurring") return "Choose a date.";
  switch (d.type) {
    case "extra_loan_payment":
      if (!d.loan_account_id) return "Choose the loan.";
      return {
        type: d.type,
        loan_account_id: d.loan_account_id,
        amount,
        frequency: d.loan_frequency,
        start_date: d.date,
        source_account_id: d.source_account_id || null,
      };
    case "income_change":
      if (!d.recurring_item_id) return "Choose the recurring item.";
      return { type: d.type, recurring_item_id: d.recurring_item_id, new_amount: amount, start_date: d.date };
    case "remove_recurring":
      if (!d.recurring_item_id) return "Choose the recurring item.";
      return { type: d.type, recurring_item_id: d.recurring_item_id, start_date: d.date || null };
    case "one_off":
      if (!d.name.trim()) return "Give it a name.";
      if (!d.account_id) return "Choose the account.";
      return { type: d.type, name: d.name.trim(), account_id: d.account_id, amount, direction: d.direction, date: d.date };
    case "add_recurring":
      if (!d.name.trim()) return "Give it a name.";
      if (!d.account_id) return "Choose the account.";
      if (d.end_date && d.end_date < d.date) return "The end date is before the start date.";
      return {
        type: d.type,
        name: d.name.trim(),
        account_id: d.account_id,
        amount,
        direction: d.direction,
        frequency: d.frequency,
        start_date: d.date,
        end_date: d.end_date || null,
      };
  }
}

function PickAccount({
  label,
  value,
  onChange,
  accounts,
  optional,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  accounts: AccountOut[];
  optional?: string;
}) {
  return (
    <div className="space-y-1">
      <Label>{label}</Label>
      <Select value={value || (optional ? "none" : "")} onValueChange={(v) => onChange(v === "none" ? "" : v)}>
        <SelectTrigger>
          <SelectValue placeholder="Choose" />
        </SelectTrigger>
        <SelectContent>
          {optional && <SelectItem value="none">{optional}</SelectItem>}
          {accounts.map((a) => (
            <SelectItem key={a.id} value={a.id}>
              {a.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

function ScenarioEditor({
  scenario,
  accounts,
  items,
  today,
  onClose,
  onSaved,
}: {
  scenario: Scenario | null;
  accounts: AccountOut[];
  items: RecurringItemOut[];
  today: string;
  onClose: () => void;
  onSaved: (s: Scenario) => void;
}) {
  const save = useSaveScenario();
  const cashAccounts = accounts.filter((a) => CASH_TYPES.has(a.type));
  const loanAccounts = accounts.filter((a) => LOAN_TYPES.has(a.type));

  const [name, setName] = useState(scenario?.name ?? "");
  const [adjustments, setAdjustments] = useState<Adjustment[]>(scenario?.adjustments ?? []);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>({
    type: loanAccounts.length > 0 ? "extra_loan_payment" : "one_off",
    name: "",
    amount: "",
    date: today,
    end_date: "",
    account_id: cashAccounts[0]?.id ?? "",
    loan_account_id: loanAccounts[0]?.id ?? "",
    source_account_id: cashAccounts[0]?.id ?? "",
    recurring_item_id: "",
    direction: "expense",
    frequency: "monthly",
    loan_frequency: "monthly",
  });
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => setDraft((d) => ({ ...d, [key]: value }));

  const accountNames = new Map(accounts.map((a) => [a.id, a.name]));
  const itemNames = new Map(items.map((i) => [i.id, i.name]));

  function addAdjustment() {
    const result = draftToAdjustment(draft);
    if (typeof result === "string") return setError(result);
    setError(null);
    setAdjustments((list) => [...list, result]);
    setDraft((d) => ({ ...d, name: "", amount: "" }));
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) return setError("Give the scenario a name.");
    if (adjustments.length === 0) return setError("Add at least one adjustment.");
    setError(null);
    try {
      onSaved(
        await save.mutateAsync({
          id: scenario?.id,
          name: name.trim(),
          description: scenario?.description ?? null,
          adjustments,
        }),
      );
    } catch {
      setError("Failed to save. Please try again.");
    }
  }

  const usesItem = draft.type === "income_change" || draft.type === "remove_recurring";
  const usesNewFlow = draft.type === "one_off" || draft.type === "add_recurring";

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-[95vw] sm:max-w-lg max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{scenario ? "Edit scenario" : "New scenario"}</DialogTitle>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          {error && (
            <div className="rounded-md bg-destructive/10 border border-destructive/30 text-destructive text-sm px-3 py-2">
              {error}
            </div>
          )}
          <div className="space-y-1">
            <Label htmlFor="scenario-name">Name</Label>
            <Input id="scenario-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Pay the mortgage down faster" maxLength={100} />
          </div>

          <div className="space-y-1">
            <Label>Adjustments</Label>
            {adjustments.length === 0 ? (
              <p className="text-sm text-muted-foreground">None yet — add one below.</p>
            ) : (
              <ul className="space-y-1">
                {adjustments.map((a, i) => (
                  <li key={i} className="flex items-start gap-2 rounded-md border px-2.5 py-1.5 text-sm">
                    <span className="flex-1">{describeAdjustment(a, accountNames, itemNames)}</span>
                    <button
                      type="button"
                      onClick={() => setAdjustments((list) => list.filter((_, j) => j !== i))}
                      className="p-0.5 text-muted-foreground hover:text-destructive"
                      aria-label="Remove adjustment"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="rounded-md border p-3 space-y-3 bg-muted/30">
            <div className="space-y-1">
              <Label>Add an adjustment</Label>
              <Select value={draft.type} onValueChange={(v) => set("type", v as AdjustmentType)}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(Object.keys(TYPE_LABELS) as AdjustmentType[]).map((t) => (
                    <SelectItem key={t} value={t}>
                      {TYPE_LABELS[t]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {draft.type === "extra_loan_payment" && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <PickAccount label="Loan" value={draft.loan_account_id} onChange={(v) => set("loan_account_id", v)} accounts={loanAccounts} />
                <PickAccount label="Paid from" value={draft.source_account_id} onChange={(v) => set("source_account_id", v)} accounts={cashAccounts} optional="Don't take from cash" />
                <div className="space-y-1">
                  <Label>How often</Label>
                  <Select value={draft.loan_frequency} onValueChange={(v) => set("loan_frequency", v as "once" | "monthly")}>
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="monthly">Every month</SelectItem>
                      <SelectItem value="once">Once</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>
            )}

            {usesItem && (
              <div className="space-y-1">
                <Label>Recurring item</Label>
                <Select value={draft.recurring_item_id} onValueChange={(v) => set("recurring_item_id", v)}>
                  <SelectTrigger>
                    <SelectValue placeholder="Choose" />
                  </SelectTrigger>
                  <SelectContent>
                    {items.map((item) => (
                      <SelectItem key={item.id} value={item.id}>
                        {item.name} · {formatCurrency(item.amount)} ({item.type})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            )}

            {usesNewFlow && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <Label htmlFor="adj-name">Name</Label>
                  <Input id="adj-name" value={draft.name} onChange={(e) => set("name", e.target.value)} placeholder="New car" maxLength={100} />
                </div>
                <PickAccount label="Account" value={draft.account_id} onChange={(v) => set("account_id", v)} accounts={cashAccounts} />
                <div className="space-y-1">
                  <Label>Direction</Label>
                  <Select value={draft.direction} onValueChange={(v) => set("direction", v as "expense" | "income")}>
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="expense">Money out</SelectItem>
                      <SelectItem value="income">Money in</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                {draft.type === "add_recurring" && (
                  <div className="space-y-1">
                    <Label>Frequency</Label>
                    <Select value={draft.frequency} onValueChange={(v) => set("frequency", v as RecurringFrequency)}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {FREQUENCIES.map(([value, label]) => (
                          <SelectItem key={value} value={value}>
                            {label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                )}
              </div>
            )}

            <div className="grid grid-cols-2 gap-3">
              {draft.type !== "remove_recurring" && (
                <div className="space-y-1">
                  <Label htmlFor="adj-amount">{draft.type === "income_change" ? "New amount" : "Amount"}</Label>
                  <Input id="adj-amount" type="number" step="0.01" min="0" value={draft.amount} onChange={(e) => set("amount", e.target.value)} placeholder="0.00" />
                </div>
              )}
              <div className="space-y-1">
                <Label htmlFor="adj-date">{draft.type === "one_off" ? "Date" : "From"}</Label>
                <Input id="adj-date" type="date" value={draft.date} onChange={(e) => set("date", e.target.value)} />
              </div>
              {draft.type === "add_recurring" && (
                <div className="space-y-1">
                  <Label htmlFor="adj-end">Until (optional)</Label>
                  <Input id="adj-end" type="date" value={draft.end_date} onChange={(e) => set("end_date", e.target.value)} />
                </div>
              )}
            </div>

            <Button type="button" variant="outline" size="sm" className="gap-1" onClick={addAdjustment}>
              <Plus className="h-3.5 w-3.5" /> Add to scenario
            </Button>
          </div>

          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">Cancel</Button>
            </DialogClose>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? "Saving…" : "Save scenario"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Delta({ label, baseline, scenario, delta, sub }: { label: string; baseline: number; scenario: number; delta: number; sub?: string }) {
  return (
    <div className="rounded-md border px-3 py-2">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="text-lg font-semibold tabular-nums">{formatCurrency(scenario)}</p>
      <p className="text-xs tabular-nums">
        <span className={cn("font-medium", delta > 0 ? "text-emerald-600" : delta < 0 ? "text-destructive" : "text-muted-foreground")}>
          {signed(delta)}
        </span>{" "}
        <span className="text-muted-foreground">vs {formatCurrency(baseline)}{sub ? ` · ${sub}` : ""}</span>
      </p>
    </div>
  );
}

export function ScenarioBaselineOptions({
  includeExtraExpenses,
  onIncludeExtraExpensesChange,
  includeBudgets,
  onIncludeBudgetsChange,
  excludeOverlappingBudgets,
  onExcludeOverlappingBudgetsChange,
}: {
  includeExtraExpenses: boolean;
  onIncludeExtraExpensesChange: (checked: boolean) => void;
  includeBudgets: boolean;
  onIncludeBudgetsChange: (checked: boolean) => void;
  excludeOverlappingBudgets: boolean;
  onExcludeOverlappingBudgetsChange: (checked: boolean) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-md border bg-muted/30 px-3 py-2 text-xs">
      <div className="flex items-center gap-2">
        <Switch
          id="scenario-include-extras"
          checked={includeExtraExpenses}
          onCheckedChange={onIncludeExtraExpensesChange}
        />
        <label htmlFor="scenario-include-extras" className="cursor-pointer select-none font-medium">
          Include extra expenses
        </label>
      </div>
      <div className="flex items-center gap-2">
        <Switch
          id="scenario-include-budgets"
          checked={includeBudgets}
          onCheckedChange={onIncludeBudgetsChange}
        />
        <label htmlFor="scenario-include-budgets" className="cursor-pointer select-none font-medium">
          Include category budgets
        </label>
      </div>
      {includeBudgets && (
        <div className="flex items-center gap-2">
          <Switch
            id="scenario-exclude-overlaps"
            checked={excludeOverlappingBudgets}
            onCheckedChange={onExcludeOverlappingBudgetsChange}
          />
          <label
            htmlFor="scenario-exclude-overlaps"
            className="cursor-pointer select-none text-muted-foreground"
          >
            Exclude recurring overlaps
          </label>
        </div>
      )}
    </div>
  );
}

/** What-if scenarios overlaid on the baseline projection. Read-only: real data never changes. */
export default function ScenarioPanel() {
  const timezone = useSettingsStore((s) => s.timezone);
  const { data: scenarios = [] } = useScenarios();
  const { data: accounts = [] } = useAccounts();
  const { data: items = [] } = useRecurring();
  const deleteScenario = useDeleteScenario();

  const [selectedId, setSelectedId] = useState(BASELINE);
  const [months, setMonths] = useState(12);
  const [metric, setMetric] = useState<"liquid" | "net_worth">("liquid");
  const [includeExtraExpenses, setIncludeExtraExpenses] = useState(false);
  const [includeBudgets, setIncludeBudgets] = useState(false);
  const [excludeOverlappingBudgets, setExcludeOverlappingBudgets] = useState(true);
  const [editor, setEditor] = useState<{ scenario: Scenario | null } | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const selected = scenarios.find((s) => s.id === selectedId) ?? null;
  const adjustments = selected?.adjustments ?? NO_ADJUSTMENTS;
  const { data: projection, isError } = useScenarioProjection(adjustments, months, {
    includeExtraExpenses,
    includeBudgets,
    excludeOverlappingBudgets,
  });

  const chartData = useMemo(
    () =>
      (projection?.points ?? []).map((p) => ({
        month: monthLabel(p.date),
        Baseline: metric === "liquid" ? p.baseline_liquid : p.baseline_net_worth,
        Scenario: metric === "liquid" ? p.scenario_liquid : p.scenario_net_worth,
      })),
    [projection, metric],
  );

  const accountNames = new Map(accounts.map((a) => [a.id, a.name]));
  const itemNames = new Map(items.map((i) => [i.id, i.name]));
  const summary = projection?.summary;
  const changedLoans = (projection?.loans ?? []).filter(
    (l) => selected && (l.interest_saved !== 0 || l.months_saved !== 0),
  );

  async function handleDelete() {
    if (!selected || !window.confirm(`Delete scenario "${selected.name}"?`)) return;
    setDeleteError(null);
    try {
      await deleteScenario.mutateAsync(selected.id);
      setSelectedId(BASELINE);
    } catch {
      setDeleteError("Failed to delete the scenario. Please try again.");
    }
  }

  function selectScenario(id: string) {
    setDeleteError(null);
    setSelectedId(id);
  }

  return (
    <Card data-testid="scenario-panel">
      <CardHeader className="pb-3">
        <div className="flex items-start justify-between gap-3 flex-wrap">
          <div>
            <CardTitle className="text-base">What-if scenarios</CardTitle>
            <p className="text-xs text-muted-foreground mt-0.5">
              Compare a plan against your current course. Scenarios never change your real data.
            </p>
          </div>
          <Button size="sm" variant="outline" className="gap-2 shrink-0" onClick={() => setEditor({ scenario: null })}>
            <Plus className="h-4 w-4" /> New scenario
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <Select value={selected ? selected.id : BASELINE} onValueChange={selectScenario}>
            <SelectTrigger className="w-56 h-9" aria-label="Scenario">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={BASELINE}>Baseline only</SelectItem>
              {scenarios.map((s) => (
                <SelectItem key={s.id} value={s.id}>
                  {s.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {selected && (
            <>
              <button onClick={() => setEditor({ scenario: selected })} className="p-1.5 rounded text-muted-foreground hover:text-foreground" aria-label="Edit scenario">
                <Pencil className="h-4 w-4" />
              </button>
              <button onClick={handleDelete} disabled={deleteScenario.isPending} className="p-1.5 rounded text-muted-foreground hover:text-destructive" aria-label="Delete scenario">
                <Trash2 className="h-4 w-4" />
              </button>
            </>
          )}
          <div className="ml-auto flex flex-wrap gap-2">
            <div className="flex gap-1 rounded-md border p-0.5">
              {(["liquid", "net_worth"] as const).map((m) => (
                <Button key={m} variant={metric === m ? "secondary" : "ghost"} size="sm" className="h-7 px-2.5 text-xs" onClick={() => setMetric(m)}>
                  {m === "liquid" ? "Cash" : "Net worth"}
                </Button>
              ))}
            </div>
            <div className="flex gap-1 rounded-md border p-0.5">
              {[12, 24, 60].map((n) => (
                <Button key={n} variant={months === n ? "secondary" : "ghost"} size="sm" className="h-7 px-2.5 text-xs" onClick={() => setMonths(n)}>
                  {n / 12}y
                </Button>
              ))}
            </div>
          </div>
        </div>

        <ScenarioBaselineOptions
          includeExtraExpenses={includeExtraExpenses}
          onIncludeExtraExpensesChange={setIncludeExtraExpenses}
          includeBudgets={includeBudgets}
          onIncludeBudgetsChange={setIncludeBudgets}
          excludeOverlappingBudgets={excludeOverlappingBudgets}
          onExcludeOverlappingBudgetsChange={setExcludeOverlappingBudgets}
        />

        {deleteError && (
          <p className="text-xs text-destructive" role="alert">
            {deleteError}
          </p>
        )}

        {selected && (
          <ul className="text-sm space-y-0.5 list-disc pl-5 text-muted-foreground">
            {selected.adjustments.map((a, i) => (
              <li key={i}>{describeAdjustment(a, accountNames, itemNames)}</li>
            ))}
          </ul>
        )}

        {isError ? (
          <div className="rounded-md bg-destructive/10 border border-destructive/30 text-destructive text-sm px-4 py-3">
            Failed to load the projection.
          </div>
        ) : (
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData} margin={{ top: 5, right: 20, left: 10, bottom: 5 }}>
                <CartesianGrid strokeDasharray="3 3" className="stroke-muted" />
                <XAxis dataKey="month" tick={{ fontSize: 11 }} tickLine={false} interval="preserveStartEnd" />
                <YAxis
                  tick={{ fontSize: 11 }}
                  tickLine={false}
                  axisLine={false}
                  width={60}
                  domain={["auto", "auto"]}
                  tickFormatter={(v: number) => (Math.abs(v) >= 1000 ? `$${(v / 1000).toFixed(0)}k` : `$${v}`)}
                />
                <Tooltip formatter={(value: number) => formatCurrency(value)} contentStyle={{ fontSize: 12, borderRadius: 8 }} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Line type="monotone" dataKey="Baseline" stroke="#94a3b8" strokeWidth={2} strokeDasharray={selected ? "5 4" : undefined} dot={false} />
                {selected && <Line type="monotone" dataKey="Scenario" stroke="#10b981" strokeWidth={2.5} dot={false} />}
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}

        {summary && projection && (
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3" data-testid="scenario-summary">
            <Delta
              label={`Cash on ${formatDate(projection.end)}`}
              baseline={summary.liquid_baseline}
              scenario={summary.liquid_scenario}
              delta={summary.liquid_delta}
            />
            <Delta
              label={`Net worth on ${formatDate(projection.end)}`}
              baseline={summary.net_worth_baseline}
              scenario={summary.net_worth_scenario}
              delta={summary.net_worth_delta}
            />
            <Delta
              label="Lowest cash point"
              baseline={summary.min_liquid_baseline}
              scenario={summary.min_liquid_scenario}
              delta={summary.min_liquid_scenario - summary.min_liquid_baseline}
              sub={formatDate(summary.min_liquid_scenario_date)}
            />
          </div>
        )}

        {changedLoans.map((loan) => (
          <div key={loan.account_id} className="rounded-md border px-3 py-2 text-sm" data-testid="scenario-loan">
            <p className="font-medium">{loan.name}</p>
            <p className="text-muted-foreground">
              <span className="font-medium text-emerald-600 tabular-nums">{formatCurrency(loan.interest_saved)}</span> interest
              saved · paid off{" "}
              {loan.scenario_payoff_date ? formatDate(loan.scenario_payoff_date) : "never"} instead of{" "}
              {loan.baseline_payoff_date ? formatDate(loan.baseline_payoff_date) : "never"}
              {loan.months_saved > 0 && ` (${loan.months_saved} ${loan.months_saved === 1 ? "month" : "months"} sooner)`}
            </p>
          </div>
        ))}

        <p className="text-xs text-muted-foreground">
          Cash is checking, savings and cash accounts projected from{" "}
          {[
            "recurring items",
            includeExtraExpenses && "extra expenses",
            includeBudgets &&
              (excludeOverlappingBudgets
                ? "category budgets (excluding recurring overlaps)"
                : "category budgets"),
          ]
            .filter(Boolean)
            .join(", ")}
          . Loans follow their amortisation schedule from today&apos;s balance; regular loan
          payments are assumed to be among your recurring bills, so only extra payments are taken
          from cash.
        </p>
      </CardContent>

      {editor && (
        <ScenarioEditor
          key={editor.scenario?.id ?? "new"}
          scenario={editor.scenario}
          accounts={accounts}
          items={items}
          today={todayString(timezone)}
          onClose={() => setEditor(null)}
          onSaved={(saved) => {
            setSelectedId(saved.id);
            setEditor(null);
          }}
        />
      )}
    </Card>
  );
}
