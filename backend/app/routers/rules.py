"""Auto-categorisation rules: CRUD, ordering, matching and bulk apply."""
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user, get_db
from app.models.transaction_rule import TransactionRule
from app.models.user import User
from app.schemas.transaction_rule import (
    RuleApplyResult,
    RuleCreate,
    RuleMatchOut,
    RuleMatchRequest,
    RuleOut,
    RuleReorder,
    RuleUpdate,
)
from app.services import rule_service

router = APIRouter(prefix="/rules", tags=["rules"])


async def _get_or_404(rule_id: uuid.UUID, db: AsyncSession) -> TransactionRule:
    rule = await db.scalar(
        select(TransactionRule)
        .where(TransactionRule.id == rule_id, TransactionRule.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if rule is None:
        raise HTTPException(status_code=404, detail="Rule not found")
    return rule


async def _check_references(rule_like, db: AsyncSession) -> None:
    error = await rule_service.validate_references(
        db,
        category_id=rule_like.category_id,
        account_id=rule_like.account_id,
        expense_account_id=rule_like.expense_account_id,
    )
    if error:
        raise HTTPException(status_code=400, detail=error)


@router.get("", response_model=list[RuleOut])
async def list_rules(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(TransactionRule)
        .where(TransactionRule.deleted_at.is_(None))
        .order_by(TransactionRule.priority, TransactionRule.created_at)
    )
    return result.scalars().all()


@router.post("", response_model=RuleOut, status_code=201)
async def create_rule(
    data: RuleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await _check_references(data, db)
    values = data.model_dump()
    if values["priority"] is None:
        values["priority"] = await rule_service.next_priority(db)
    rule = TransactionRule(**values)
    db.add(rule)
    await db.commit()
    return await _get_or_404(rule.id, db)


@router.post("/reorder", status_code=204)
async def reorder_rules(
    data: RuleReorder,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Set priorities from the given order (first id = highest priority).

    Rules left out keep their relative order after the listed ones.
    """
    result = await db.execute(
        select(TransactionRule)
        .where(TransactionRule.deleted_at.is_(None))
        .order_by(TransactionRule.priority, TransactionRule.created_at)
    )
    rules = list(result.scalars().all())
    position = {rule_id: index for index, rule_id in enumerate(dict.fromkeys(data.ids))}
    rules.sort(key=lambda rule: position.get(rule.id, len(position)))
    for index, rule in enumerate(rules):
        rule.priority = index
    await db.commit()


@router.post("/match", response_model=Optional[RuleMatchOut])
async def match_rule(
    data: RuleMatchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """What the rules would fill in for a transaction being entered, or null."""
    return await rule_service.find_match(db, data.description, data.amount, data.type)


@router.get("/apply-preview", response_model=RuleApplyResult)
async def preview_apply(
    rule_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """How many existing uncategorised transactions the rules would categorise."""
    return RuleApplyResult(count=await rule_service.apply_to_existing(db, rule_id=rule_id, dry_run=True))


@router.post("/apply", response_model=RuleApplyResult)
async def apply_rules(
    rule_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    count = await rule_service.apply_to_existing(db, rule_id=rule_id)
    await db.commit()
    return RuleApplyResult(count=count)


@router.put("/{rule_id}", response_model=RuleOut)
async def update_rule(
    rule_id: uuid.UUID,
    data: RuleUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rule = await _get_or_404(rule_id, db)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(rule, field, value)
    if rule.amount_min is not None and rule.amount_max is not None and rule.amount_min > rule.amount_max:
        raise HTTPException(status_code=400, detail="amount_min cannot be greater than amount_max")
    await _check_references(rule, db)
    await db.commit()
    return await _get_or_404(rule.id, db)


@router.delete("/{rule_id}", status_code=204)
async def delete_rule(
    rule_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rule = await _get_or_404(rule_id, db)
    rule.deleted_at = datetime.now(timezone.utc)
    await db.commit()
