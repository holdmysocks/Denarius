import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { SearchableSelect } from "@/components/ui/searchable-select";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useAccounts } from "@/api/accounts";
import { useCategories } from "@/api/categories";
import { useExpenseAccounts, type ExpenseAccountOut } from "@/api/expenseAccounts";
import {
  MATCH_TYPE_LABELS,
  useCreateRule,
  useUpdateRule,
  type RuleInput,
  type RuleMatchType,
  type RuleOut,
} from "@/api/rules";

interface RuleDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Edit this rule; omit to create one. */
  rule?: RuleOut;
  /** Starting values for a new rule, e.g. from a transaction. */
  initial?: Partial<RuleInput>;
  onSaved?: (rule: RuleOut) => void;
}

export function RuleDialog({ open, onOpenChange, rule, initial, onSaved }: RuleDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[95vw] sm:max-w-md max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{rule ? "Edit Rule" : "New Rule"}</DialogTitle>
        </DialogHeader>
        {/* Mounted only while open so the form always starts from the current values. */}
        {open && (
          <RuleForm
            rule={rule}
            initial={initial}
            onSaved={(saved) => {
              onSaved?.(saved);
              onOpenChange(false);
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function RuleForm({
  rule,
  initial,
  onSaved,
}: Pick<RuleDialogProps, "rule" | "initial"> & { onSaved: (rule: RuleOut) => void }) {
  const source = rule ?? initial ?? {};
  const [name, setName] = useState(source.name ?? "");
  const [matchType, setMatchType] = useState<RuleMatchType>(source.match_type ?? "contains");
  const [pattern, setPattern] = useState(source.pattern ?? "");
  const [amountMin, setAmountMin] = useState(source.amount_min != null ? String(source.amount_min) : "");
  const [amountMax, setAmountMax] = useState(source.amount_max != null ? String(source.amount_max) : "");
  const [categoryId, setCategoryId] = useState(source.category_id ?? "");
  const [accountId, setAccountId] = useState(source.account_id ?? "none");
  const [expenseAccountId, setExpenseAccountId] = useState(source.expense_account_id ?? "none");
  const [error, setError] = useState<string | null>(null);

  const { data: categories = [] } = useCategories();
  const { data: accounts = [] } = useAccounts();
  const { data: expenseAccounts = [] } = useExpenseAccounts();
  const createRule = useCreateRule();
  const updateRule = useUpdateRule();
  const saving = createRule.isPending || updateRule.isPending;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    // The dialog can sit inside another form's dialog (a transaction row).
    e.stopPropagation();
    setError(null);
    const min = amountMin === "" ? null : parseFloat(amountMin);
    const max = amountMax === "" ? null : parseFloat(amountMax);
    if (!pattern.trim()) return setError("Enter the text to look for.");
    if (!categoryId) return setError("Choose the category to assign.");
    if ((min !== null && (isNaN(min) || min < 0)) || (max !== null && (isNaN(max) || max < 0))) {
      return setError("Amounts must be zero or more.");
    }
    if (min !== null && max !== null && min > max) return setError("The minimum amount is above the maximum.");

    const data: RuleInput = {
      name: name.trim() || null,
      match_type: matchType,
      pattern: pattern.trim(),
      amount_min: min,
      amount_max: max,
      category_id: categoryId,
      account_id: accountId === "none" ? null : accountId,
      expense_account_id: expenseAccountId === "none" ? null : expenseAccountId,
    };
    try {
      onSaved(rule ? await updateRule.mutateAsync({ id: rule.id, data }) : await createRule.mutateAsync(data));
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
      setError(typeof detail === "string" ? detail : "Failed to save the rule. Please try again.");
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error && (
        <div className="rounded-md bg-destructive/10 border border-destructive/30 text-destructive text-sm px-3 py-2">
          {error}
        </div>
      )}
      <div className="space-y-1">
        <Label>When the description</Label>
        <div className="flex gap-2">
          <Select value={matchType} onValueChange={(v) => setMatchType(v as RuleMatchType)}>
            <SelectTrigger className="w-36 shrink-0"><SelectValue /></SelectTrigger>
            <SelectContent>
              {(Object.keys(MATCH_TYPE_LABELS) as RuleMatchType[]).map((type) => (
                <SelectItem key={type} value={type}>{MATCH_TYPE_LABELS[type]}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Input
            placeholder="e.g. lidl"
            aria-label="Text to match"
            value={pattern}
            onChange={(e) => setPattern(e.target.value)}
          />
        </div>
        <p className="text-xs text-muted-foreground">Upper and lower case are treated the same.</p>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div className="space-y-1">
          <Label>Amount from (optional)</Label>
          <Input type="number" step="0.01" min="0" placeholder="Any" value={amountMin} onChange={(e) => setAmountMin(e.target.value)} />
        </div>
        <div className="space-y-1">
          <Label>Amount to (optional)</Label>
          <Input type="number" step="0.01" min="0" placeholder="Any" value={amountMax} onChange={(e) => setAmountMax(e.target.value)} />
        </div>
      </div>
      <div className="space-y-1">
        <Label>Set category</Label>
        <SearchableSelect
          value={categoryId}
          onValueChange={setCategoryId}
          options={[...categories]
            .filter((c) => c.type === "expense" || c.type === "income")
            .sort((a, b) => a.type.localeCompare(b.type) || a.name.localeCompare(b.name))
            .map((c) => ({ value: c.id, label: c.name, group: c.type === "expense" ? "Expense" : "Income" }))}
          placeholder="Select…"
        />
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div className="space-y-1">
          <Label>Set asset account (optional)</Label>
          <SearchableSelect
            value={accountId}
            onValueChange={setAccountId}
            options={[{ value: "none", label: "Leave as is" }, ...accounts.map((a) => ({ value: a.id, label: a.name }))]}
            placeholder="Leave as is"
          />
        </div>
        <div className="space-y-1">
          <Label>Set expense account (optional)</Label>
          <SearchableSelect
            value={expenseAccountId}
            onValueChange={setExpenseAccountId}
            options={[
              { value: "none", label: "Leave as is" },
              ...(expenseAccounts as ExpenseAccountOut[]).map((a) => ({ value: a.id, label: a.name })),
            ]}
            placeholder="Leave as is"
          />
        </div>
      </div>
      <p className="text-xs text-muted-foreground">
        The asset account is used by quick add and Shortcuts when you don't name one.
      </p>
      <div className="space-y-1">
        <Label>Name (optional)</Label>
        <Input placeholder="e.g. Weekly shop" value={name} maxLength={100} onChange={(e) => setName(e.target.value)} />
      </div>
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" variant="outline">Cancel</Button>
        </DialogClose>
        <Button type="submit" disabled={saving}>{saving ? "Saving…" : "Save Rule"}</Button>
      </DialogFooter>
    </form>
  );
}
