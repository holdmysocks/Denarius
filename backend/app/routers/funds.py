import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.dependencies import get_current_user, get_db
from app.models.account import Account
from app.models.planning import FundContribution, SinkingFund
from app.models.user import User
from app.schemas.planning import (
    ContributionCreate,
    ContributionOut,
    FundAccountSummary,
    FundCreate,
    FundOut,
    FundsOverview,
    FundUpdate,
)
from app.services.planning_math import (
    contributions_left,
    expected_allocation,
    fund_status,
    required_monthly_contribution,
)
from app.utils.app_date import get_app_date

router = APIRouter(prefix="/funds", tags=["sinking funds"])

ZERO = Decimal("0.00")


def fund_out(fund: SinkingFund, today: date) -> FundOut:
    target, allocated = fund.target_amount, fund.allocated_amount
    has_date = fund.target_date is not None
    return FundOut(
        id=fund.id,
        name=fund.name,
        account_id=fund.account_id,
        account_name=fund.account.name if fund.account else "",
        target_amount=target,
        target_date=fund.target_date,
        start_date=fund.start_date,
        allocated_amount=allocated,
        notes=fund.notes,
        remaining=max(target - allocated, ZERO),
        progress_percent=round(min(float(allocated / target) * 100, 100.0), 1) if target > 0 else 0.0,
        required_monthly=required_monthly_contribution(target, allocated, today, fund.target_date),
        contributions_left=contributions_left(today, fund.target_date) if has_date else None,
        expected_allocation=(
            expected_allocation(target, fund.start_date, fund.target_date, today) if has_date else None
        ),
        status=fund_status(target, allocated, fund.start_date, fund.target_date, today),
    )


async def _get_fund(fund_id: uuid.UUID, db: AsyncSession, *, lock: bool = False) -> SinkingFund:
    query = (
        select(SinkingFund)
        .options(selectinload(SinkingFund.account))
        .where(SinkingFund.id == fund_id, SinkingFund.deleted_at.is_(None))
        # Re-read after a commit so computed fields never use stale values.
        .execution_options(populate_existing=True)
    )
    if lock:
        query = query.with_for_update(of=SinkingFund)
    fund = (await db.execute(query)).scalar_one_or_none()
    if fund is None:
        raise HTTPException(status_code=404, detail="Fund not found")
    return fund


async def _require_account(account_id: uuid.UUID, db: AsyncSession) -> Account:
    account = (
        await db.execute(
            select(Account).where(
                Account.id == account_id, Account.deleted_at.is_(None), Account.is_active.is_(True)
            )
        )
    ).scalar_one_or_none()
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return account


@router.get("", response_model=FundsOverview)
async def list_funds(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    today = await get_app_date(db)
    funds = (
        await db.execute(
            select(SinkingFund)
            .options(selectinload(SinkingFund.account))
            .where(SinkingFund.deleted_at.is_(None))
            .order_by(SinkingFund.target_date.asc().nulls_last(), SinkingFund.name)
        )
    ).scalars().all()

    per_account: dict[uuid.UUID, FundAccountSummary] = {}
    for fund in funds:
        account = fund.account
        summary = per_account.get(fund.account_id)
        if summary is None:
            summary = per_account[fund.account_id] = FundAccountSummary(
                account_id=fund.account_id,
                account_name=account.name if account else "",
                balance=account.current_balance if account else ZERO,
                allocated=ZERO,
                unallocated=ZERO,
                over_allocated=False,
            )
        summary.allocated += fund.allocated_amount
    for summary in per_account.values():
        summary.unallocated = summary.balance - summary.allocated
        summary.over_allocated = summary.unallocated < 0

    return FundsOverview(
        as_of=today,
        funds=[fund_out(f, today) for f in funds],
        accounts=sorted(per_account.values(), key=lambda s: s.account_name),
        total_allocated=sum((f.allocated_amount for f in funds), ZERO),
        total_target=sum((f.target_amount for f in funds), ZERO),
    )


@router.post("", response_model=FundOut, status_code=201)
async def create_fund(
    data: FundCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await _require_account(data.account_id, db)
    today = await get_app_date(db)
    fund = SinkingFund(
        name=data.name.strip(),
        account_id=data.account_id,
        target_amount=data.target_amount,
        target_date=data.target_date,
        start_date=today,
        allocated_amount=data.initial_allocation,
        notes=data.notes,
        created_by=current_user.id,
    )
    db.add(fund)
    await db.flush()
    if data.initial_allocation > 0:
        db.add(
            FundContribution(
                fund_id=fund.id,
                amount=data.initial_allocation,
                date=today,
                note="Starting amount",
                created_by=current_user.id,
            )
        )
    await db.commit()
    return fund_out(await _get_fund(fund.id, db), today)


@router.put("/{fund_id}", response_model=FundOut)
async def update_fund(
    fund_id: uuid.UUID,
    data: FundUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    fund = await _get_fund(fund_id, db)
    changes = data.model_dump(exclude_unset=True)
    if "account_id" in changes and changes["account_id"] != fund.account_id:
        await _require_account(changes["account_id"], db)
    if "name" in changes:
        changes["name"] = changes["name"].strip()
    for field_name, value in changes.items():
        setattr(fund, field_name, value)
    await db.commit()
    return fund_out(await _get_fund(fund_id, db), await get_app_date(db))


@router.delete("/{fund_id}", status_code=204)
async def delete_fund(
    fund_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Soft delete. The earmarked money simply becomes unallocated again."""
    fund = await _get_fund(fund_id, db)
    fund.deleted_at = datetime.now(timezone.utc)
    await db.commit()


@router.get("/{fund_id}/contributions", response_model=list[ContributionOut])
async def list_contributions(
    fund_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await _get_fund(fund_id, db)
    result = await db.execute(
        select(FundContribution)
        .where(FundContribution.fund_id == fund_id)
        .order_by(FundContribution.date.desc(), FundContribution.created_at.desc())
    )
    return result.scalars().all()


@router.post("/{fund_id}/contributions", response_model=FundOut, status_code=201)
async def add_contribution(
    fund_id: uuid.UUID,
    data: ContributionCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Allocate to or withdraw from a fund. No account balance changes."""
    fund = await _get_fund(fund_id, db, lock=True)
    today = await get_app_date(db)
    signed = data.amount if data.kind == "allocate" else -data.amount
    if fund.allocated_amount + signed < 0:
        raise HTTPException(
            status_code=409,
            detail=f"Only {fund.allocated_amount:.2f} is allocated to this fund",
        )
    fund.allocated_amount = fund.allocated_amount + signed
    db.add(
        FundContribution(
            fund_id=fund.id,
            amount=signed,
            date=data.date or today,
            note=data.note,
            created_by=current_user.id,
        )
    )
    await db.commit()
    return fund_out(await _get_fund(fund_id, db), today)
