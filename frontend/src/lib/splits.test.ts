import { describe, expect, it } from "vitest";
import { splitError, splitRemaining, splitStatus, toSplitInputs } from "./splits";

const rows = (...amounts: string[]) => amounts.map((amount, i) => ({ category_id: `c${i}`, amount }));

describe("split validation", () => {
  it("accepts parts that add up, without float drift", () => {
    expect(splitError("0.30", rows("0.10", "0.20"))).toBeNull();
    expect(splitError("100", rows("33.33", "33.33", "33.34"))).toBeNull();
  });

  it("reports how far off the parts are", () => {
    expect(splitRemaining("100", rows("60", "30"))).toBe(1000);
    expect(splitError("100", rows("60", "30"))).toBe("Splits are 10.00 short of the total.");
    expect(splitError("100", rows("60", "50"))).toBe("Splits are 10.00 over the total.");
  });

  it("needs two rows, each with a category and a positive amount", () => {
    expect(splitError("100", rows("100"))).toMatch(/at least two/);
    expect(splitError("100", [{ category_id: "", amount: "60" }, { category_id: "b", amount: "40" }])).toMatch(
      /category/,
    );
    expect(splitError("100", rows("100", ""))).toMatch(/above zero/);
  });

  it("is only fully allocated with a positive total and a positive amount in every row", () => {
    expect(splitStatus("100", rows("60", "40"))).toEqual({ kind: "complete" });
    // No total yet: 0 of 0 is not "fully allocated".
    expect(splitStatus("", rows("", "")).kind).toBe("incomplete");
    expect(splitStatus("0", rows("0", "0")).kind).toBe("incomplete");
    expect(splitStatus("0.00", rows("", "")).kind).toBe("incomplete");
    // Right after clicking Split: row 1 holds the total, row 2 is blank.
    expect(splitStatus("100", rows("100", ""))).toEqual({
      kind: "incomplete",
      hint: "Enter an amount for every split",
    });
    expect(splitStatus("100", rows("100", "0")).kind).toBe("incomplete");
    expect(splitStatus("100", rows("60", "30"))).toEqual({ kind: "short", cents: 1000 });
    expect(splitStatus("100", rows("60", ""))).toEqual({ kind: "short", cents: 4000 });
    expect(splitStatus("100", rows("60", "50"))).toEqual({ kind: "over", cents: 1000 });
  });

  it("builds the API payload with numeric amounts", () => {
    expect(toSplitInputs(rows("60.005", "40"))).toEqual([
      { category_id: "c0", amount: 60.01 },
      { category_id: "c1", amount: 40 },
    ]);
  });
});
