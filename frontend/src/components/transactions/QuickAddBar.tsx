import { useEffect, useMemo, useRef, useState } from "react";
import { Zap } from "lucide-react";
import { Input } from "@/components/ui/input";
import { useAccounts } from "@/api/accounts";
import { useCategories } from "@/api/categories";
import { useExpenseAccounts } from "@/api/expenseAccounts";
import { useRuleMatch } from "@/api/rules";
import { useCreateTransaction, usePayees } from "@/api/transactions";
import { localeIsDayFirst, parseQuickAdd } from "@/lib/quickAdd";
import { useDebounced } from "@/lib/useDebounced";
import { cn, formatCurrency, formatDate, todayString } from "@/lib/utils";
import { useSettingsStore } from "@/store/settingsStore";

const LAST_ACCOUNT_KEY = "denarius.quickAdd.lastAccount";
// No date-format setting exists, so "12/08" is read the way the browser locale writes dates.
const DAY_FIRST = localeIsDayFirst();

function Field({ label, value, hint, muted }: { label: string; value: string; hint?: string; muted?: boolean }) {
  return (
    <span className="inline-flex items-baseline gap-1 rounded-md border bg-muted/40 px-2 py-0.5">
      <span className="text-muted-foreground">{label}</span>
      <span className={cn("font-medium", muted && "text-muted-foreground font-normal")}>{value}</span>
      {hint && <span className="text-muted-foreground">({hint})</span>}
    </span>
  );
}

/**
 * One-line entry: `42.50 groceries lidl yesterday`, Enter to save.
 * The preview shows exactly what will be saved.
 */
