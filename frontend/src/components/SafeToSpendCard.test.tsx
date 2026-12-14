import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { safeToSpendQuery, storeState } = vi.hoisted(() => ({
  safeToSpendQuery: vi.fn(),
  storeState: {
    includeCreditCardsInSafeToSpend: false,
    setIncludeCreditCardsInSafeToSpend: vi.fn(),
  },
}));

vi.mock("@/api/planning", () => ({
  useSafeToSpend: (includeCreditCards: boolean) => safeToSpendQuery(includeCreditCards),
}));

vi.mock("@/store/dashboardStore", () => ({
  useDashboardStore: (selector: (s: typeof storeState) => unknown) => selector(storeState),
}));

import SafeToSpendCard from "./SafeToSpendCard";
import type { SafeToSpend } from "@/api/planning";

const baseData: SafeToSpend = {
  as_of: "2027-03-10",
  amount: 4900,
  liquid_balance: 6000,
  fund_allocations: 400,
  upcoming_bills: 700,
  credit_card_due: 350,
  include_credit_cards: false,
  next_income_date: "2027-03-15",
  window_end: "2027-03-15",
  bills: [],
  formula: "Safe to spend = ...",
};

function renderCard() {
  return renderToStaticMarkup(
    <MemoryRouter>
      <SafeToSpendCard />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  storeState.includeCreditCardsInSafeToSpend = false;
  safeToSpendQuery.mockReturnValue({
    data: baseData,
    isError: false,
    isFetching: false,
    refetch: vi.fn(),
  });
});

describe("SafeToSpendCard", () => {
  it("excludes credit cards by default and renders the unchecked toggle", () => {
    const html = renderCard();

    expect(safeToSpendQuery).toHaveBeenCalledWith(false);
    expect(html).toContain("Include credit cards due");
    expect(html).toContain('aria-checked="false"');
    expect(html).toContain("$4,900.00");
    expect(html).not.toContain("on credit cards");
  });

  it("includes credit cards due when toggled on", () => {
    storeState.includeCreditCardsInSafeToSpend = true;
    safeToSpendQuery.mockReturnValue({
      data: {
        ...baseData,
        amount: 4550,
        include_credit_cards: true,
      },
      isError: false,
      isFetching: false,
      refetch: vi.fn(),
    });

    const html = renderCard();

    expect(safeToSpendQuery).toHaveBeenCalledWith(true);
    expect(html).toContain('aria-checked="true"');
    expect(html).toContain("$4,550.00");
    expect(html).toContain("$350.00 on credit cards");
    expect(html).toContain('href="/accounts"');
  });

  it("renders the error state with retry when data is unavailable", () => {
    safeToSpendQuery.mockReturnValue({
      data: undefined,
      isError: true,
      isFetching: false,
      refetch: vi.fn(),
    });

    const html = renderCard();

    expect(html).toContain("Couldn&#x27;t load safe to spend.");
    expect(html).toContain("Retry");
  });
});
