"""Receipt capture: upload a photo, read it locally, attach it to a transaction.

Access rules
------------
* Every endpoint requires a signed-in user.
* A receipt that is not attached to a transaction yet is visible only to the
  user who uploaded it (and to admins).
* Once attached it can be viewed by any signed-in user, exactly like the
  transaction it belongs to (transactions are shared by the household).
* Only the uploader or an admin can re-attach or delete a receipt.
"""

import asyncio
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.dependencies import get_current_user, get_db
from app.models.attachment import Attachment
from app.models.transaction import Transaction
from app.models.user import User, UserRole
from app.rate_limit import limiter
from app.schemas.receipt import (
    AttachmentOut,
    ReceiptAttachIn,
    ReceiptLookupIn,
    ReceiptLookupOut,
    ReceiptScanOut,
    ReceiptSuggestionOut,
)
from app.services import receipt_storage
from app.services.receipt_parser import parse_receipt
from app.services.receipt_storage import ReceiptValidationError
from app.utils.app_date import get_app_date

router = APIRouter(prefix="/receipts", tags=["receipts"])

_READ_CHUNK = 1024 * 1024
# A scan whose form was abandoned (tab closed before saving or cancelling).
_PENDING_MAX_AGE = timedelta(hours=24)


def max_upload_bytes() -> int:
    return get_settings().RECEIPT_MAX_UPLOAD_MB * 1024 * 1024


async def read_limited(upload: UploadFile, max_bytes: int) -> bytes:
    """Read an upload, stopping as soon as it exceeds ``max_bytes``."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ReceiptValidationError(
                413, f"Receipt images can be at most {max_bytes // (1024 * 1024)} MB."
            )
        chunks.append(chunk)
    return b"".join(chunks)


def safe_original_filename(name: str | None) -> str | None:
    """Keep the client's filename for display only: base name, no control characters."""
    if not name:
        return None
    base = os.path.basename(name.replace("\\", "/"))
    base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip()
    return base[:255] or None


def can_view(attachment: Attachment, user: User) -> bool:
    if attachment.user_id == user.id or user.role == UserRole.admin:
        return True
    return attachment.transaction_id is not None


def can_modify(attachment: Attachment, user: User) -> bool:
    return attachment.user_id == user.id or user.role == UserRole.admin


async def _get_or_404(attachment_id: uuid.UUID, db: AsyncSession, user: User) -> Attachment:
    attachment = (
        await db.execute(
            select(Attachment).where(Attachment.id == attachment_id, Attachment.deleted_at == None)
        )
    ).scalar_one_or_none()
    # Same 404 whether it does not exist or is someone else's pending scan, so
    # ids cannot be probed.
    if attachment is None or not can_view(attachment, user):
        raise HTTPException(status_code=404, detail="Receipt not found")
    return attachment


async def _get_modifiable(attachment_id: uuid.UUID, db: AsyncSession, user: User) -> Attachment:
    attachment = await _get_or_404(attachment_id, db, user)
    if not can_modify(attachment, user):
        raise HTTPException(status_code=403, detail="Only the uploader or an admin can change this receipt")
    return attachment


async def _purge_abandoned(db: AsyncSession, user: User) -> None:
    """Remove this user's scans that were never attached to a transaction."""
    cutoff = datetime.now(timezone.utc) - _PENDING_MAX_AGE
    stale = (
        await db.execute(
            select(Attachment).where(
                Attachment.user_id == user.id,
                Attachment.transaction_id == None,
                Attachment.deleted_at == None,
                Attachment.created_at < cutoff,
            )
        )
    ).scalars().all()
    now = datetime.now(timezone.utc)
    for attachment in stale:
        attachment.deleted_at = now
        receipt_storage.delete_file(attachment.stored_filename)


