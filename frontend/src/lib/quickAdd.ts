/**
 * Quick-add parser: turns one line such as `42.50 groceries lidl yesterday`
 * into the fields of a transaction. Pure — everything it knows about the
 * user's data and "today" is passed in.
 *
 * Recognised, in any order:
 *   amount    first number (`42.50`, `$42,50`, `1,234.56`); `+50` means income
 *   date      today / yesterday / tomorrow, a weekday (most recent), YYYY-MM-DD
 *   category  a category name, or a unique prefix of one (3+ letters); `#name` forces it
 *   account   an account name; `@name` matches by prefix
 * Whatever is left becomes the payee / description, in its original order.
 */

export interface QuickAddCategory {
  id: string;
  name: string;
  type: "income" | "expense" | "transfer";
}

export interface QuickAddAccount {
  id: string;
  name: string;
}

export interface QuickAddContext {
  categories: QuickAddCategory[];
  accounts: QuickAddAccount[];
  /** The app's current date, YYYY-MM-DD. */
  today: string;
}

export interface QuickAddResult {
  amount: number | null;
  type: "expense" | "income";
  /** True when the input itself fixed the type (`+50` or an income category). */
  typeIsExplicit: boolean;
  categoryId: string | null;
  accountId: string | null;
  date: string;
  /** True when the input named a date; otherwise `date` is today. */
  dateIsExplicit: boolean;
  description: string;
  /** The input with the description removed, for swapping in a suggested payee. */
  rest: string;
}

const AMOUNT = /^([+-])?[$€£]?(\d[\d,]*(?:[.,]\d{1,2})?)[$€£]?$/;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const WEEKDAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];

function shiftDate(iso: string, days: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  const date = new Date(Date.UTC(y, m - 1, d + days));
  return date.toISOString().slice(0, 10);
}

function isValidIsoDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false;
  return shiftDate(value, 0) === value;
}

function parseAmountToken(token: string): { value: number; sign: string | undefined } | null {
  const match = AMOUNT.exec(token);
  if (!match) return null;
  let digits = match[2];
  // "12,50" is a decimal comma; "1,234" and "1,234.56" use thousands separators.
  digits = /^\d+,\d{1,2}$/.test(digits) ? digits.replace(",", ".") : digits.replace(/,/g, "");
  const value = Number(digits);
  if (!Number.isFinite(value) || value <= 0) return null;
  return { value: Math.round(value * 100) / 100, sign: match[1] };
}

function parseDateToken(token: string, today: string): string | null {
  const word = token.toLowerCase();
  if (word === "today") return today;
  if (word === "yesterday") return shiftDate(today, -1);
  if (word === "tomorrow") return shiftDate(today, 1);
  if (isValidIsoDate(word)) return word;
  const weekday = WEEKDAYS.findIndex((name) => name === word || (word.length === 3 && name.startsWith(word)));
  if (weekday >= 0) {
    const [y, m, d] = today.split("-").map(Number);
    const todayWeekday = new Date(Date.UTC(y, m - 1, d)).getUTCDay();
    // The most recent such day; naming today's weekday means a week ago.
    const back = (todayWeekday - weekday + 7) % 7 || 7;
    return shiftDate(today, -back);
  }
  return null;
}

/** Longest run of tokens that spells a whole name; returns [start, length, item]. */
function findFullName<T extends { name: string }>(
  words: string[],
  free: boolean[],
  items: T[],
): [number, number, T] | null {
  let best: [number, number, T] | null = null;
  for (const item of items) {
    const nameWords = item.name.toLowerCase().split(/\s+/).filter(Boolean);
    if (nameWords.length === 0) continue;
    for (let start = 0; start + nameWords.length <= words.length; start++) {
      const fits = nameWords.every((w, i) => free[start + i] && words[start + i] === w);
      if (fits && (!best || nameWords.length > best[1])) best = [start, nameWords.length, item];
    }
  }
  return best;
}

function uniquePrefix<T extends { name: string }>(prefix: string, items: T[]): T | null {
  const hits = items.filter((item) => item.name.toLowerCase().startsWith(prefix));
  return hits.length === 1 ? hits[0] : null;
}

export function parseQuickAdd(input: string, context: QuickAddContext): QuickAddResult {
  const tokens = input.trim().split(/\s+/).filter(Boolean);
  const words = tokens.map((t) => t.toLowerCase());
  const free = tokens.map(() => true);
  const categories = context.categories.filter((c) => c.type !== "transfer");

  let amount: number | null = null;
  let sign: string | undefined;
  let categoryId: string | null = null;
  let accountId: string | null = null;
  let date: string | null = null;

  // Amount: prefer a token that looks like money (symbol, sign or decimals)
  // so "7 eleven 4.50" reads 4.50, then fall back to the first bare number.
  const candidates = tokens
    .map((token, index) => ({ index, token, parsed: parseAmountToken(token) }))
    .filter((c) => c.parsed !== null);
  const moneyLike = candidates.find((c) => /[$€£+.,-]/.test(c.token));
  const amountToken = moneyLike ?? candidates[0];
  if (amountToken?.parsed) {
    amount = amountToken.parsed.value;
    sign = amountToken.parsed.sign;
    free[amountToken.index] = false;
  }

  // Explicit markers.
  tokens.forEach((token, index) => {
    if (!free[index] || token.length < 2) return;
    const body = words[index].slice(1);
    if (token.startsWith("#") && categoryId === null) {
      const hit = categories.find((c) => c.name.toLowerCase() === body) ?? uniquePrefix(body, categories);
      if (hit) {
        categoryId = hit.id;
        free[index] = false;
      }
    } else if (token.startsWith("@") && accountId === null) {
      const hit =
        context.accounts.find((a) => a.name.toLowerCase() === body) ?? uniquePrefix(body, context.accounts);
      if (hit) {
        accountId = hit.id;
        free[index] = false;
      }
    }
  });

  // Date: the last date word wins ("lunch monday" rather than a payee named Monday first).
  for (let index = tokens.length - 1; index >= 0 && date === null; index--) {
    if (!free[index]) continue;
    const parsed = parseDateToken(tokens[index], context.today);
    if (parsed) {
      date = parsed;
      free[index] = false;
    }
  }

  // Names spelled out in full.
  if (accountId === null) {
    const hit = findFullName(words, free, context.accounts);
    if (hit) {
      accountId = hit[2].id;
      for (let i = 0; i < hit[1]; i++) free[hit[0] + i] = false;
    }
  }
  if (categoryId === null) {
    const hit = findFullName(words, free, categories);
    if (hit) {
      categoryId = hit[2].id;
      for (let i = 0; i < hit[1]; i++) free[hit[0] + i] = false;
    }
  }
  // A unique category prefix ("groc" -> Groceries).
  if (categoryId === null) {
    for (let index = 0; index < tokens.length; index++) {
      if (!free[index] || words[index].length < 3) continue;
      const hit = uniquePrefix(words[index], categories);
      if (hit) {
        categoryId = hit.id;
        free[index] = false;
        break;
      }
    }
  }

  const category = categories.find((c) => c.id === categoryId);
  const typeIsExplicit = sign === "+" || category !== undefined;
  const type: "expense" | "income" =
    category !== undefined ? (category.type as "expense" | "income") : sign === "+" ? "income" : "expense";

  return {
    amount,
    type,
    typeIsExplicit,
    categoryId,
    accountId,
    date: date ?? context.today,
    dateIsExplicit: date !== null,
    description: tokens.filter((_, index) => free[index]).join(" "),
    rest: tokens.filter((_, index) => !free[index]).join(" "),
  };
}
