import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { overview, suggestions, idle } = vi.hoisted(() => ({
  overview: vi.fn(),
  suggestions: vi.fn(),
  idle: () => ({ mutate: () => {}, mutateAsync: async () => {}, isPending: false, isError: false }),
}));

vi.mock("@/api/client", () => ({ default: {} }));
vi.mock("@/api/accounts", () => ({ useAccounts: () => ({ data: [] }) }));
vi.mock("@/api/categories", () => ({ useCategories: () => ({ data: [] }) }));
vi.mock("@/api/subscriptions", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/api/subscriptions")>()),
  useSubscriptionOverview: () => overview(),
  useSubscriptionSuggestions: () => suggestions(),
  useDismissals: () => ({ data: [] }),
  useAcceptDrift: idle,
  useDismissDrift: idle,
  useIgnoreSuggestion: idle,
  useCreateFromSuggestion: idle,
  useRestoreDismissal: idle,
}));

import InsightsTab, { DriftBadge, DriftDetail } from "./InsightsTab";
import type { PriceDrift } from "@/api/subscriptions";

const drift: PriceDrift = {
  old_amount: 30,
  new_amount: 34,
  change: 4,
  percent_change: 13.3,
  annual_impact: 48,
  direction: "increase",
  since_date: "2026-12-04",
  occurrences: 1,
  previous_amount: 30,
};

const item = {
  id: "gym",
  name: "Gym",
  type: "subscription",
  frequency: "monthly",
  amount: 30,
  monthly_cost: 30,
  yearly_cost: 360,
  next_due_date: "2026-12-29",
  category_id: null,
  drift,
};

beforeEach(() => {
  overview.mockReturnValue({
    isLoading: false,
    isError: false,
    data: { total_monthly: 73.33, total_yearly: 880, drift_count: 1, items: [{ ...item, id: "w", name: "Milk", drift: null, yearly_cost: 520 }, item] },
  });
  suggestions.mockReturnValue({
    isLoading: false,
    isError: false,
    data: [{
      key: "netflix com|monthly", name: "NETFLIX.COM 4821", frequency: "monthly", typical_amount: 15.99,
      last_amount: 15.99, last_date: "2026-11-03", next_expected_date: "2026-12-03", occurrences: 5,
      monthly_cost: 15.99, yearly_cost: 191.88, account_id: "a", category_id: null, expense_account_id: null,
      category_conflict: false,
    }],
  });
});

describe("InsightsTab", () => {
  it("shows totals, the cost table with a drift flag, and suggestions with actions", () => {
    const html = renderToStaticMarkup(<InsightsTab />);
    expect(html).toContain("$73.33");
    expect(html).toContain("$880.00");
    expect(html).toContain("1 price change · 1 possible subscription");
    expect(html.indexOf("Milk")).toBeLessThan(html.indexOf("Gym")); // server order (by cost) is kept
    expect(html).toContain("+13.3%");
    expect(html).toContain("NETFLIX.COM 4821");
    expect(html).toContain("$191.88/yr");
    expect(html).toContain("Create recurring item");
    expect(html).toContain("Ignore");
  });

  it("explains the empty state", () => {
    overview.mockReturnValue({ isLoading: false, isError: false, data: { total_monthly: 0, total_yearly: 0, drift_count: 0, items: [] } });
    suggestions.mockReturnValue({ isLoading: false, isError: false, data: [] });
    const html = renderToStaticMarkup(<InsightsTab />);
    expect(html).toContain("No repeating payments without a recurring item");
    expect(html).toContain("No active bills or subscriptions yet");
  });

  it("reports a failed load", () => {
    overview.mockReturnValue({ isLoading: false, isError: true, data: undefined });
    expect(renderToStaticMarkup(<InsightsTab />)).toContain("Failed to load the subscriptions overview");
  });
});

describe("drift badge and detail", () => {
  it("shows old and new amount, percent, yearly impact and both actions", () => {
    const html = renderToStaticMarkup(<DriftDetail itemId="gym" drift={drift} />);
    expect(html).toContain("$30.00 → $34.00");
    expect(html).toContain("+13.3%");
    expect(html).toContain("+$48.00/yr");
    expect(html).toContain("Accept $34.00");
    expect(html).toContain("Dismiss");
  });

  it("marks decreases", () => {
    const down = { ...drift, new_amount: 25, change: -5, percent_change: -16.7, annual_impact: -60, direction: "decrease" as const };
    expect(renderToStaticMarkup(<DriftBadge drift={down} />)).toContain("-16.7%");
    expect(renderToStaticMarkup(<DriftDetail itemId="gym" drift={down} />)).toContain("-$60.00/yr");
  });
});
