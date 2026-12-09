import { Split } from "lucide-react";
import { Label } from "@/components/ui/label";
import { SearchableSelect } from "@/components/ui/searchable-select";
import type { CategoryOut } from "@/api/categories";
import type { TransactionType } from "@/api/transactions";
import { emptySplitRow, type SplitRow } from "@/lib/splits";
import { SplitEditor } from "./SplitEditor";

interface CategoryFieldProps {
  type: TransactionType;
  categories: CategoryOut[];
  categoryId: string;
  onCategoryChange: (categoryId: string) => void;
  /** Empty when the transaction is not split. */
  splits: SplitRow[];
  onSplitsChange: (rows: SplitRow[]) => void;
  /** The amount as typed, for the split editor's running total. */
  total: string;
  disabled?: boolean;
  /** Transfers and linked payments cannot be split. */
  allowSplit?: boolean;
}

/** The transaction form's category picker, switchable to a split across categories. */
export function CategoryField({
  type,
  categories,
  categoryId,
  onCategoryChange,
  splits,
  onSplitsChange,
  total,
  disabled,
  allowSplit = true,
}: CategoryFieldProps) {
  const canSplit = allowSplit && !disabled && (type === "expense" || type === "income");
  const isSplit = canSplit && splits.length > 0;

  function startSplit() {
    // Carry the chosen category and the full amount into the first row.
    onSplitsChange([
      { category_id: categoryId !== "none" ? categoryId : "", amount: total },
      emptySplitRow(),
    ]);
  }

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <Label>{isSplit ? "Categories (split)" : "Category"}</Label>
        {canSplit && (
          <button
            type="button"
            className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
            onClick={() => (isSplit ? onSplitsChange([]) : startSplit())}
          >
            <Split className="h-3 w-3" />
            {isSplit ? "Use one category" : "Split"}
          </button>
        )}
      </div>
      {isSplit ? (
        <SplitEditor
          total={total}
          type={type as "expense" | "income"}
          categories={categories}
          rows={splits}
          onChange={onSplitsChange}
        />
      ) : (
        <SearchableSelect
          disabled={disabled}
          value={categoryId}
          onValueChange={onCategoryChange}
          options={[
            { value: "none", label: "Uncategorized" },
            ...[...categories]
              .filter((c) => c.type === type)
              .sort((a, b) => a.name.localeCompare(b.name))
              .map((c) => ({ value: c.id, label: c.name })),
          ]}
          placeholder="Uncategorized"
        />
      )}
    </div>
  );
}
