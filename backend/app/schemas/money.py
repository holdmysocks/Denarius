from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, Field

# Money columns are Numeric(15, 2): at most 13 digits before the decimal point.
# Rejecting larger values in validation returns a 422 instead of letting the
# database raise a numeric overflow (HTTP 500).
MAX_MONEY = Decimal("9999999999999.99")

_CENT = Decimal("0.01")


def whole_cents(value: Decimal) -> Decimal:
    """Reject amounts finer than one cent.

    The database rounds to two places on write, so 3.335 would be stored as
    3.34 and checks made on the request (splits adding up to the total) would
    no longer hold for the stored rows. Trailing zeros ("10.100") are fine.
    """
    if not value.is_finite():
        raise ValueError("Amount must be a number")
    cents = value.quantize(_CENT)
    if cents != value:
        raise ValueError("Amount can have at most 2 decimal places")
    return cents


# Apply to any money input that is stored in a Numeric(15, 2) column.
TwoDecimalPlaces = AfterValidator(whole_cents)

PositiveMoney = Annotated[Decimal, Field(gt=0, le=MAX_MONEY), TwoDecimalPlaces]
