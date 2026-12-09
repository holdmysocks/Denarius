import { useState } from "react";
import { isAxiosError } from "axios";
import { EyeOff, Plus, Sparkles, TrendingDown, TrendingUp, Undo2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { SearchableSelect } from "@/components/ui/searchable-select";
import { Dialog, DialogClose, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useAccounts } from "@/api/accounts";
import { useCategories } from "@/api/categories";
import type { RecurringFrequency, RecurringType } from "@/api/recurring";
import {
  formatPercentChange,
  suggestionToCreateInput,
  useAcceptDrift,
  useCreateFromSuggestion,
  useDismissDrift,
  useDismissals,
  useIgnoreSuggestion,
  useRestoreDismissal,
  useSubscriptionOverview,
  useSubscriptionSuggestions,
  type PriceDrift,
  type SubscriptionSuggestion,
  type SuggestionCreateInput,
} from "@/api/subscriptions";
import { cn, formatCurrency, formatDate } from "@/lib/utils";

const FREQUENCY_LABELS: Record<RecurringFrequency, string> = {
  weekly: "Weekly",
  biweekly: "Bi-weekly",
  monthly: "Monthly",
  quarterly: "Quarterly",
  semiannually: "Semi-annually",
  annually: "Annually",
};

const PAYABLE_ACCOUNT_TYPES = ["checking", "savings", "cash", "credit_card", "other"];

function signedCurrency(amount: number): string {
  return `${amount > 0 ? "+" : "-"}${formatCurrency(Math.abs(amount))}`;
}

export function DriftBadge({ drift, className }: { drift: PriceDrift; className?: string }) {
  const up = drift.direction === "increase";
  const Icon = up ? TrendingUp : TrendingDown;
  return (
    <Badge
      variant="outline"
      className={cn(
        "text-xs shrink-0 gap-1",
        up ? "border-amber-500 bg-amber-50 text-amber-700" : "border-emerald-500 bg-emerald-50 text-emerald-700",
        className
      )}
      title={`Price ${up ? "went up" : "went down"} from ${formatCurrency(drift.old_amount)} to ${formatCurrency(drift.new_amount)}`}
    >
      <Icon className="h-3 w-3" />
      {formatPercentChange(drift.percent_change)}
    </Badge>
  );
}

/** Old → new amount, yearly impact and the accept / dismiss actions for one item. */
export function DriftDetail({ itemId, drift, className }: { itemId: string; drift: PriceDrift; className?: string }) {
  const accept = useAcceptDrift();
  const dismiss = useDismissDrift();
  const busy = accept.isPending || dismiss.isPending;
  const failed = accept.isError || dismiss.isError;
  return (
    <div
      className={cn("rounded-md border border-amber-300/70 bg-amber-50/60 dark:bg-amber-950/20 px-3 py-2 space-y-2", className)}
      data-testid="drift-detail"
    >
      <div className="text-xs">
        <span className="font-medium">
          {formatCurrency(drift.old_amount)} → {formatCurrency(drift.new_amount)}
        </span>
        <span className="text-muted-foreground">
          {" "}· {formatPercentChange(drift.percent_change)} · {signedCurrency(drift.annual_impact)}/yr
        </span>
        <div className="text-muted-foreground">
          Paid at the new price since {formatDate(drift.since_date)}
          {drift.occurrences > 1 ? ` (${drift.occurrences} payments)` : ""}
        </div>
      </div>
      {failed && <div className="text-xs text-destructive">Could not save. Please try again.</div>}
      <div className="flex gap-2">
        <Button size="sm" className="h-7 text-xs flex-1" disabled={busy} onClick={() => accept.mutate(itemId)}>
          Accept {formatCurrency(drift.new_amount)}
        </Button>
        <Button size="sm" variant="outline" className="h-7 text-xs" disabled={busy} onClick={() => dismiss.mutate(itemId)}>
          Dismiss
        </Button>
      </div>
    </div>
  );
}

function errorDetail(err: unknown): string {
  if (isAxiosError(err) && typeof err.response?.data?.detail === "string") return err.response.data.detail;
  return "Failed to save. Please try again.";
}

function CreateDialog({ suggestion, onClose }: { suggestion: SubscriptionSuggestion; onClose: () => void }) {
  const { data: accounts = [] } = useAccounts();
  const { data: categories = [] } = useCategories();
  const create = useCreateFromSuggestion();
  const [form, setForm] = useState<SuggestionCreateInput>(() => suggestionToCreateInput(suggestion));
  const [amount, setAmount] = useState(() => String(suggestion.last_amount));
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const parsed = parseFloat(amount);
    if (!form.name.trim()) { setError("Name is required."); return; }
    if (isNaN(parsed) || parsed <= 0) { setError("Valid amount is required."); return; }
    if (!form.account_id) { setError("Please select an account."); return; }
    try {
      await create.mutateAsync({ ...form, name: form.name.trim(), amount: parsed });
      onClose();
    } catch (err) {
      setError(errorDetail(err));
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="max-w-[95vw] sm:max-w-md flex flex-col top-4 bottom-4 translate-y-0 sm:bottom-auto sm:top-[50svh] sm:-translate-y-1/2 sm:max-h-[85vh]">
        <DialogHeader>
          <DialogTitle>Create recurring item</DialogTitle>
        </DialogHeader>
        <form onSubmit={handleSubmit} className="flex flex-col min-h-0 flex-1">
          <div className="overflow-y-auto flex-1 min-h-0 space-y-4 py-2">
            {error && (
              <div className="rounded-md bg-destructive/10 border border-destructive/30 text-destructive text-sm px-3 py-2">
                {error}
              </div>
            )}
            <p className="text-xs text-muted-foreground">
              The {suggestion.occurrences} past payments are linked to the new item, and future ones are matched automatically.
            </p>
            <div className="space-y-1">
              <Label>Name</Label>
              <Input value={form.name} maxLength={100} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1">
                <Label>Amount ($)</Label>
                <Input type="number" step="0.01" min="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} />
              </div>
              <div className="space-y-1">
                <Label>Type</Label>
                <Select value={form.type} onValueChange={(v) => setForm({ ...form, type: v as RecurringType })}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="subscription">Subscription</SelectItem>
                    <SelectItem value="bill">Bill</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1">
                <Label>Frequency</Label>
                <Select value={form.frequency} onValueChange={(v) => setForm({ ...form, frequency: v as RecurringFrequency })}>
                  <SelectTrigger><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {Object.entries(FREQUENCY_LABELS).map(([value, label]) => (
                      <SelectItem key={value} value={value}>{label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <Label>Next due</Label>
                <Input
                  type="date"
                  className="w-full"
                  value={form.next_due_date}
                  onChange={(e) => setForm({ ...form, next_due_date: e.target.value })}
                  required
                />
              </div>
            </div>
            <div className="space-y-1">
              <Label>Account</Label>
              <SearchableSelect
                value={form.account_id || "none"}
                onValueChange={(v) => setForm({ ...form, account_id: v === "none" ? "" : v })}
                options={[
                  { value: "none", label: "None" },
                  ...accounts
                    .filter((a) => PAYABLE_ACCOUNT_TYPES.includes(a.type) || a.id === form.account_id)
                    .map((a) => ({ value: a.id, label: a.name })),
                ]}
                placeholder="Select…"
              />
            </div>
            <div className="space-y-1">
              <Label>Category</Label>
              <SearchableSelect
                value={form.category_id ?? "none"}
                onValueChange={(v) => setForm({ ...form, category_id: v === "none" ? null : v })}
                options={[
                  { value: "none", label: "None" },
                  ...[...categories]
                    .filter((c) => c.type === "expense")
                    .sort((a, b) => a.name.localeCompare(b.name))
                    .map((c) => ({ value: c.id, label: c.name })),
                ]}
                placeholder="Select…"
              />
              {suggestion.category_conflict && (
                <p className="text-xs text-muted-foreground">
                  These payments use a once-per-month category that already belongs to another recurring item, so it was left out.
                </p>
              )}
            </div>
          </div>
          <DialogFooter className="pt-3">
            <DialogClose asChild>
              <Button type="button" variant="outline">Cancel</Button>
            </DialogClose>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? "Creating…" : "Create"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function SuggestionCard({ suggestion, onCreate }: { suggestion: SubscriptionSuggestion; onCreate: () => void }) {
  const ignore = useIgnoreSuggestion();
  return (
    <Card data-testid="subscription-suggestion">
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between gap-2">
          <CardTitle className="text-sm font-semibold leading-snug break-words">{suggestion.name}</CardTitle>
          <Badge variant="outline" className="text-xs shrink-0">{FREQUENCY_LABELS[suggestion.frequency]}</Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex items-baseline justify-between">
          <span className="text-2xl font-bold">{formatCurrency(suggestion.typical_amount)}</span>
          <span className="text-xs text-muted-foreground">{formatCurrency(suggestion.yearly_cost)}/yr</span>
        </div>
        <div className="text-xs text-muted-foreground space-y-0.5">
          <div>
            Seen {suggestion.occurrences} times · last {formatDate(suggestion.last_date)}
            {suggestion.last_amount !== suggestion.typical_amount ? ` (${formatCurrency(suggestion.last_amount)})` : ""}
          </div>
          <div>Next expected {formatDate(suggestion.next_expected_date)}</div>
        </div>
        {ignore.isError && <div className="text-xs text-destructive">Could not ignore. Please try again.</div>}
        <div className="flex gap-2 pt-1">
          <Button size="sm" className="flex-1 text-xs h-8 gap-1" onClick={onCreate}>
            <Plus className="h-3.5 w-3.5" />
            Create recurring item
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="text-xs h-8 gap-1"
            disabled={ignore.isPending}
            onClick={() => ignore.mutate(suggestion.key)}
          >
            <EyeOff className="h-3.5 w-3.5" />
            Ignore
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function IgnoredList() {
  const [open, setOpen] = useState(false);
  const { data: dismissals = [] } = useDismissals(open);
  const restore = useRestoreDismissal();
  return (
    <div className="space-y-2">
      <Button variant="ghost" size="sm" className="text-xs" onClick={() => setOpen((v) => !v)}>
        {open ? "Hide ignored" : "Show ignored"}
      </Button>
      {open && (dismissals.length === 0 ? (
        <p className="text-xs text-muted-foreground px-3">Nothing has been ignored or dismissed.</p>
      ) : (
        <ul className="rounded-md border divide-y">
          {dismissals.map((d) => (
            <li key={d.id} className="flex items-center justify-between gap-2 px-3 py-2 text-sm">
              <span className="min-w-0 truncate">
                {d.label ?? d.key}
                <span className="ml-2 text-xs text-muted-foreground">
                  {d.kind === "drift" ? "price change dismissed" : "suggestion ignored"}
                </span>
              </span>
              <Button
                variant="ghost"
                size="sm"
                className="h-7 text-xs gap-1 shrink-0"
                disabled={restore.isPending}
                onClick={() => restore.mutate(d.id)}
              >
                <Undo2 className="h-3.5 w-3.5" />
                Restore
              </Button>
            </li>
          ))}
        </ul>
      ))}
    </div>
  );
}

function Spinner() {
  return (
    <div className="flex items-center justify-center py-16">
      <div className="h-8 w-8 rounded-full border-4 border-primary border-t-transparent animate-spin" />
    </div>
  );
}

export default function InsightsTab() {
  const overview = useSubscriptionOverview();
  const suggestions = useSubscriptionSuggestions();
  const [creating, setCreating] = useState<SubscriptionSuggestion | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  if (overview.isLoading || suggestions.isLoading) return <Spinner />;
  if (overview.isError || !overview.data) {
    return (
      <div className="rounded-md bg-destructive/10 border border-destructive/30 text-destructive text-sm px-4 py-3">
        Failed to load the subscriptions overview.
      </div>
    );
  }
  const { items, total_monthly, total_yearly, drift_count } = overview.data;
  const found = suggestions.data ?? [];

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <Card>
          <CardContent className="pt-5">
            <p className="text-xs font-medium text-muted-foreground uppercase tracking-wide">Monthly cost</p>
            <p className="text-2xl font-bold" data-testid="overview-monthly">{formatCurrency(total_monthly)}</p>
            <p className="text-xs text-muted-foreground">{items.length} active bills and subscriptions</p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-5">
            <p className="text-xs font-medium text-muted-foreground uppercase tracking-wide">Yearly cost</p>
            <p className="text-2xl font-bold" data-testid="overview-yearly">{formatCurrency(total_yearly)}</p>
            <p className="text-xs text-muted-foreground">at current prices</p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-5">
            <p className="text-xs font-medium text-muted-foreground uppercase tracking-wide">Needs a look</p>
            <p className="text-2xl font-bold">{drift_count + found.length}</p>
            <p className="text-xs text-muted-foreground">
              {drift_count} price {drift_count === 1 ? "change" : "changes"} · {found.length} possible{" "}
              {found.length === 1 ? "subscription" : "subscriptions"}
            </p>
          </CardContent>
        </Card>
      </div>

      <section className="space-y-3">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-primary" />
          <h2 className="text-sm font-semibold">Possible subscriptions</h2>
        </div>
        {suggestions.isError ? (
          <p className="text-sm text-destructive">Failed to load suggestions.</p>
        ) : found.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No repeating payments without a recurring item. Payments that repeat weekly, monthly, quarterly or yearly show up here.
          </p>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
            {found.map((s) => (
              <SuggestionCard key={s.key} suggestion={s} onCreate={() => setCreating(s)} />
            ))}
          </div>
        )}
        <IgnoredList />
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-semibold">Cost by item</h2>
        {items.length === 0 ? (
          <p className="text-sm text-muted-foreground">No active bills or subscriptions yet.</p>
        ) : (
          <div className="rounded-md border overflow-x-auto">
            <table className="w-full text-sm" data-testid="cost-table">
              <thead>
                <tr className="border-b text-left text-xs text-muted-foreground">
                  <th className="px-3 py-2 font-medium">Name</th>
                  <th className="px-3 py-2 font-medium hidden sm:table-cell">Frequency</th>
                  <th className="px-3 py-2 font-medium text-right">Amount</th>
                  <th className="px-3 py-2 font-medium text-right">Monthly</th>
                  <th className="px-3 py-2 font-medium text-right">Yearly</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {items.map((item) => (
                  <tr key={item.id} className="align-top">
                    <td className="px-3 py-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{item.name}</span>
                        <span className="text-xs text-muted-foreground capitalize">{item.type}</span>
                        {item.drift && (
                          <button
                            type="button"
                            aria-expanded={expanded === item.id}
                            aria-label={`Price change details for ${item.name}`}
                            onClick={() => setExpanded(expanded === item.id ? null : item.id)}
                          >
                            <DriftBadge drift={item.drift} className="cursor-pointer" />
                          </button>
                        )}
                      </div>
                      {item.drift && expanded === item.id && (
                        <DriftDetail itemId={item.id} drift={item.drift} className="mt-2 max-w-sm" />
                      )}
                    </td>
                    <td className="px-3 py-2 text-muted-foreground hidden sm:table-cell">{FREQUENCY_LABELS[item.frequency]}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{formatCurrency(item.amount)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{formatCurrency(item.monthly_cost)}</td>
                    <td className="px-3 py-2 text-right tabular-nums font-medium">{formatCurrency(item.yearly_cost)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="border-t font-semibold">
                  <td className="px-3 py-2" colSpan={2}>Total</td>
                  <td className="px-3 py-2 hidden sm:table-cell" />
                  <td className="px-3 py-2 text-right tabular-nums">{formatCurrency(total_monthly)}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{formatCurrency(total_yearly)}</td>
                </tr>
              </tfoot>
            </table>
          </div>
        )}
      </section>

      {creating && <CreateDialog key={creating.key} suggestion={creating} onClose={() => setCreating(null)} />}
    </div>
  );
}
