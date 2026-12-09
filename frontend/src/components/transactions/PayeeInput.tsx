import { useState } from "react";
import { Input } from "@/components/ui/input";
import { usePayees, type PayeeSuggestion } from "@/api/transactions";
import { useDebounced } from "@/lib/useDebounced";
import { cn } from "@/lib/utils";

interface PayeeInputProps {
  value: string;
  onChange: (value: string) => void;
  /** Called when a suggestion is chosen, after onChange with its description. */
  onPick?: (payee: PayeeSuggestion) => void;
  placeholder?: string;
  required?: boolean;
}

/** Description field that suggests payees used before. */
export function PayeeInput({ value, onChange, onPick, placeholder, required }: PayeeInputProps) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const query = useDebounced(value, 200);
  const { data = [] } = usePayees(query, open);
  const current = value.trim().toLowerCase();
  const suggestions = open ? data.filter((p) => p.description.toLowerCase() !== current).slice(0, 6) : [];

  function pick(payee: PayeeSuggestion) {
    onChange(payee.description);
    onPick?.(payee);
    setOpen(false);
    setActive(-1);
  }

  return (
    <div className="relative">
      <Input
        value={value}
        placeholder={placeholder}
        required={required}
        autoComplete="off"
        role="combobox"
        aria-expanded={suggestions.length > 0}
        aria-autocomplete="list"
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setActive(-1);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={(e) => {
          if (suggestions.length === 0) return;
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setActive((i) => (i + 1) % suggestions.length);
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((i) => (i <= 0 ? suggestions.length - 1 : i - 1));
          } else if (e.key === "Enter" && active >= 0) {
            e.preventDefault();
            pick(suggestions[active]);
          } else if (e.key === "Escape") {
            setOpen(false);
          }
        }}
      />
      {suggestions.length > 0 && (
        <ul
          role="listbox"
          className="absolute z-50 mt-1 w-full max-h-56 overflow-y-auto rounded-md border bg-popover text-popover-foreground shadow-md py-1"
        >
          {suggestions.map((payee, index) => (
            <li
              key={payee.description.toLowerCase()}
              role="option"
              aria-selected={index === active}
              // mousedown, not click: the input's blur would close the list first.
              onMouseDown={(e) => {
                e.preventDefault();
                pick(payee);
              }}
              onMouseEnter={() => setActive(index)}
              className={cn("px-3 py-1.5 text-sm cursor-pointer truncate", index === active && "bg-accent text-accent-foreground")}
            >
              {payee.description}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
