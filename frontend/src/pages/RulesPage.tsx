import { useState } from "react";
import { ArrowDown, ArrowUp, Pencil, Plus, Trash2, Wand2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { RuleDialog } from "@/components/transactions/RuleDialog";
import {
  MATCH_TYPE_LABELS,
  useApplyPreview,
  useApplyRules,
  useDeleteRule,
  useReorderRules,
  useRules,
  useUpdateRule,
  type RuleOut,
} from "@/api/rules";
import { cn, formatCurrency } from "@/lib/utils";

function amountRange(rule: RuleOut): string | null {
  if (rule.amount_min != null && rule.amount_max != null) {
    return `${formatCurrency(rule.amount_min)} – ${formatCurrency(rule.amount_max)}`;
  }
  if (rule.amount_min != null) return `${formatCurrency(rule.amount_min)} or more`;
  if (rule.amount_max != null) return `up to ${formatCurrency(rule.amount_max)}`;
  return null;
}

export default function RulesPage() {
  const { data: rules = [], isLoading, isError } = useRules();
  const updateRule = useUpdateRule();
  const deleteRule = useDeleteRule();
  const reorder = useReorderRules();
  const applyRules = useApplyRules();

  const [dialogOpen, setDialogOpen] = useState(false);
  const [editing, setEditing] = useState<RuleOut | undefined>();
  const [deleting, setDeleting] = useState<RuleOut | null>(null);
  const [applyOpen, setApplyOpen] = useState(false);
  const [applied, setApplied] = useState<number | null>(null);
  const preview = useApplyPreview(null, applyOpen && applied === null);

  function move(index: number, by: number) {
    const ids = rules.map((r) => r.id);
    const target = index + by;
    if (target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target], ids[index]];
    reorder.mutate(ids);
  }

  return (
    <div className="p-3 sm:p-6 space-y-4 sm:space-y-6 max-w-5xl mx-auto">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Rules</h1>
          <p className="text-muted-foreground text-sm">
            Categorise transactions automatically when they are added without a category.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            className="flex items-center gap-2"
            disabled={rules.length === 0}
            onClick={() => { setApplied(null); setApplyOpen(true); }}
          >
            <Wand2 className="h-4 w-4" />
            Apply to existing
          </Button>
          <Button className="flex items-center gap-2" onClick={() => { setEditing(undefined); setDialogOpen(true); }}>
            <Plus className="h-4 w-4" />
            Add Rule
          </Button>
        </div>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base">Rules, in order</CardTitle>
          <p className="text-xs text-muted-foreground">
            The first rule that matches wins. Rules never change a category you picked yourself.
          </p>
        </CardHeader>
        <CardContent className="p-0">
          {isLoading ? (
            <div className="px-6 py-12 text-center text-sm text-muted-foreground">Loading…</div>
          ) : isError ? (
            <div className="px-6 py-4 text-sm text-destructive">Failed to load rules.</div>
          ) : rules.length === 0 ? (
            <div className="px-6 py-12 text-center text-muted-foreground text-sm">
              No rules yet. Add one here, or use the wand on any transaction to make a rule from it.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b bg-muted/50">
                    <th className="px-2 py-3 w-20" />
                    <th className="text-left px-4 py-3 font-medium text-muted-foreground">When the description</th>
                    <th className="text-left px-4 py-3 font-medium text-muted-foreground">Set</th>
                    <th className="text-left px-4 py-3 font-medium text-muted-foreground">On</th>
                    <th className="px-4 py-3" />
                  </tr>
                </thead>
                <tbody>
                  {rules.map((rule, index) => {
                    const range = amountRange(rule);
                    return (
                      <tr key={rule.id} className={cn("border-b last:border-0", !rule.is_enabled && "opacity-60")}>
                        <td className="px-2 py-2 whitespace-nowrap">
                          <Button variant="ghost" size="icon" className="h-7 w-7" aria-label="Move up" disabled={index === 0 || reorder.isPending} onClick={() => move(index, -1)}>
                            <ArrowUp className="h-4 w-4" />
                          </Button>
                          <Button variant="ghost" size="icon" className="h-7 w-7" aria-label="Move down" disabled={index === rules.length - 1 || reorder.isPending} onClick={() => move(index, 1)}>
                            <ArrowDown className="h-4 w-4" />
                          </Button>
                        </td>
                        <td className="px-4 py-3">
                          <div>
                            <span className="text-muted-foreground">{MATCH_TYPE_LABELS[rule.match_type]} </span>
                            <span className="font-medium">“{rule.pattern}”</span>
                          </div>
                          {(range || rule.name) && (
                            <div className="text-xs text-muted-foreground mt-0.5">
                              {[rule.name, range && `amount ${range}`].filter(Boolean).join(" · ")}
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-1.5">
                            {rule.category && (
                              <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: rule.category.color }} />
                            )}
                            <span>{rule.category?.name ?? "—"}</span>
                            {rule.category && (
                              <span className="text-xs text-muted-foreground capitalize">({rule.category.type})</span>
                            )}
                          </div>
                          {(rule.account_name || rule.expense_account_name) && (
                            <div className="text-xs text-muted-foreground mt-0.5">
                              {[rule.account_name, rule.expense_account_name].filter(Boolean).join(" · ")}
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3">
                          <Switch
                            checked={rule.is_enabled}
                            onCheckedChange={(checked) => updateRule.mutate({ id: rule.id, data: { is_enabled: checked } })}
                          />
                        </td>
                        <td className="px-4 py-3 text-right whitespace-nowrap">
                          <Button variant="ghost" size="icon" className="h-8 w-8 text-muted-foreground hover:text-foreground" aria-label="Edit rule" onClick={() => { setEditing(rule); setDialogOpen(true); }}>
                            <Pencil className="h-4 w-4" />
                          </Button>
                          <Button variant="ghost" size="icon" className="h-8 w-8 text-muted-foreground hover:text-destructive" aria-label="Delete rule" onClick={() => setDeleting(rule)}>
                            <Trash2 className="h-4 w-4" />
                          </Button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      <RuleDialog open={dialogOpen} onOpenChange={setDialogOpen} rule={editing} />

      <Dialog open={applyOpen} onOpenChange={setApplyOpen}>
        <DialogContent className="max-w-[95vw] sm:max-w-sm">
          <DialogHeader>
            <DialogTitle>Apply rules to existing transactions</DialogTitle>
          </DialogHeader>
          {applied !== null ? (
            <p className="text-sm" data-testid="apply-result">
              {applied === 0 ? "Nothing needed categorising." : `Categorised ${applied} transaction${applied === 1 ? "" : "s"}.`}
            </p>
          ) : preview.isLoading ? (
            <p className="text-sm text-muted-foreground">Checking your uncategorised transactions…</p>
          ) : preview.isError ? (
            <p className="text-sm text-destructive">Couldn't check your transactions. Please try again.</p>
          ) : (
            <p className="text-sm text-muted-foreground" data-testid="apply-preview">
              {preview.data?.count
                ? <><span className="font-semibold text-foreground">{preview.data.count}</span> uncategorised transaction{preview.data.count === 1 ? "" : "s"} match your rules and will be categorised. Amounts, accounts and already-categorised transactions are not changed.</>
                : "None of your uncategorised transactions match a rule."}
            </p>
          )}
          {applyRules.isError && <p className="text-sm text-destructive">Couldn't apply the rules. Please try again.</p>}
          <DialogFooter className="mt-2">
            <DialogClose asChild>
              <Button variant="outline">{applied !== null ? "Close" : "Cancel"}</Button>
            </DialogClose>
            {applied === null && (
              <Button
                disabled={!preview.data?.count || applyRules.isPending}
                onClick={async () => {
                  try {
                    setApplied((await applyRules.mutateAsync(null)).count);
                  } catch {
                    // Shown through applyRules.isError above.
                  }
                }}
              >
                {applyRules.isPending ? "Applying…" : "Apply"}
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={deleting !== null} onOpenChange={(open) => { if (!open) setDeleting(null); }}>
        <DialogContent className="max-w-[95vw] sm:max-w-sm">
          <DialogHeader>
            <DialogTitle>Delete rule?</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            Transactions it already categorised keep their category.
          </p>
          <DialogFooter className="mt-4">
            <DialogClose asChild>
              <Button variant="outline">Cancel</Button>
            </DialogClose>
            <Button
              variant="destructive"
              disabled={deleteRule.isPending}
              onClick={() => { if (deleting) deleteRule.mutate(deleting.id, { onSettled: () => setDeleting(null) }); }}
            >
              Delete
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