@router.post("/scan", response_model=ReceiptScanOut, status_code=201)
@limiter.limit("30/minute")
async def scan_receipt(
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Store a receipt photo and suggest transaction fields read from it."""
    try:
        raw = await read_limited(file, max_upload_bytes())
        processed = await asyncio.to_thread(receipt_storage.process_image, raw)
    except ReceiptValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    del raw

    text = await asyncio.to_thread(receipt_storage.run_ocr, processed.data)
    suggestion = parse_receipt(text, today=await get_app_date(db))

    await _purge_abandoned(db, current_user)

    attachment = Attachment(
        user_id=current_user.id,
        stored_filename=receipt_storage.new_stored_filename(),
        original_filename=safe_original_filename(file.filename),
        content_type=receipt_storage.STORED_CONTENT_TYPE,
        size_bytes=len(processed.data),
        ocr_text=suggestion.raw_text or None,
    )
    await asyncio.to_thread(receipt_storage.save_file, attachment.stored_filename, processed.data)
    try:
        db.add(attachment)
        await db.commit()
        await db.refresh(attachment)
    except Exception:
        receipt_storage.delete_file(attachment.stored_filename)
        raise

    return ReceiptScanOut(
        attachment=AttachmentOut.model_validate(attachment),
        suggestion=ReceiptSuggestionOut(
            amount=suggestion.amount,
            amount_confidence=suggestion.amount_confidence,
            date=suggestion.date,
            date_confidence=suggestion.date_confidence,
            merchant=suggestion.merchant,
            merchant_confidence=suggestion.merchant_confidence,
            raw_text=suggestion.raw_text,
            ocr_available=text is not None,
        ),
    )


@router.post("/lookup", response_model=ReceiptLookupOut)
async def lookup_receipts(
    data: ReceiptLookupIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Which of these transactions have a receipt? Drives the list indicator."""
    if not data.transaction_ids:
        return ReceiptLookupOut(receipts={})
    rows = (
        await db.execute(
            select(Attachment.transaction_id, Attachment.id)
            .where(
                Attachment.transaction_id.in_(data.transaction_ids),
                Attachment.deleted_at == None,
            )
            .order_by(Attachment.created_at.desc())
        )
    ).all()
    receipts: dict[uuid.UUID, list[uuid.UUID]] = {}
    for transaction_id, attachment_id in rows:
        receipts.setdefault(transaction_id, []).append(attachment_id)
    return ReceiptLookupOut(receipts=receipts)


@router.get("/{attachment_id}", response_model=AttachmentOut)
async def get_receipt(
    attachment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await _get_or_404(attachment_id, db, current_user)


@router.get("/{attachment_id}/image")
async def get_receipt_image(
    attachment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    attachment = await _get_or_404(attachment_id, db, current_user)
    path = receipt_storage.stored_path(attachment.stored_filename)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Receipt image is missing from storage")
    return FileResponse(
        path,
        media_type=attachment.content_type,
        headers={
            "Content-Disposition": f'inline; filename="receipt-{attachment.id}.jpg"',
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.put("/{attachment_id}/transaction", response_model=AttachmentOut)
async def attach_receipt(
    attachment_id: uuid.UUID,
    data: ReceiptAttachIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Attach a scanned receipt to a saved transaction."""
    attachment = await _get_modifiable(attachment_id, db, current_user)
    transaction = (
        await db.execute(
            select(Transaction).where(
                Transaction.id == data.transaction_id, Transaction.deleted_at == None
            )
        )
    ).scalar_one_or_none()
    if transaction is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    attachment.transaction_id = transaction.id
    await db.commit()
    await db.refresh(attachment)
    return attachment


@router.delete("/{attachment_id}", status_code=204)
async def delete_receipt(
    attachment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Soft-delete the record and remove the image from disk."""
    attachment = await _get_modifiable(attachment_id, db, current_user)
    attachment.deleted_at = datetime.now(timezone.utc)
    await db.commit()
    receipt_storage.delete_file(attachment.stored_filename)
