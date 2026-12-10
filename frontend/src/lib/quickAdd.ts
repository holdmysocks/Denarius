/**
 * Quick-add parser: turns one line such as `42.50 groceries lidl yesterday`
 * into the fields of a transaction. Pure — everything it knows about the
 * user's data and "today" is passed in.
 *
 * Recognised, in any order:
 *   amount    the first number (`42.50`, `12,50`, `1,234.56`, `1.234,56`); a
 *             number with a currency symbol or sign (`$4.50`, `+50`) wins over
 *             a bare one; `+50` means income
 *   date      today / yesterday / tomorrow, a weekday name (most recent; the
 *             three-letter form only as the last word), YYYY-MM-DD, `12/08`,
 *             `12.08.`, `dec 8` / `8 dec`, and a later `12.08` once the amount
 *             is taken
 *   category  a category's full name; a unique prefix (3+ letters) only when it
 *             is the one word left over; `#name` forces a prefix match
 *   account   an account name; `@name` matches by prefix
 *   expense   an expense account's full name ("sams club" finds "Sam's Club")
 * Names match whole words, ignoring case and apostrophes.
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
  /** Where the money was spent (the app's expense accounts), e.g. "Sam's Club". */
  expenseAccounts?: QuickAddAccount[];
  /** The app's current date, YYYY-MM-DD. */
  today: string;
  /**
   * Whether `12/08` reads as 12 August (true) or December 8 (false). The app
   * has no date-format setting, so this defaults to the browser locale.
   */
  dayFirst?: boolean;
}

export interface QuickAddResult {
  amount: number | null;
  type: "expense" | "income";
  /** True when the input itself fixed the type (`+50` or an income category). */
  typeIsExplicit: boolean;
  categoryId: string | null;
  accountId: string | null;
  expenseAccountId: string | null;
  date: string;
  /** True when the input named a date; otherwise `date` is today. */
  dateIsExplicit: boolean;
  description: string;
  /** The input with the description removed, for swapping in a suggested payee. */
  rest: string;
}

const AMOUNT = /^([+-])?[$€£]?(\d+(?:[.,]\d+)*)[$€£]?$/;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const WEEKDAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];
const MONTHS = [
  "january",
  "february",
  "march",
  "april",
  "may",
  "june",
  "july",
  "august",
  "september",
  "october",
  "november",
  "december",
];
/** A date without a year this far ahead of today means last year's. */
const FUTURE_DAYS_ALLOWED = 7;

/** Whether the locale (default: the browser's) writes the day before the month. */
export function localeIsDayFirst(locale?: string): boolean {
  try {
    const parts = new Intl.DateTimeFormat(locale, { day: "numeric", month: "numeric" }).formatToParts(
      new Date(Date.UTC(2020, 0, 2)),
    );
    const first = parts.find((part) => part.type === "day" || part.type === "month");
    return first?.type !== "month";
  } catch {
    return true;
  }
}

function shiftDate(iso: string, days: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  const date = new Date(Date.UTC(y, m - 1, d + days));
  return date.toISOString().slice(0, 10);
}

function isValidIsoDate(value: string): boolean {
  if (!ISO_DATE.test(value)) return false;
  return shiftDate(value, 0) === value;
}

type AmountToken =
  | { kind: "amount"; value: number; sign: string | undefined; explicit: boolean }
  /** Clearly a number, but not one that can be read safely. */
  | { kind: "ambiguous" };

/**
 * Reads one token as money, or null when it is not a number at all.
 *
 *   12.50 / 12,50          decimal, either separator (one or two decimals)
 *   1,234.56 / 1.234,56    thousands groups plus decimals, either convention
 *   1,234,567 / 1.234.567  two or more thousands groups
 *   1,234                  thousands — the convention this parser always had
 *   1.200 / 4.505          ambiguous: 1200 to some, 1.2 to others. Rather than
 *                          risk saving an amount 1000x off it is left unread,
 *                          and because it is still "the number" no later
 *                          token is taken as the amount instead, so the
 *                          preview shows the amount as missing.
 */
