import { describe, expect, it } from "vitest";
import {
  applyReceiptSuggestion,
  confidenceLevel,
  receiptErrorMessage,
  type ReceiptSuggestion,
} from "./receipts";

const emptyForm = {
  date: "2026-12-09",
  description: "",
  amount: "",
  type: "income",
  account_id: "acct",
};

const nothingRead: ReceiptSuggestion = {
  amount: null,
  amount_confidence: 0,
  date: null,
  date_confidence: 0,
  merchant: null,
  merchant_confidence: 0,
  raw_text: "",
  ocr_available: true,
};

describe("applyReceiptSuggestion", () => {
  it("pre-fills amount, date and description as an expense", () => {
    const form = applyReceiptSuggestion(emptyForm, {
      ...nothingRead,
      amount: "15.1",
      date: "2026-12-07",
      merchant: "Trader Joe's",
    });
    expect(form).toEqual({
      date: "2026-12-07",
      description: "Trader Joe's",
      amount: "15.10",
      type: "expense",
      account_id: "acct",
    });
  });

  it("keeps the form's values for fields the receipt did not yield", () => {
    const form = applyReceiptSuggestion({ ...emptyForm, description: "Lunch" }, nothingRead);
    expect(form.date).toBe("2026-12-09");
    expect(form.description).toBe("Lunch");
    expect(form.amount).toBe("");
  });

  it("ignores an amount that is not a positive number", () => {
    expect(applyReceiptSuggestion(emptyForm, { ...nothingRead, amount: "abc" }).amount).toBe("");
    expect(applyReceiptSuggestion(emptyForm, { ...nothingRead, amount: 0 }).amount).toBe("");
  });
});

describe("confidenceLevel", () => {
  it("buckets parser confidence for display", () => {
    expect(confidenceLevel(0.9)).toBe("high");
    expect(confidenceLevel(0.6)).toBe("medium");
    expect(confidenceLevel(0.3)).toBe("low");
    expect(confidenceLevel(0)).toBe("none");
  });
});

describe("receiptErrorMessage", () => {
  it("prefers the server's explanation", () => {
    const err = { response: { status: 415, data: { detail: "Unsupported file type." } } };
    expect(receiptErrorMessage(err, "fallback")).toBe("Unsupported file type.");
  });

  it("explains a proxy-level size rejection that has no JSON body", () => {
    expect(receiptErrorMessage({ response: { status: 413, data: "<html>" } }, "fallback")).toBe(
      "That photo is too large to upload.",
    );
  });

  it("falls back for network errors", () => {
    expect(receiptErrorMessage(new Error("Network Error"), "fallback")).toBe("fallback");
  });
});
