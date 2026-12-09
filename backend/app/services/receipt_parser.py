"""Heuristic extraction of total, date and merchant from receipt OCR text.

Pure functions only: no I/O, no OCR, no database. The app formats money as
USD and dates as en-US, so amounts are read as dollars-and-cents and an
ambiguous numeric date such as 03/04/2026 is read month first.

Every field comes back with a confidence between 0 and 1 so the UI can show
how much to trust it; a field that could not be read is ``None`` with
confidence 0.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

_Date = date
from decimal import Decimal, InvalidOperation

MAX_RAW_TEXT_CHARS = 5000
MAX_MERCHANT_CHARS = 80
# Matches Numeric(15, 2) / PositiveMoney; anything larger is an OCR artefact.
_MAX_AMOUNT = Decimal("9999999999999.99")
_MAX_RECEIPT_AGE_DAYS = 365 * 5


@dataclass(frozen=True)
class ReceiptSuggestion:
    amount: Decimal | None = None
    amount_confidence: float = 0.0
    date: _Date | None = None
    date_confidence: float = 0.0
    merchant: str | None = None
    merchant_confidence: float = 0.0
    raw_text: str = ""


# ---------------------------------------------------------------- amounts --

# 1,234.56 / 1234.56 / 12,34 (OCR often reads the decimal point as a comma)
# / "12. 34" (a stray space after the point). Never part of a longer number.
_AMOUNT_RE = re.compile(
    r"(?<![\d.,])"
    r"(\d{1,3}(?:,\d{3})+|\d+)"
    r"\s?[.,]\s?"
    r"(\d{2})"
    r"(?![\d])(?![.,/-]\d)"
)

# Lines whose amounts are never the total, even when they contain "total".
_EXCLUDED_LINE_RE = re.compile(
    r"sub\s*-?\s*total|\btax\b|\bvat\b|\bgst\b|\bhst\b|\bpst\b|\btip\b|gratuity|"
    r"\bchange\b|tendered|\bcash\b|saving|\bsaved\b|discount|coupon|points|reward|"
    r"total\s+(?:items?|qty|quantity|number|units)|items?\s+(?:sold|count)|"
    r"\bbalance\s+(?:remaining|on\s+card)|gift\s*card",
    re.IGNORECASE,
)

_STRONG_TOTAL_RE = re.compile(
    r"grand\s+total|total\s+due|amount\s+due|balance\s+due|total\s+paid|amount\s+paid|"
    r"\btotal\b|\bt0tal\b|\btotai\b",
    re.IGNORECASE,
)

_MEDIUM_TOTAL_RE = re.compile(
    r"\bamount\b|\bbalance\b|\bpayment\b|\bpaid\b|\bcharge[d]?\b|\bsale\b|\bpurchase\b|"
    r"\bvisa\b|master\s*card|\bamex\b|\bdebit\b|\bcredit\b|\bdiscover\b",
    re.IGNORECASE,
)


def _amounts_in(line: str) -> list[Decimal]:
    amounts: list[Decimal] = []
    for whole, cents in _AMOUNT_RE.findall(line):
        try:
            value = Decimal(f"{whole.replace(',', '')}.{cents}")
        except InvalidOperation:
            continue
        if Decimal("0") < value <= _MAX_AMOUNT:
            amounts.append(value)
    return amounts


def _is_amount_only(line: str) -> bool:
    """True for a line that is just a price, e.g. "$ 23.45"."""
    return bool(_amounts_in(line)) and not re.search(r"[A-Za-z]{3,}", line)


def extract_amount(lines: list[str]) -> tuple[Decimal | None, float]:
    strong: list[Decimal] = []
    medium: list[Decimal] = []
    everything: list[Decimal] = []

    for index, line in enumerate(lines):
        if _EXCLUDED_LINE_RE.search(line):
            continue
        amounts = _amounts_in(line)
        is_strong = bool(_STRONG_TOTAL_RE.search(line))
        is_medium = bool(_MEDIUM_TOTAL_RE.search(line))

        # Column layouts put the label and the figure on separate lines.
        if not amounts and (is_strong or is_medium) and index + 1 < len(lines):
            following = lines[index + 1]
            if _is_amount_only(following):
                amounts = _amounts_in(following)

        if not amounts:
            continue
        everything.extend(amounts)
        if is_strong:
            strong.append(max(amounts))
        elif is_medium:
            medium.append(max(amounts))

    if strong:
        return max(strong), 0.9
    if medium:
        return max(medium), 0.6
    if everything:
        return max(everything), 0.3
    return None, 0.0


# ------------------------------------------------------------------ dates --

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for name in names
}
_MONTH_NAMES = "|".join(sorted(_MONTHS, key=len, reverse=True))

_ISO_DATE_RE = re.compile(r"(?<!\d)(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
_NUMERIC_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?!\d)")
_MONTH_FIRST_RE = re.compile(
    rf"\b({_MONTH_NAMES})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.IGNORECASE
)
_DAY_FIRST_RE = re.compile(
    rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?[\s-]+({_MONTH_NAMES})\.?,?[\s-]+(\d{{4}}|\d{{2}})(?!\d)",
    re.IGNORECASE,
)


def _full_year(raw: str) -> int:
    year = int(raw)
    return year + 2000 if year < 100 else year


def _build_date(year: int, month: int, day: int, today: date) -> date | None:
    try:
        candidate = date(year, month, day)
    except ValueError:
        return None
    # A receipt is never from the future (one day of slack for timezones) and
    # one older than five years is far more likely a misread.
    if candidate > today + timedelta(days=1):
        return None
    if candidate < today - timedelta(days=_MAX_RECEIPT_AGE_DAYS):
        return None
    return candidate


def extract_date(text: str, today: date | None = None) -> tuple[date | None, float]:
    today = today or date.today()
    # (confidence, position in text, date): best confidence wins, then earliest.
    candidates: list[tuple[float, int, date]] = []

    def add(confidence: float, position: int, year: int, month: int, day: int) -> None:
        candidate = _build_date(year, month, day, today)
        if candidate is not None:
            candidates.append((confidence, position, candidate))

    for match in _ISO_DATE_RE.finditer(text):
        add(0.9, match.start(), int(match.group(1)), int(match.group(2)), int(match.group(3)))

    for match in _MONTH_FIRST_RE.finditer(text):
        add(0.9, match.start(), int(match.group(3)), _MONTHS[match.group(1).lower()], int(match.group(2)))

    for match in _DAY_FIRST_RE.finditer(text):
        add(
            0.9 if len(match.group(3)) == 4 else 0.8,
            match.start(),
            _full_year(match.group(3)),
            _MONTHS[match.group(2).lower()],
            int(match.group(1)),
        )

    for match in _NUMERIC_DATE_RE.finditer(text):
        first, second = int(match.group(1)), int(match.group(2))
        year = _full_year(match.group(3))
        base = 0.8 if len(match.group(3)) == 4 else 0.7
        if first <= 12:
            add(base, match.start(), year, first, second)
        elif second <= 12:
            # 25/03/2026 can only be day first.
            add(round(base - 0.2, 2), match.start(), year, second, first)

    if not candidates:
        return None, 0.0
    confidence, _, best = min(candidates, key=lambda c: (-c[0], c[1]))
    return best, confidence


# --------------------------------------------------------------- merchant --

_MERCHANT_SKIP_RE = re.compile(
    r"receipt|invoice|welcome|thank|customer|copy|\btel\b|phone|www\.|http|\.com\b|"
    r"\bdate\b|\btime\b|cashier|server|order|store\s*#|\bstore\s+\d|register|"
    r"\b(?:street|st|avenue|ave|road|rd|blvd|boulevard|drive|dr|suite|ste|hwy|highway)\b\.?(?:\s|,|$)|"
    r"\b[A-Z]{2}\s+\d{5}\b|\(\d{3}\)|\d{3}[-.\s]\d{3}[-.\s]\d{4}",
    re.IGNORECASE,
)
_MERCHANT_LINES_TO_SCAN = 8


def _clean_merchant(line: str) -> str:
    cleaned = re.sub(r"[^\w&'.\- ]+", " ", line)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .-_'")
    if cleaned.isupper():
        cleaned = cleaned.title()
        # str.title() capitalises after an apostrophe: "Joe'S" -> "Joe's".
        cleaned = re.sub(r"'([A-Z])\b", lambda m: "'" + m.group(1).lower(), cleaned)
    return cleaned[:MAX_MERCHANT_CHARS].strip()


def extract_merchant(lines: list[str]) -> tuple[str | None, float]:
    for index, line in enumerate(lines[:_MERCHANT_LINES_TO_SCAN]):
        visible = re.sub(r"\s", "", line)
        letters = sum(1 for char in visible if char.isalpha())
        if letters < 3 or letters / len(visible) < 0.6:
            continue
        if _MERCHANT_SKIP_RE.search(line) or _amounts_in(line):
            continue
        merchant = _clean_merchant(line)
        if len(merchant) < 3:
            continue
        return merchant, 0.6 if index == 0 else 0.4
    return None, 0.0


# ------------------------------------------------------------------ entry --

def parse_receipt(text: str | None, today: date | None = None) -> ReceiptSuggestion:
    """Turn raw OCR text into suggested transaction fields."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if not lines:
        return ReceiptSuggestion()

    amount, amount_confidence = extract_amount(lines)
    receipt_date, date_confidence = extract_date("\n".join(lines), today)
    merchant, merchant_confidence = extract_merchant(lines)
    return ReceiptSuggestion(
        amount=amount,
        amount_confidence=amount_confidence,
        date=receipt_date,
        date_confidence=date_confidence,
        merchant=merchant,
        merchant_confidence=merchant_confidence,
        raw_text="\n".join(lines)[:MAX_RAW_TEXT_CHARS],
    )
