import { describe, expect, it, vi } from "vitest";

vi.mock("./client", () => ({ default: {} }));

import {
  driftByItem,
  formatPercentChange,
  suggestionDisplayName,
  suggestionToCreateInput,
  type PriceDrift,
  type SubscriptionCost,
  type SubscriptionSuggestion,
} from "./subscriptions";

const drift: PriceDrift = {
  old_amount: 10,
  new_amount: 12.5,
  change: 2.5,
  percent_change: 25,
  annual_impact: 30,
  direction: "increase",
  since_date: "2026-11-05",
  occurrences: 1,
  previous_amount: 10,
};

function suggestion(overrides: Partial<SubscriptionSuggestion> = {}): SubscriptionSuggestion {
  return {
    key: "netflix com|monthly",
    name: "NETFLIX.COM *4821",
    frequency: "monthly",
    typical_amount: 15.99,
    last_amount: 17.99,
    last_date: "2026-11-03",
    next_expected_date: "2026-12-03",
    occurrences: 5,
    monthly_cost: 17.99,
    yearly_cost: 215.88,
    account_id: "acc-1",
    category_id: "cat-1",
    expense_account_id: null,
    category_conflict: false,
    ...overrides,
  };
}

describe("formatPercentChange", () => {
  it("signs increases and decreases and drops a trailing .0", () => {
    expect(formatPercentChange(25)).toBe("+25%");
    expect(formatPercentChange(13.3)).toBe("+13.3%");
    expect(formatPercentChange(-20)).toBe("-20%");
    expect(formatPercentChange(-2.46)).toBe("-2.5%");
  });
});

describe("suggestionDisplayName", () => {
  it("drops reference numbers and shouting", () => {
    expect(suggestionDisplayName("NETFLIX.COM *4821")).toBe("Netflix.com");
    expect(suggestionDisplayName("Spotify AB 2026-11-02")).toBe("Spotify AB");
    expect(suggestionDisplayName("  Gym   Membership ")).toBe("Gym Membership");
  });

  it("falls back to the raw text when nothing is left", () => {
    expect(suggestionDisplayName("7-11")).toBe("7-11");
  });

  it("stays within the 100 character name limit", () => {
    expect(suggestionDisplayName("word ".repeat(40))).toHaveLength(100);
  });
});

describe("suggestionToCreateInput", () => {
  it("pre-fills a subscription from the latest price and next expected date", () => {
    expect(suggestionToCreateInput(suggestion())).toEqual({
      key: "netflix com|monthly",
      name: "Netflix.com",
      amount: 17.99,
      type: "subscription",
      frequency: "monthly",
      next_due_date: "2026-12-03",
      account_id: "acc-1",
      category_id: "cat-1",
      expense_account_id: null,
      auto_match: true,
      keyword_match: "Netflix.com",
    });
  });

  it("leaves the category empty when the backend withheld it for a once-per-month conflict", () => {
    const input = suggestionToCreateInput(suggestion({ category_id: null, category_conflict: true }));
    expect(input.category_id).toBeNull();
  });

  it("uses an empty account when the suggestion has none", () => {
    expect(suggestionToCreateInput(suggestion({ account_id: null })).account_id).toBe("");
  });
});

describe("driftByItem", () => {
  const item = (id: string, d: PriceDrift | null) => ({ id, drift: d }) as SubscriptionCost;

  it("maps only items with drift", () => {
    const map = driftByItem({
      total_monthly: 0,
      total_yearly: 0,
      drift_count: 1,
      items: [item("a", drift), item("b", null)],
    });
    expect([...map.keys()]).toEqual(["a"]);
    expect(map.get("a")).toBe(drift);
  });

  it("is empty before the overview loads", () => {
    expect(driftByItem(undefined).size).toBe(0);
  });
});