function parseAmountToken(token: string): AmountToken | null {
  const match = AMOUNT.exec(token);
  if (!match) return null;
  const body = match[2];
  let digits: string;
  if (/^\d+$/.test(body)) digits = body;
  else if (/^\d+[.,]\d{1,2}$/.test(body)) digits = body.replace(",", ".");
  else if (/^\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?$/.test(body)) digits = body.replace(/,/g, "");
  else if (/^\d{1,3}(?:\.\d{3}){2,}$/.test(body) || /^\d{1,3}(?:\.\d{3})+,\d{1,2}$/.test(body)) {
    digits = body.replace(/\./g, "").replace(",", ".");
  } else if (/^\d+[.,]\d{3}$/.test(body)) return { kind: "ambiguous" };
  else return null;
  const value = Number(digits);
  if (!Number.isFinite(value) || value <= 0) return null;
  return {
    kind: "amount",
    value: Math.round(value * 100) / 100,
    sign: match[1],
    explicit: /[$€£+-]/.test(token),
  };
}

function toIso(year: number, month: number, day: number): string | null {
  const iso = `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
  return isValidIsoDate(iso) ? iso : null;
}

/** A day and month without a year: this year, or last year when that is still well ahead. */
function resolveYearless(month: number, day: number, today: string): string | null {
  const year = Number(today.slice(0, 4));
  const thisYear = toIso(year, month, day);
  if (thisYear !== null && thisYear <= shiftDate(today, FUTURE_DAYS_ALLOWED)) return thisYear;
  return toIso(year - 1, month, day) ?? thisYear;
}

function monthIndex(word: string): number {
  if (word.length < 3) return -1;
  return MONTHS.findIndex((name) => name === word || name.slice(0, 3) === word || (name === "september" && word === "sept"));
}

function dayOfMonth(word: string): number | null {
  const match = /^(\d{1,2})(?:st|nd|rd|th)?$/.exec(word);
  if (!match) return null;
  const day = Number(match[1]);
  return day >= 1 && day <= 31 ? day : null;
}

/**
 * Numeric dates: `12/08`, `12/08/2026`, `12.08.`, `12.08.2026` and bare
 * `12.08` (two-digit month only, so "1.5" litres stays in the payee). Dotted
 * dates are always day-first; slashed ones follow `dayFirst`, falling back to
 * the other order when only that one is a real date.
 */
function parseNumericDate(word: string, today: string, dayFirst: boolean): string | null {
  const slash = /^(\d{1,2})\/(\d{1,2})(?:\/(\d{2}|\d{4}))?$/.exec(word);
  const dot = /^(\d{1,2})\.(\d{1,2})\.(\d{2}|\d{4})?$/.exec(word) ?? /^(\d{1,2})\.(\d{2})$/.exec(word);
  const match = slash ?? dot;
  if (!match) return null;
  const a = Number(match[1]);
  const b = Number(match[2]);
  const year = match[3] ? (match[3].length === 2 ? 2000 + Number(match[3]) : Number(match[3])) : null;
  const resolve = (day: number, month: number) =>
    year !== null ? toIso(year, month, day) : resolveYearless(month, day, today);
  if (dot) return resolve(a, b);
  return dayFirst ? (resolve(a, b) ?? resolve(b, a)) : (resolve(b, a) ?? resolve(a, b));
}

function parseDateToken(token: string, today: string, dayFirst: boolean, isLast: boolean): string | null {
  const word = token.toLowerCase();
  if (word === "today") return today;
  if (word === "yesterday") return shiftDate(today, -1);
  if (word === "tomorrow") return shiftDate(today, 1);
  if (isValidIsoDate(word)) return word;
  // "sun pharmacy" and "wed market" are payees: an abbreviation is only a
  // date as the last word. Full weekday names count anywhere.
  const weekday = WEEKDAYS.findIndex(
    (name) => name === word || (isLast && word.length === 3 && name.startsWith(word)),
  );
  if (weekday >= 0) {
    const [y, m, d] = today.split("-").map(Number);
    const todayWeekday = new Date(Date.UTC(y, m - 1, d)).getUTCDay();
    // The most recent such day; naming today's weekday means a week ago.
    const back = (todayWeekday - weekday + 7) % 7 || 7;
    return shiftDate(today, -back);
  }
  return parseNumericDate(word, today, dayFirst);
}

/** How a word is compared with a name: case and apostrophes do not matter ("sams" = "Sam's"). */
function normalizeWord(word: string): string {
  return word.toLowerCase().replace(/['‘’`]/g, "");
}

