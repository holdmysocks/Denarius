import { useState } from "react";
import { AlertTriangle, History, Minus, Pencil, PiggyBank, Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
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
import { useAccounts } from "@/api/accounts";
import {
  useContribute,
  useDeleteFund,
  useFundContributions,
  useFunds,
  useSaveFund,
  type Fund,
  type FundStatus,
} from "@/api/planning";
import { cn, formatCurrency, formatDate } from "@/lib/utils";

const STATUS: Record<FundStatus, { label: string; className: string; bar: string }> = {
  complete: { label: "Funded", className: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400", bar: "bg-emerald-500" },
  on_track: { label: "On track", className: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400", bar: "bg-emerald-500" },
  behind: { label: "Behind", className: "bg-amber-500/15 text-amber-700 dark:text-amber-400", bar: "bg-amber-500" },
  overdue: { label: "Past target date", className: "bg-destructive/15 text-destructive", bar: "bg-destructive" },
  no_deadline: { label: "No deadline", className: "bg-muted text-muted-foreground", bar: "bg-primary" },
};

// Accounts where earmarking money makes sense.
const FUND_ACCOUNT_TYPES = new Set(["checking", "savings", "cash", "investment", "other"]);

interface FundForm {
  name: string;
  account_id: string;
  target_amount: string;
  target_date: string;
  initial_allocation: string;
  notes: string;
}

const emptyForm: FundForm = {
  name: "",
  account_id: "",
  target_amount: "",
  target_date: "",
  initial_allocation: "",
  notes: "",
};

function ErrorBox({ children }: { children: React.ReactNode }) {
  return (
    <div className="rounded-md bg-destructive/10 border border-destructive/30 text-destructive text-sm px-3 py-2">
      {children}
    </div>
  );
}

function apiError(err: unknown, fallback: string): string {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === "string" ? detail : fallback;
}

function FundCard({
  fund,
  onContribute,
  onHistory,
  onEdit,
  onDelete,
}: {
  fund: Fund;
  onContribute: (kind: "allocate" | "withdraw") => void;
  onHistory: () => void;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const status = STATUS[fund.status];
  return (
    <Card data-testid="fund-card">
      <CardContent className="pt-5 pb-4 space-y-3">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="font-semibold truncate">{fund.name}</h3>
            <p className="text-xs text-muted-foreground truncate">
              in {fund.account_name}
              {fund.target_date ? ` · by ${formatDate(fund.target_date)}` : ""}
            </p>
          </div>
          <Badge className={cn("shrink-0 border-0", status.className)}>{status.label}</Badge>
        </div>

        <div>
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-xl font-bold tabular-nums">{formatCurrency(fund.allocated_amount)}</span>
            <span className="text-sm text-muted-foreground tabular-nums">
              of {formatCurrency(fund.target_amount)}
            </span>
          </div>
          <div
            className="mt-2 h-2.5 w-full rounded-full bg-muted overflow-hidden"
            role="progressbar"
            aria-valuenow={fund.progress_percent}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label={`${fund.name} progress`}
          >
            <div
              className={cn("h-full rounded-full transition-all", status.bar)}
              style={{ width: `${Math.min(100, fund.progress_percent)}%` }}
            />
          </div>
          <div className="mt-1 flex justify-between text-xs text-muted-foreground tabular-nums">
            <span>{fund.progress_percent}%</span>
            <span>{fund.remaining > 0 ? `${formatCurrency(fund.remaining)} to go` : "Target reached"}</span>
          </div>
        </div>

        {fund.status !== "complete" && fund.required_monthly !== null && (
          <p className="text-sm">
            {fund.status === "overdue" ? (
              <>
                <span className="font-semibold tabular-nums">{formatCurrency(fund.required_monthly)}</span>{" "}
                still needed — the target date has passed.
              </>
            ) : (
              <>
                Set aside{" "}
                <span className="font-semibold tabular-nums">{formatCurrency(fund.required_monthly)}</span>{" "}
                a month for {fund.contributions_left}{" "}
                {fund.contributions_left === 1 ? "month" : "months"} to make it.
              </>
            )}
            {fund.status === "behind" && fund.expected_allocation !== null && (
              <span className="block text-xs text-muted-foreground mt-0.5">
                A steady pace would have {formatCurrency(fund.expected_allocation)} saved by now.
              </span>
            )}
          </p>
        )}
        {fund.notes && <p className="text-xs text-muted-foreground">{fund.notes}</p>}

        <div className="flex items-center gap-2 pt-1">
          <Button size="sm" className="gap-1" onClick={() => onContribute("allocate")}>
            <Plus className="h-3.5 w-3.5" /> Allocate
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="gap-1"
            onClick={() => onContribute("withdraw")}
            disabled={fund.allocated_amount <= 0}
          >
            <Minus className="h-3.5 w-3.5" /> Withdraw
          </Button>
          <div className="ml-auto flex items-center">
            <button onClick={onHistory} className="p-1.5 rounded text-muted-foreground hover:text-foreground" aria-label={`History for ${fund.name}`}>
              <History className="h-4 w-4" />
            </button>
            <button onClick={onEdit} className="p-1.5 rounded text-muted-foreground hover:text-foreground" aria-label={`Edit ${fund.name}`}>
              <Pencil className="h-4 w-4" />
            </button>
            <button onClick={onDelete} className="p-1.5 rounded text-muted-foreground hover:text-destructive" aria-label={`Delete ${fund.name}`}>
              <Trash2 className="h-4 w-4" />
            </button>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

function HistoryDialog({ fund, onClose }: { fund: Fund | null; onClose: () => void }) {
  const { data: rows, isLoading } = useFundContributions(fund?.id ?? null);
  return (
    <Dialog open={fund !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-[95vw] sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{fund?.name} — history</DialogTitle>
        </DialogHeader>
        {isLoading ? (
          <p className="text-sm text-muted-foreground py-4">Loading…</p>
        ) : !rows || rows.length === 0 ? (
          <p className="text-sm text-muted-foreground py-4">Nothing allocated yet.</p>
        ) : (
          <div className="max-h-80 overflow-y-auto">
            <table className="w-full text-sm">
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id} className="border-b last:border-0">
                    <td className="py-2 pr-2">
                      <div>{formatDate(row.date)}</div>
                      {row.note && <div className="text-xs text-muted-foreground">{row.note}</div>}
                    </td>
                    <td
                      className={cn(
                        "py-2 text-right font-semibold tabular-nums whitespace-nowrap",
                        row.amount >= 0 ? "text-emerald-600" : "text-destructive",
                      )}
                    >
                      {row.amount >= 0 ? "+" : "−"}
                      {formatCurrency(Math.abs(row.amount))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

export default function FundsPage() {
  const { data, isLoading, isError } = useFunds();
  const { data: accounts = [] } = useAccounts();
  const saveFund = useSaveFund();
  const deleteFund = useDeleteFund();
  const contribute = useContribute();

  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Fund | null>(null);
  const [form, setForm] = useState<FundForm>(emptyForm);
  const [formError, setFormError] = useState<string | null>(null);

  const [moving, setMoving] = useState<{ fund: Fund; kind: "allocate" | "withdraw" } | null>(null);
  const [moveAmount, setMoveAmount] = useState("");
  const [moveNote, setMoveNote] = useState("");
  const [moveError, setMoveError] = useState<string | null>(null);

  const [historyFor, setHistoryFor] = useState<Fund | null>(null);
  const [pageError, setPageError] = useState<string | null>(null);

  const fundAccounts = accounts.filter((a) => FUND_ACCOUNT_TYPES.has(a.type));

  function openCreate() {
    setEditing(null);
    setForm({ ...emptyForm, account_id: fundAccounts[0]?.id ?? "" });
    setFormError(null);
    setFormOpen(true);
  }

  function openEdit(fund: Fund) {
    setEditing(fund);
    setForm({
      name: fund.name,
      account_id: fund.account_id,
      target_amount: String(fund.target_amount),
      target_date: fund.target_date ?? "",
      initial_allocation: "",
      notes: fund.notes ?? "",
    });
    setFormError(null);
    setFormOpen(true);
  }

  async function submitFund(e: React.FormEvent) {
    e.preventDefault();
    setFormError(null);
    const target = parseFloat(form.target_amount);
    const initial = form.initial_allocation ? parseFloat(form.initial_allocation) : 0;
    if (!form.name.trim()) return setFormError("Name is required.");
    if (!form.account_id) return setFormError("Choose the account that holds this money.");
    if (!Number.isFinite(target) || target <= 0) return setFormError("Target must be greater than zero.");
    if (!Number.isFinite(initial) || initial < 0) return setFormError("Starting amount cannot be negative.");
    try {
      await saveFund.mutateAsync({
        id: editing?.id,
        name: form.name.trim(),
        account_id: form.account_id,
        target_amount: target,
        target_date: form.target_date || null,
        notes: form.notes.trim() || null,
        ...(editing ? {} : { initial_allocation: initial }),
      });
      setFormOpen(false);
    } catch (err) {
      setFormError(apiError(err, "Failed to save. Please try again."));
    }
  }

  function openMove(fund: Fund, kind: "allocate" | "withdraw") {
    setMoving({ fund, kind });
    setMoveAmount("");
    setMoveNote("");
    setMoveError(null);
  }

  async function submitMove(e: React.FormEvent) {
    e.preventDefault();
    if (!moving) return;
    setMoveError(null);
    const amount = parseFloat(moveAmount);
    if (!Number.isFinite(amount) || amount <= 0) return setMoveError("Amount must be greater than zero.");
    if (moving.kind === "withdraw" && amount > moving.fund.allocated_amount) {
      return setMoveError(`Only ${formatCurrency(moving.fund.allocated_amount)} is allocated.`);
    }
    try {
      await contribute.mutateAsync({
        fundId: moving.fund.id,
        kind: moving.kind,
        amount,
        note: moveNote.trim() || null,
      });
      setMoving(null);
    } catch (err) {
      setMoveError(apiError(err, "Failed to save. Please try again."));
    }
  }

  async function handleDelete(fund: Fund) {
    if (!window.confirm(`Delete "${fund.name}"? Its ${formatCurrency(fund.allocated_amount)} becomes unallocated again.`)) return;
    setPageError(null);
    try {
      await deleteFund.mutateAsync(fund.id);
    } catch {
      setPageError(`Failed to delete "${fund.name}". Please try again.`);
    }
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16">
        <div className="h-8 w-8 rounded-full border-4 border-primary border-t-transparent animate-spin" />
      </div>
    );
  }
  if (isError || !data) {
    return (
      <div className="p-3 sm:p-6">
        <ErrorBox>Failed to load funds.</ErrorBox>
      </div>
    );
  }

  const overAllocated = data.accounts.filter((a) => a.over_allocated);
  const overallPercent =
    data.total_target > 0 ? Math.min(100, Math.round((data.total_allocated / data.total_target) * 100)) : 0;

  return (
    <div className="p-3 sm:p-6 space-y-4 sm:space-y-6 max-w-5xl mx-auto">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Funds</h1>
          <p className="text-muted-foreground text-sm">
            Earmark money inside your accounts for goals. Nothing is moved — it is only set aside.
          </p>
        </div>
        <Button className="gap-2" onClick={openCreate} disabled={fundAccounts.length === 0}>
          <Plus className="h-4 w-4" /> New fund
        </Button>
      </div>

      {pageError && <ErrorBox>{pageError}</ErrorBox>}

      {data.funds.length > 0 && (
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <Card>
            <CardContent className="pt-5 pb-4">
              <p className="text-xs text-muted-foreground mb-1">Set aside</p>
              <p className="text-xl font-bold tabular-nums">{formatCurrency(data.total_allocated)}</p>
              <p className="text-xs text-muted-foreground mt-0.5">
                {overallPercent}% of {formatCurrency(data.total_target)} in targets
              </p>
            </CardContent>
          </Card>
          {data.accounts.map((account) => (
            <Card key={account.account_id}>
              <CardContent className="pt-5 pb-4">
                <p className="text-xs text-muted-foreground mb-1 truncate">{account.account_name}</p>
                <p className={cn("text-xl font-bold tabular-nums", account.over_allocated && "text-destructive")}>
                  {formatCurrency(account.unallocated)}
                </p>
                <p className="text-xs text-muted-foreground mt-0.5">
                  unallocated of {formatCurrency(account.balance)}
                </p>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {overAllocated.length > 0 && (
        <div className="flex items-start gap-2 rounded-md bg-amber-500/10 border border-amber-500/30 px-3 py-2 text-sm text-amber-700 dark:text-amber-400">
          <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
          <span>
            {overAllocated.map((a) => a.account_name).join(", ")}{" "}
            {overAllocated.length === 1 ? "has" : "have"} more earmarked than the balance holds. Withdraw
            from a fund or top the account up.
          </span>
        </div>
      )}

      {data.funds.length === 0 ? (
        <Card>
          <CardContent>
            <EmptyState
              icon={<PiggyBank />}
              title="No funds yet"
              description={
                fundAccounts.length === 0
                  ? "Add a checking, savings or cash account first, then earmark part of it here."
                  : "Create a fund for a holiday, car repairs or the annual insurance bill and see what to set aside each month."
              }
              action={
                fundAccounts.length > 0 ? (
                  <Button className="gap-2" onClick={openCreate}>
                    <Plus className="h-4 w-4" /> New fund
                  </Button>
                ) : undefined
              }
            />
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {data.funds.map((fund) => (
            <FundCard
              key={fund.id}
              fund={fund}
              onContribute={(kind) => openMove(fund, kind)}
              onHistory={() => setHistoryFor(fund)}
              onEdit={() => openEdit(fund)}
              onDelete={() => handleDelete(fund)}
            />
          ))}
        </div>
      )}

      {/* Create / edit */}
      <Dialog open={formOpen} onOpenChange={setFormOpen}>
        <DialogContent className="max-w-[95vw] sm:max-w-sm">
          <DialogHeader>
            <DialogTitle>{editing ? "Edit fund" : "New fund"}</DialogTitle>
          </DialogHeader>
          <form onSubmit={submitFund}>
            <div className="space-y-4 py-2">
              {formError && <ErrorBox>{formError}</ErrorBox>}
              <div className="space-y-1">
                <Label htmlFor="fund-name">Name</Label>
                <Input
                  id="fund-name"
                  value={form.name}
                  onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
                  placeholder="Holiday"
                  maxLength={100}
                  required
                />
              </div>
              <div className="space-y-1">
                <Label>Held in</Label>
                <Select value={form.account_id} onValueChange={(v) => setForm((f) => ({ ...f, account_id: v }))}>
                  <SelectTrigger>
                    <SelectValue placeholder="Choose an account" />
                  </SelectTrigger>
                  <SelectContent>
                    {fundAccounts.map((a) => (
                      <SelectItem key={a.id} value={a.id}>
                        {a.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1">
                  <Label htmlFor="fund-target">Target</Label>
                  <Input
                    id="fund-target"
                    type="number"
                    step="0.01"
                    min="0.01"
                    value={form.target_amount}
                    onChange={(e) => setForm((f) => ({ ...f, target_amount: e.target.value }))}
                    placeholder="1200.00"
                    required
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="fund-date">Target date</Label>
                  <Input
                    id="fund-date"
                    type="date"
                    value={form.target_date}
                    onChange={(e) => setForm((f) => ({ ...f, target_date: e.target.value }))}
                  />
                </div>
              </div>
              {!editing && (
                <div className="space-y-1">
                  <Label htmlFor="fund-initial">Already set aside</Label>
                  <Input
                    id="fund-initial"
                    type="number"
                    step="0.01"
                    min="0"
                    value={form.initial_allocation}
                    onChange={(e) => setForm((f) => ({ ...f, initial_allocation: e.target.value }))}
                    placeholder="0.00"
                  />
                </div>
              )}
              <div className="space-y-1">
                <Label htmlFor="fund-notes">Notes</Label>
                <Input
                  id="fund-notes"
                  value={form.notes}
                  onChange={(e) => setForm((f) => ({ ...f, notes: e.target.value }))}
                  placeholder="Optional"
                />
              </div>
            </div>
            <DialogFooter className="mt-4">
              <DialogClose asChild>
                <Button type="button" variant="outline">Cancel</Button>
              </DialogClose>
              <Button type="submit" disabled={saveFund.isPending}>
                {saveFund.isPending ? "Saving…" : editing ? "Save changes" : "Create fund"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Allocate / withdraw */}
      <Dialog open={moving !== null} onOpenChange={(open) => !open && setMoving(null)}>
        <DialogContent className="max-w-[95vw] sm:max-w-sm">
          <DialogHeader>
            <DialogTitle>
              {moving?.kind === "withdraw" ? "Withdraw from" : "Allocate to"} {moving?.fund.name}
            </DialogTitle>
          </DialogHeader>
          <form onSubmit={submitMove}>
            <div className="space-y-4 py-2">
              {moveError && <ErrorBox>{moveError}</ErrorBox>}
              <p className="text-xs text-muted-foreground">
                {moving?.kind === "withdraw"
                  ? "Releases earmarked money back to the account's unallocated balance."
                  : "Earmarks money already in the account. No transaction is created."}
              </p>
              <div className="space-y-1">
                <Label htmlFor="move-amount">Amount</Label>
                <Input
                  id="move-amount"
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={moveAmount}
                  onChange={(e) => setMoveAmount(e.target.value)}
                  placeholder={
                    moving?.kind === "allocate" && moving.fund.required_monthly
                      ? moving.fund.required_monthly.toFixed(2)
                      : "0.00"
                  }
                  autoFocus
                  required
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="move-note">Note</Label>
                <Input
                  id="move-note"
                  value={moveNote}
                  onChange={(e) => setMoveNote(e.target.value)}
                  placeholder="Optional"
                  maxLength={255}
                />
              </div>
            </div>
            <DialogFooter className="mt-4">
              <DialogClose asChild>
                <Button type="button" variant="outline">Cancel</Button>
              </DialogClose>
              <Button type="submit" disabled={contribute.isPending}>
                {contribute.isPending ? "Saving…" : moving?.kind === "withdraw" ? "Withdraw" : "Allocate"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <HistoryDialog fund={historyFor} onClose={() => setHistoryFor(null)} />
    </div>
  );
}
