import { describe, expect, it } from "vitest";
import { parseQuickAdd, type QuickAddContext } from "./quickAdd";

const context: QuickAddContext = {
  // A Wednesday.
  today: "2026-12-09",
  categories: [
    { id: "groceries", name: "Groceries", type: "expense" },
    { id: "dining", name: "Dining Out", type: "expense" },
    { id: "gifts", name: "Gifts", type: "expense" },
    { id: "gas", name: "Gas", type: "expense" },
    { id: "salary", name: "Salary", type: "income" },
    { id: "transfer", name: "Transfer", type: "transfer" },
  ],
  accounts: [
    { id: "checking", name: "Checking" },
    { id: "visa", name: "Visa Card" },
  ],
};

const parse = (input: string) => parseQuickAdd(input, context);

describe("parseQuickAdd", () => {
  it("parses amount, category, payee and date from one line", () => {
    expect(parse("42.50 groceries lidl yesterday")).toMatchObject({
      amount: 42.5,
      type: "expense",
      categoryId: "groceries",
      accountId: null,
      date: "2026-12-08",
      dateIsExplicit: true,
      description: "lidl",
    });
  });

  it("accepts the fields in any order and keeps the payee's wording", () => {
    const result = parse("Lidl Dublin yesterday groceries $42.50");
    expect(result.amount).toBe(42.5);
    expect(result.categoryId).toBe("groceries");
    expect(result.description).toBe("Lidl Dublin");
  });

  it("defaults to today and no category when nothing else is given", () => {
    expect(parse("12 coffee")).toMatchObject({
      amount: 12,
      categoryId: null,
      date: "2026-12-09",
      dateIsExplicit: false,
      description: "coffee",
      typeIsExplicit: false,
    });
  });

  it("returns a null amount when there is no number", () => {
    expect(parse("lidl groceries").amount).toBeNull();
    expect(parse("").amount).toBeNull();
    expect(parse("   ").description).toBe("");
  });

  it("reads currency symbols, decimal commas and thousands separators", () => {
    expect(parse("€12,50 lunch").amount).toBe(12.5);
    expect(parse("1,234.56 rent").amount).toBe(1234.56);
    expect(parse("1,234 rent").amount).toBe(1234);
    expect(parse("12.5$ lunch").amount).toBe(12.5);
  });

  it("prefers a money-looking number over a number in the payee", () => {
    const result = parse("7 eleven 4.50");
    expect(result.amount).toBe(4.5);
    expect(result.description).toBe("7 eleven");
  });

  it("only takes one amount", () => {
    const result = parse("20 pizza 4");
    expect(result.amount).toBe(20);
    expect(result.description).toBe("pizza 4");
  });

  it("treats + as income and an income category as income", () => {
    expect(parse("+500 refund")).toMatchObject({ amount: 500, type: "income", typeIsExplicit: true });
    expect(parse("3000 salary acme")).toMatchObject({
      type: "income",
      categoryId: "salary",
      description: "acme",
    });
  });

  it("matches multi-word category names and prefers the longest match", () => {
    expect(parse("30 dining out nandos")).toMatchObject({ categoryId: "dining", description: "nandos" });
  });

  it("matches a unique category prefix but not an ambiguous one", () => {
    expect(parse("30 groc lidl").categoryId).toBe("groceries");
    // "g" prefixes are ambiguous and under three letters are ignored.
    expect(parse("30 gi shop")).toMatchObject({ categoryId: null, description: "gi shop" });
    // "gas" is a full name even though "Gas" is not a unique prefix match target.
    expect(parse("30 gas shell")).toMatchObject({ categoryId: "gas", description: "shell" });
  });

  it("never picks a transfer category", () => {
    expect(parse("30 transfer").categoryId).toBeNull();
  });

  it("supports #category and @account markers", () => {
    expect(parse("15 #gif @visa book shop")).toMatchObject({
      categoryId: "gifts",
      accountId: "visa",
      description: "book shop",
    });
    // An unknown marker stays in the description.
    expect(parse("15 #nope shop").description).toBe("#nope shop");
  });

  it("matches a full account name", () => {
    expect(parse("15 visa card taxi")).toMatchObject({ accountId: "visa", description: "taxi" });
    expect(parse("15 checking taxi").accountId).toBe("checking");
  });

  it("understands relative days, weekdays and ISO dates", () => {
    expect(parse("5 x today").date).toBe("2026-12-09");
    expect(parse("5 x tomorrow").date).toBe("2026-12-10");
    expect(parse("5 x monday").date).toBe("2026-12-07");
    expect(parse("5 x fri").date).toBe("2026-12-04");
    // Naming today's weekday means last week.
    expect(parse("5 x wednesday").date).toBe("2026-12-02");
    expect(parse("5 x 2026-11-30").date).toBe("2026-11-30");
  });

  it("crosses month and year boundaries", () => {
    const newYear = { ...context, today: "2027-01-01" };
    expect(parseQuickAdd("5 x yesterday", newYear).date).toBe("2026-12-31");
  });

  it("leaves an impossible date in the description", () => {
    expect(parse("5 x 2026-02-31")).toMatchObject({ date: "2026-12-09", description: "x 2026-02-31" });
  });

  it("exposes the non-description part for swapping in a payee", () => {
    expect(parse("42.50 groceries lid yesterday").rest).toBe("42.50 groceries yesterday");
  });
});