/** Longest run of tokens that spells a whole name; returns [start, length, item]. */
function findFullName<T extends { name: string }>(
  words: string[],
  free: boolean[],
  items: T[],
): [number, number, T] | null {
  let best: [number, number, T] | null = null;
  for (const item of items) {
    const nameWords = item.name.split(/\s+/).map(normalizeWord).filter(Boolean);
    if (nameWords.length === 0) continue;
    for (let start = 0; start + nameWords.length <= words.length; start++) {
      const fits = nameWords.every((w, i) => free[start + i] && normalizeWord(words[start + i]) === w);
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
  let expenseAccountId: string | null = null;
  let date: string | null = null;

  const dayFirst = context.dayFirst ?? localeIsDayFirst();
  const numbers = tokens.map((token) => parseAmountToken(token));

  // "dec 8" / "8 dec": a month name next to a day number. The day is only
  // taken when another number is left to be the amount — an amount is
  // required and a date is not, so "8 dec" alone still means 8.00.
  for (let index = 0; index < tokens.length && date === null; index++) {
    const month = monthIndex(words[index]);
    if (month < 0) continue;
    for (const dayIndex of [index + 1, index - 1]) {
      if (dayIndex < 0 || dayIndex >= tokens.length) continue;
      const day = dayOfMonth(words[dayIndex]);
      if (day === null || !numbers.some((n, i) => n !== null && i !== dayIndex)) continue;
      const resolved = resolveYearless(month + 1, day, context.today);
      if (resolved === null) continue;
      date = resolved;
      free[index] = false;
      free[dayIndex] = false;
      break;
    }
  }

  // Amount: a number marked as money ("$4.50", "+50") wherever it is, else
  // the first number. Later numbers stay in the payee ("20 pizza 4") or are
  // tried as a date below ("20 lidl 12.08").
  const isExplicit = (n: AmountToken | null) => n?.kind === "amount" && n.explicit;
  let amountIndex = numbers.findIndex((n, i) => free[i] && isExplicit(n));
  if (amountIndex < 0) amountIndex = numbers.findIndex((n, i) => free[i] && n !== null);
  const amountToken = amountIndex >= 0 ? numbers[amountIndex] : null;
  if (amountToken?.kind === "amount") {
    amount = amountToken.value;
    sign = amountToken.sign;
    free[amountIndex] = false;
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
    const parsed = parseDateToken(tokens[index], context.today, dayFirst, index === tokens.length - 1);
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
  // After the category, so a word that is both ("Groceries") stays the category.
  {
    const hit = findFullName(words, free, context.expenseAccounts ?? []);
    if (hit) {
      expenseAccountId = hit[2].id;
      for (let i = 0; i < hit[1]; i++) free[hit[0] + i] = false;
    }
  }
  // A unique category prefix ("groc" -> Groceries), but only when it is the
  // one word left over: in "30 car wash" the "car" is part of the payee.
  if (categoryId === null) {
    const left = tokens.map((_, index) => index).filter((index) => free[index]);
    if (left.length === 1 && words[left[0]].length >= 3) {
      const hit = uniquePrefix(words[left[0]], categories);
      if (hit) {
        categoryId = hit.id;
        free[left[0]] = false;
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
    expenseAccountId,
    date: date ?? context.today,
    dateIsExplicit: date !== null,
    description: tokens.filter((_, index) => free[index]).join(" "),
    rest: tokens.filter((_, index) => !free[index]).join(" "),
  };
}
