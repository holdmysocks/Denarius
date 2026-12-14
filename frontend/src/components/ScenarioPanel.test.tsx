import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/api/client", () => ({ default: {} }));

import { ScenarioBaselineOptions } from "./ScenarioPanel";

describe("ScenarioBaselineOptions", () => {
  it("renders unchecked toggles and hides overlap exclusion when budgets are off", () => {
    const html = renderToStaticMarkup(
      <ScenarioBaselineOptions
        includeExtraExpenses={false}
        onIncludeExtraExpensesChange={vi.fn()}
        includeBudgets={false}
        onIncludeBudgetsChange={vi.fn()}
        excludeOverlappingBudgets={true}
        onExcludeOverlappingBudgetsChange={vi.fn()}
      />,
    );

    expect(html).toContain("Include extra expenses");
    expect(html).toContain("Include category budgets");
    expect(html).toContain('aria-checked="false"');
    expect(html).not.toContain("Exclude recurring overlaps");
  });

  it("shows and checks Exclude recurring overlaps when category budgets are enabled", () => {
    const html = renderToStaticMarkup(
      <ScenarioBaselineOptions
        includeExtraExpenses={true}
        onIncludeExtraExpensesChange={vi.fn()}
        includeBudgets={true}
        onIncludeBudgetsChange={vi.fn()}
        excludeOverlappingBudgets={true}
        onExcludeOverlappingBudgetsChange={vi.fn()}
      />,
    );

    expect(html).toContain("Exclude recurring overlaps");
    expect(html).toContain('id="scenario-exclude-overlaps"');
    expect(html).toContain('aria-checked="true"');
  });
});
