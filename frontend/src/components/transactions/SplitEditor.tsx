import { Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SearchableSelect } from "@/components/ui/searchable-select";
import type { CategoryOut } from "@/api/categories";
import { emptySplitRow, splitRemaining, splitStatus, type SplitRow } from "@/lib/splits";
import { cn, formatCurrency } from "@/lib/utils";

interface SplitEditorProps {
  /** The transaction amount as typed in the form. */
  total: string;
  type: "expense" | "income";
  categories: CategoryOut[];
  rows: SplitRow[];
  onChange: (rows: SplitRow[]) => void;
}

/** Divide one transaction's total across several categories. */
export function SplitEditor({ total, type, categories, rows, onChange }: SplitEditorProps) {
  const remaining = splitRemaining(total, rows);
  const status = splitStatus(total, rows);
  const options = categories
    .filter((c) => c.type === type)
    .sort((a, b) => a.name.localeCompare(b.name))
    .map((c) => ({ value: c.id, label: c.name }));

  const update = (index: number, patch: Partial<SplitRow>) =>
    onChange(rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));

  return (
    <div className="space-y-2 rounded-md border p-2" data-testid="split-editor">
      {rows.map((row, index) => (
        <div key={index} className="flex items-center gap-2">
          <div className="flex-1 min-w-0">
            <SearchableSelect
              value={row.category_id}
              onValueChange={(v) => update(index, { category_id: v })}
              options={options}
              placeholder="Category…"
            />
          </div>
          <Input
            type="number"
            step="0.01"
            min="0.01"
            placeholder="0.00"
            aria-label={`Split ${index + 1} amount`}
            className="w-24"
            value={row.amount}
            onChange={(e) => update(index, { amount: e.target.value })}
          />
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="h-8 w-8 shrink-0 text-muted-foreground"
            aria-label={`Remove split ${index + 1}`}
            disabled={rows.length <= 2}
            onClick={() => onChange(rows.filter((_, i) => i !== index))}
          >
            <X className="h-4 w-4" />
          </Button>
        </div>
      ))}
      <div className="flex items-center justify-between gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            // A new row starts with whatever is still unallocated.
            onChange([...rows, { ...emptySplitRow(), amount: remaining > 0 ? (remaining / 100).toFixed(2) : "" }])
          }
        >
          <Plus className="h-3.5 w-3.5 mr-1" />
          Add split
        </Button>
        <span
          data-testid="split-status"
          className={cn(
            "text-xs",
            status.kind === "complete"
              ? "text-emerald-600"
              : status.kind === "incomplete"
                ? "text-muted-foreground"
                : "text-destructive",
          )}
        >
          {status.kind === "complete"
            ? "Fully allocated"
            : status.kind === "incomplete"
              ? status.hint
              : status.kind === "short"
                ? `${formatCurrency(status.cents / 100)} left to allocate`
                : `${formatCurrency(status.cents / 100)} over the total`}
        </span>
      </div>
    </div>
  );
}
