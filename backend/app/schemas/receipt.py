import uuid
from datetime import date as _Date, datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, Field


class AttachmentOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    transaction_id: Optional[uuid.UUID]
    original_filename: Optional[str]
    content_type: str
    size_bytes: int
    created_at: datetime


class ReceiptSuggestionOut(BaseModel):
    """Fields read from the receipt. A null field could not be read; each
    confidence is between 0 (not found) and 1."""

    amount: Optional[Decimal] = None
    amount_confidence: float = 0.0
    date: Optional[_Date] = None
    date_confidence: float = 0.0
    merchant: Optional[str] = None
    merchant_confidence: float = 0.0
    raw_text: str = ""
    # False when Tesseract is missing or failed: the image is stored, but
    # nothing could be suggested.
    ocr_available: bool = True


class ReceiptScanOut(BaseModel):
    attachment: AttachmentOut
    suggestion: ReceiptSuggestionOut


class ReceiptAttachIn(BaseModel):
    transaction_id: uuid.UUID


class ReceiptLookupIn(BaseModel):
    transaction_ids: list[uuid.UUID] = Field(max_length=500)


class ReceiptLookupOut(BaseModel):
    # transaction id -> ids of its receipts, newest first
    receipts: dict[uuid.UUID, list[uuid.UUID]]