export function QuickAddBar({ className }: { className?: string }) {
  const { timezone } = useSettingsStore();
  const { data: accounts = [] } = useAccounts();
  const { data: categories = [] } = useCategories();
  const { data: allExpenseAccounts = [] } = useExpenseAccounts();
  const expenseAccounts = useMemo(() => allExpenseAccounts.filter((a) => a.is_active), [allExpenseAccounts]);
  const createTx = useCreateTransaction();
  const inputRef = useRef<HTMLInputElement>(null);

  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [lastAccount, setLastAccount] = useState<string | null>(() => {
    try {
      return localStorage.getItem(LAST_ACCOUNT_KEY);
    } catch {
      return null;
    }
  });

  useEffect(() => {
    if (!saved) return;
    const timer = setTimeout(() => setSaved(null), 5000);
    return () => clearTimeout(timer);
  }, [saved]);

  const today = todayString(timezone);
  const parsed = useMemo(
    () => parseQuickAdd(text, { categories, accounts, expenseAccounts, today, dayFirst: DAY_FIRST }),
    [text, categories, accounts, expenseAccounts, today],
  );

  // Lookups run on the settled description; while it is still changing they
  // are ignored so a stale answer is never saved.
  const description = parsed.description.trim();
  const lookup = useDebounced(description, 250);
  const settled = lookup === description;
  const { data: payees = [] } = usePayees(lookup, lookup.length >= 2);
  const { data: ruleMatch = null } = useRuleMatch(parsed.categoryId ? "" : lookup, parsed.amount, parsed.type);

  const rule = settled && !parsed.categoryId ? ruleMatch : null;
  const known = settled ? payees.find((p) => p.description.toLowerCase() === description.toLowerCase()) : undefined;
  const history = known && known.type !== "transfer" && (!parsed.typeIsExplicit || known.type === parsed.type) ? known : null;

  const type: "expense" | "income" =
    parsed.typeIsExplicit || rule ? parsed.type : ((history?.type as "expense" | "income" | undefined) ?? parsed.type);
  const validCategory = (id: string | null | undefined) =>
    id && categories.some((c) => c.id === id && c.type === type) ? id : null;
  const validAccount = (id: string | null | undefined) => (id && accounts.some((a) => a.id === id) ? id : null);

  const typedCategory = validCategory(parsed.categoryId);
  const ruleCategory = validCategory(rule?.category_id);
  const historyCategory = validCategory(history?.category_id);
  const categoryId = typedCategory ?? ruleCategory ?? historyCategory;
  const categorySource = typedCategory ? undefined : ruleCategory ? "rule" : historyCategory ? "last time" : undefined;

  const accountId =
    validAccount(parsed.accountId) ??
    validAccount(rule?.account_id) ??
    validAccount(history?.account_id) ??
    validAccount(lastAccount) ??
    (accounts.length === 1 ? accounts[0].id : null);
  const validExpenseAccount = (id: string | null | undefined) =>
    id && expenseAccounts.some((a) => a.id === id) ? id : null;
  // Expense accounts only apply to spending.
  const expenseAccountId =
    type === "expense"
      ? (validExpenseAccount(parsed.expenseAccountId) ??
        validExpenseAccount(rule?.expense_account_id) ??
        validExpenseAccount(history?.expense_account_id))
      : null;

  const categoryName = categories.find((c) => c.id === categoryId)?.name;
  const accountName = accounts.find((a) => a.id === accountId)?.name;
  const expenseAccountName = expenseAccounts.find((a) => a.id === expenseAccountId)?.name;
  // With nothing typed beyond names, the category doubles as the description.
  const label = description || categoryName || null;
  const suggestions = description.length >= 2
    ? payees.filter((p) => p.description.toLowerCase() !== description.toLowerCase()).slice(0, 5)
    : [];

  function applyPayee(payee: string) {
    setText(`${parsed.rest} ${payee}`.trim() + " ");
    inputRef.current?.focus();
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSaved(null);
    if (!text.trim()) return;
    if (parsed.amount === null) return setError("Start with an amount, e.g. 42.50 groceries lidl");
    if (!accountId) return setError("Which account? Add @ and its name, e.g. @checking");

    try {
      await createTx.mutateAsync({
        date: parsed.date,
        amount: parsed.amount,
        type,
        account_id: accountId,
        description: label,
        // Left empty, the server's rules still get a chance to fill it in.
        category_id: categoryId,
        expense_account_id: expenseAccountId,
      });
      try {
        localStorage.setItem(LAST_ACCOUNT_KEY, accountId);
      } catch {
        // Storage can be unavailable (private mode); the bar still works.
      }
      setLastAccount(accountId);
      setSaved(
        [`Added ${type === "income" ? "+" : "-"}${formatCurrency(parsed.amount)}`, label, formatDate(parsed.date)]
          .filter(Boolean)
          .join(" · "),
      );
      setText("");
    } catch (err: unknown) {
      const resp = (err as { response?: { status?: number; headers?: Record<string, string> } }).response;
      setError(
        resp?.status === 409 && resp.headers?.["x-conflict"] === "once_per_month"
          ? "That category is once per month and already used. Use Add Transaction to record an extra payment."
          : "Couldn't add the transaction. Please try again.",
      );
    }
  }

  return (
    <form onSubmit={handleSubmit} className={cn("space-y-2", className)} data-testid="quick-add">
      <div className="relative">
        <Zap className="absolute left-2.5 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground pointer-events-none" />
        <Input
          ref={inputRef}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setError(null);
          }}
          onKeyDown={(e) => {
            // Tab completes the first suggested payee.
            if (e.key === "Tab" && !e.shiftKey && suggestions.length > 0) {
              e.preventDefault();
              applyPayee(suggestions[0].description);
            }
          }}
          className="pl-8"
          placeholder="Quick add: 42.50 groceries lidl yesterday — press Enter to save"
          aria-label="Quick add transaction"
          autoComplete="off"
          disabled={createTx.isPending}
        />
      </div>

      {text.trim() && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs" aria-live="polite" data-testid="quick-add-preview">
          {parsed.amount === null ? (
            <Field label="Amount" value="missing" muted />
          ) : (
            <Field label={type === "income" ? "Income" : "Expense"} value={formatCurrency(parsed.amount)} />
          )}
          <Field label="Category" value={categoryName ?? "Uncategorized"} hint={categorySource} muted={!categoryName} />
          <Field
            label="Description"
            value={label ?? "—"}
            hint={!description && label ? "from category" : undefined}
            muted={!description}
          />
          {expenseAccountName && <Field label="Spent at" value={expenseAccountName} />}
          <Field label="Date" value={parsed.dateIsExplicit ? formatDate(parsed.date) : "Today"} />
          <Field label="Account" value={accountName ?? "add @account"} muted={!accountName} />
        </div>
      )}

      {suggestions.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-muted-foreground">Payees:</span>
          {suggestions.map((payee, index) => (
            <button
              key={payee.description.toLowerCase()}
              type="button"
              onClick={() => applyPayee(payee.description)}
              className="rounded-full border px-2 py-0.5 hover:bg-accent hover:text-accent-foreground"
            >
              {payee.description}
              {index === 0 && <span className="ml-1 text-muted-foreground">Tab</span>}
            </button>
          ))}
        </div>
      )}

      {error && <p className="text-xs text-destructive" role="alert">{error}</p>}
      {saved && <p className="text-xs text-emerald-600" role="status">{saved}</p>}
    </form>
  );
}
