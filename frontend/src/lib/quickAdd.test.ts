import { describe, expect, it } from "vitest";
import { localeIsDayFirst, parseQuickAdd, type QuickAddContext } from "./quickAdd";

const context: QuickAddContext = {
  // A Wednesday.
  today: "2026-12-09",
  dayFirst: true,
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
const parseMonthFirst = (input: string) => parseQuickAdd(input, { ...context, dayFirst: false });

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

  it("takes the first number as the amount, not a later one with decimals", () => {
    expect(parse("20 lidl 4.50")).toMatchObject({ amount: 20, description: "lidl 4.50", dateIsExplicit: false });
    expect(parse("7 eleven 4.50")).toMatchObject({ amount: 7, description: "eleven 4.50" });
    expect(parse("20 lidl 12,08").amount).toBe(20);
  });

  it("reads a later d.m number as the date once the amount is taken", () => {
    expect(parse("20 lidl 12.08")).toMatchObject({
      amount: 20,
      date: "2026-08-12",
      dateIsExplicit: true,
      description: "lidl",
    });
    // Leading, it is still the amount.
    expect(parse("12.08 lidl 20")).toMatchObject({ amount: 12.08, description: "lidl 20", dateIsExplicit: false });
    // One-digit "months" are more likely a size than a date.
    expect(parse("20 coke 1.5")).toMatchObject({ dateIsExplicit: false, description: "coke 1.5" });
  });

  it("lets a number marked as money win wherever it is", () => {
    expect(parse("7 eleven $4.50")).toMatchObject({ amount: 4.5, description: "7 eleven" });
    expect(parse("7 eleven +4.50")).toMatchObject({ amount: 4.5, type: "income" });
  });

  it("reads thousands separators with either decimal convention", () => {
    expect(parse("1.234,56 rent").amount).toBe(1234.56);
    expect(parse("1,234.56 rent").amount).toBe(1234.56);
    expect(parse("€1.234,5 rent").amount).toBe(1234.5);
    expect(parse("12,345,678.90 house").amount).toBe(12345678.9);
    expect(parse("1.234.567 house").amount).toBe(1234567);
    expect(parse("1,234,567 house").amount).toBe(1234567);
    expect(parse("1234,56 rent").amount).toBe(1234.56);
  });

  it("leaves an ambiguous 1.200-style number unread instead of guessing", () => {
    expect(parse("1.200 rent")).toMatchObject({ amount: null, description: "1.200 rent" });
    expect(parse("4.505 rent").amount).toBeNull();
    expect(parse("1234,567 rent").amount).toBeNull();
    // ...and no later number is promoted to the amount in its place.
    expect(parse("1.200 rent 5")).toMatchObject({ amount: null, description: "1.200 rent 5" });
    // Malformed groupings are not numbers at all.
    expect(parse("1,23,456 rent").amount).toBeNull();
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
    expect(parse("30 groc").categoryId).toBe("groceries");
    expect(parse("30 groc yesterday")).toMatchObject({ categoryId: "groceries", date: "2026-12-08", description: "" });
    // "g" prefixes are ambiguous and under three letters are ignored.
    expect(parse("30 gi shop")).toMatchObject({ categoryId: null, description: "gi shop" });
    // "gas" is a full name even though "Gas" is not a unique prefix match target.
    expect(parse("30 gas shell")).toMatchObject({ categoryId: "gas", description: "shell" });
  });

  it("does not take a word of the payee as a category prefix", () => {
    const withCar = {
      ...context,
      categories: [...context.categories, { id: "car", name: "Car Insurance", type: "expense" as const }],
    };
    expect(parseQuickAdd("30 car wash", withCar)).toMatchObject({ categoryId: null, description: "car wash" });
    expect(parseQuickAdd("30 car", withCar).categoryId).toBe("car");
    expect(parseQuickAdd("30 car insurance axa", withCar)).toMatchObject({ categoryId: "car", description: "axa" });
    expect(parse("30 groc lidl")).toMatchObject({ categoryId: null, description: "groc lidl" });
    // A full one-word name still matches among other words.
    expect(parse("30 lidl groceries")).toMatchObject({ categoryId: "groceries", description: "lidl" });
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

  it("treats a weekday abbreviation as a date only as the last word", () => {
    expect(parse("42 sun pharmacy")).toMatchObject({
      amount: 42,
      date: "2026-12-09",
      dateIsExplicit: false,
      description: "sun pharmacy",
    });
    expect(parse("42 pharmacy sun")).toMatchObject({ date: "2026-12-06", description: "pharmacy" });
    // Full names count anywhere.
    expect(parse("42 sunday pharmacy")).toMatchObject({ date: "2026-12-06", description: "pharmacy" });
  });

  it("parses numeric day/month dates in the configured order", () => {
    expect(parse("20 lidl 12/08")).toMatchObject({ date: "2026-08-12", description: "lidl" });
    expect(parseMonthFirst("20 lidl 12/08")).toMatchObject({ date: "2026-12-08", description: "lidl" });
    // Only one order is a real date.
    expect(parse("20 lidl 11/25").date).toBe("2026-11-25");
    expect(parseMonthFirst("20 lidl 25/11").date).toBe("2026-11-25");
    // Dotted dates are day-first everywhere.
    expect(parse("20 lidl 12.08.")).toMatchObject({ date: "2026-08-12", description: "lidl" });
    expect(parseMonthFirst("20 lidl 12.08.").date).toBe("2026-08-12");
    expect(parse("12/08 lidl 20")).toMatchObject({ amount: 20, date: "2026-08-12", description: "lidl" });
    // With a year.
    expect(parse("20 lidl 3/2/2025").date).toBe("2025-02-03");
    expect(parse("20 lidl 3.2.25").date).toBe("2025-02-03");
    // Not a date at all.
    expect(parse("20 lidl 32/13")).toMatchObject({ dateIsExplicit: false, description: "lidl 32/13" });
  });

  it("parses month-name dates", () => {
    expect(parse("20 lidl dec 8")).toMatchObject({ amount: 20, date: "2026-12-08", description: "lidl" });
    expect(parse("20 lidl 8 dec")).toMatchObject({ amount: 20, date: "2026-12-08", description: "lidl" });
    expect(parse("20 december 8th lidl")).toMatchObject({ amount: 20, date: "2026-12-08", description: "lidl" });
    expect(parse("dec 8 lidl 20")).toMatchObject({ amount: 20, date: "2026-12-08", description: "lidl" });
    // The only number is the amount, not a day.
    expect(parse("8 dec lidl")).toMatchObject({ amount: 8, dateIsExplicit: false, description: "dec lidl" });
    expect(parse("20 lidl feb 30")).toMatchObject({ dateIsExplicit: false, description: "lidl feb 30" });
  });

  it("rolls a yearless date well in the future back to last year", () => {
    // Within a few days ahead is kept.
    expect(parse("20 lidl dec 12").date).toBe("2026-12-12");
    expect(parse("20 lidl dec 20").date).toBe("2025-12-20");
    expect(parse("20 lidl 24/12").date).toBe("2025-12-24");
    expect(parse("20 lidl 24.12.").date).toBe("2025-12-24");
    // An explicit year is taken as written.
    expect(parse("20 lidl 24/12/2026").date).toBe("2026-12-24");
    const january = { ...context, today: "2027-01-02" };
    expect(parseQuickAdd("20 lidl 30/12", january).date).toBe("2026-12-30");
  });

  it("detects the day/month order of a locale", () => {
    expect(localeIsDayFirst("en-GB")).toBe(true);
    expect(localeIsDayFirst("de-DE")).toBe(true);
    expect(localeIsDayFirst("en-US")).toBe(false);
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

describe("expense accounts", () => {
  const shop = {
    ...context,
    accounts: [...context.accounts, { id: "ppmc", name: "PayPal Mastercard" }],
    expenseAccounts: [
      { id: "sams", name: "Sam's Club" },
      { id: "costco", name: "Costco" },
    ],
  };
  const parseShop = (input: string) => parseQuickAdd(input, shop);

  it("reads amount, category, expense account, account and date from one line", () => {
    const result = parseShop("121.43 groceries sams club paypal mastercard yesterday");
    expect(result.amount).toBe(121.43);
    expect(result.categoryId).toBe("groceries");
    expect(result.expenseAccountId).toBe("sams");
    expect(result.accountId).toBe("ppmc");
    expect(result.dateIsExplicit).toBe(true);
    expect(result.description).toBe("");
  });

  it("matches with or without the apostrophe, in any case", () => {
    expect(parseShop("20 sam's club").expenseAccountId).toBe("sams");
    expect(parseShop("20 SAMS CLUB").expenseAccountId).toBe("sams");
    expect(parseShop("20 Sam’s Club").expenseAccountId).toBe("sams");
  });

  it("keeps other words as the description", () => {
    const result = parseShop("18 costco hot dogs");
    expect(result.expenseAccountId).toBe("costco");
    expect(result.description).toBe("hot dogs");
  });

  it("needs the whole name", () => {
    const result = parseShop("20 sams");
    expect(result.expenseAccountId).toBeNull();
    expect(result.description).toBe("sams");
  });

  it("is null when no expense accounts are known", () => {
    expect(parse("20 sams club").expenseAccountId).toBeNull();
  });
});
