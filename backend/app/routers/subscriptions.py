import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user, get_db
from app.models.recurring_item import RecurringItem
from app.models.subscription_dismissal import KIND_DRIFT, KIND_SUGGESTION
from app.models.user import User
from app.routers.recurring import (
    _build_single_out,
    _check_once_per_month_category,
    _get_or_404,
    _validate_recurring_references,
)
from app.schemas.recurring_item import RecurringOut
from app.schemas.subscription import (
    DismissalOut,
    PriceDriftOut,
    SubscriptionCostOut,
    SubscriptionOverviewOut,
    SubscriptionSuggestionOut,
    SuggestionCreateIn,
    SuggestionKeyIn,
)
from app.services import subscription_service
from app.services.subscription_detection import PriceDrift, drift_key
from app.utils.app_date import get_app_date

router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])


def _drift_out(drift: PriceDrift | None) -> PriceDriftOut | None:
    if drift is None:
        return None
    return PriceDriftOut(
        old_amount=float(drift.old_amount),
        new_amount=float(drift.new_amount),
        change=float(drift.change),
        percent_change=float(drift.percent_change),
        annual_impact=float(drift.annual_impact),
        direction=drift.direction,
        since_date=drift.since_date,
        occurrences=drift.occurrences,
        previous_amount=float(drift.previous_amount) if drift.previous_amount is not None else None,
    )


def _suggestion_out(s: subscription_service.Suggestion) -> SubscriptionSuggestionOut:
    c = s.candidate
    return SubscriptionSuggestionOut(
        key=c.key,
        name=c.name,
        frequency=c.frequency,
        typical_amount=float(c.typical_amount),
        last_amount=float(c.last_amount),
        last_date=c.last_date,
        next_expected_date=c.next_expected_date,
        occurrences=c.occurrences,
        monthly_cost=float(c.monthly_cost),
        yearly_cost=float(c.yearly_cost),
        account_id=c.account_id,
        category_id=s.category_id,
        expense_account_id=c.expense_account_id,
        category_conflict=s.category_conflict,
    )


@router.get("/overview", response_model=SubscriptionOverviewOut)
async def overview(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Monthly and yearly cost of active bills and subscriptions, costliest first, with price drift."""
    costs = await subscription_service.recurring_outflows(db, await get_app_date(db))
    return SubscriptionOverviewOut(
        total_monthly=float(sum(c.monthly_cost for c in costs)),
        total_yearly=float(sum(c.yearly_cost for c in costs)),
        drift_count=sum(1 for c in costs if c.drift is not None),
        items=[
            SubscriptionCostOut(
                id=c.item.id,
                name=c.item.name,
                type=c.item.type,
                frequency=c.item.frequency,
                amount=float(c.item.amount),
                monthly_cost=float(c.monthly_cost),
                yearly_cost=float(c.yearly_cost),
                next_due_date=c.item.next_due_date,
                category_id=c.item.category_id,
                drift=_drift_out(c.drift),
            )
            for c in costs
        ],
    )


async def _open_drift(item: RecurringItem, db: AsyncSession) -> PriceDrift:
    drift = await subscription_service.get_item_drift(db, item, await get_app_date(db))
    if drift is None:
        raise HTTPException(status_code=409, detail="This item has no open price change")
    return drift


@router.post("/drift/{item_id}/accept", response_model=RecurringOut)
async def accept_drift(
    item_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Make the latest paid amount the recurring item's amount."""
    item = await _get_or_404(item_id, db)
    subscription_service.accept_drift(item, await _open_drift(item, db))
    await db.commit()
    await db.refresh(item)
    return await _build_single_out(item, db)


@router.post("/drift/{item_id}/dismiss", status_code=204)
async def dismiss_drift(
    item_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Hide this price change; a change to a different amount is flagged again."""
    item = await _get_or_404(item_id, db)
    drift = await _open_drift(item, db)
    await subscription_service.dismiss(
        db,
        KIND_DRIFT,
        drift_key(item.id, drift.new_amount),
        current_user.id,
        label=f"{item.name}: {drift.old_amount} → {drift.new_amount}",
        recurring_item_id=item.id,
    )


@router.get("/suggestions", response_model=list[SubscriptionSuggestionOut])
async def list_suggestions(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Repeating expenses that look like subscriptions but have no recurring item."""
    found = await subscription_service.suggestions(db, await get_app_date(db))
    return [_suggestion_out(s) for s in found]


async def _suggestion_or_404(key: str, db: AsyncSession) -> subscription_service.Suggestion:
    for s in await subscription_service.suggestions(db, await get_app_date(db)):
        if s.candidate.key == key:
            return s
    raise HTTPException(status_code=404, detail="Suggestion not found")


@router.post("/suggestions/ignore", status_code=204)
async def ignore_suggestion(
    data: SuggestionKeyIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    suggestion = await _suggestion_or_404(data.key, db)
    await subscription_service.dismiss(
        db, KIND_SUGGESTION, data.key, current_user.id, label=suggestion.candidate.name
    )


@router.post("/suggestions/create", response_model=RecurringOut, status_code=201)
async def create_from_suggestion(
    data: SuggestionCreateIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create a recurring item from a suggestion.

    Past payments stay unlinked (see ``subscription_service.record_accepted``);
    the item takes over the last payment's date and amount.
    """
    suggestion = await _suggestion_or_404(data.key, db)
    await _validate_recurring_references(
        account_id=data.account_id,
        category_id=data.category_id,
        expense_account_id=data.expense_account_id,
        recurring_type=data.type,
        db=db,
    )
    await _check_once_per_month_category(data.category_id, db)
    item = RecurringItem(**data.model_dump(exclude={"key"}), created_by=current_user.id)
    db.add(item)
    await db.flush()
    await subscription_service.record_accepted(db, item, suggestion.candidate)
    await db.commit()
    await db.refresh(item)
    return await _build_single_out(item, db)


@router.get("/dismissals", response_model=list[DismissalOut])
async def list_dismissals(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await subscription_service.list_dismissals(db)


@router.delete("/dismissals/{dismissal_id}", status_code=204)
async def restore_dismissal(
    dismissal_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Undo an ignore or dismiss, so the suggestion or price change shows again."""
    if not await subscription_service.restore(db, dismissal_id):
        raise HTTPException(status_code=404, detail="Dismissal not found")
