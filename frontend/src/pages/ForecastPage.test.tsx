import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/api/client", () => ({ default: {} }));

import { BudgetInclusionCard } from "./ForecastPage";

describe("BudgetInclusionCard", () => {
  it("hides the overlap toggle and warning when budgets are off", () => {
    const html = renderToStaticMarkup(
      <BudgetInclusionCard
        includeBudgets={false}
        onIncludeBudgetsChange={vi.fn()}
        excludeOverlappingBudgets={false}
        onExcludeOverlappingBudgetsChange={vi.fn()}
        overlapCount={12}
        overlappingBudgetsExcluded={false}
      />,
    );

    expect(html).toContain("Include category budgets as expenses");
    expect(html).not.toContain("Exclude categories already covered by recurring items");
    expect(html).not.toContain("counted twice");
  });

  it("shows the overlap toggle and double-count warning when overlaps remain included", () => {
    const html = renderToStaticMarkup(
      <BudgetInclusionCard
        includeBudgets={true}
        onIncludeBudgetsChange={vi.fn()}
        excludeOverlappingBudgets={false}
        onExcludeOverlappingBudgetsChange={vi.fn()}
        overlapCount={12}
        overlappingBudgetsExcluded={false}
      />,
    );

    expect(html).toContain("Exclude categories already covered by recurring items");
    expect(html).toContain('id="exclude-overlapping-budgets"');
    expect(html).toContain("12 categories are budgeted");
    expect(html).toContain("counted twice");
  });

  it("replaces the warning with an excluded notice when overlapping budgets are skipped", () => {
    const html = renderToStaticMarkup(
      <BudgetInclusionCard
        includeBudgets={true}
        onIncludeBudgetsChange={vi.fn()}
        excludeOverlappingBudgets={true}
        onExcludeOverlappingBudgetsChange={vi.fn()}
        overlapCount={12}
        overlappingBudgetsExcluded={true}
      />,
    );

    expect(html).toContain('aria-checked="true"');
    expect(html).not.toContain("that spend is counted twice here");
    expect(html).toContain(
      "12 categories already covered by a recurring bill or subscription are excluded from Category Budgets.",
    );
  });
});
