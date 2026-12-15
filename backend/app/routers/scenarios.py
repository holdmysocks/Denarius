import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user, get_db
from app.models.planning import Scenario
from app.models.user import User
from app.schemas.planning import (
    Adjustment,
    ProjectIn,
    ProjectLoan,
    ProjectOut,
    ProjectPoint,
    ProjectSummary,
    ScenarioCreate,
    ScenarioOut,
    ScenarioUpdate,
)
from app.services.planning_data import load_scenario_inputs
from app.services.scenario_engine import ScenarioResult, project_scenario
from app.utils.app_date import get_app_date

router = APIRouter(prefix="/scenarios", tags=["scenarios"])

_adjustments = TypeAdapter(list[Adjustment])


def _stored(adjustments: list) -> list[dict]:
    """JSON-safe form for the JSONB column."""
    return _adjustments.dump_python(adjustments, mode="json")


def project_out(result: ScenarioResult, months: int) -> ProjectOut:
    base, scen = result.baseline, result.scenario
    return ProjectOut(
        start=result.start,
        end=result.end,
        months=months,
        points=[
            ProjectPoint(
                date=b.date,
                baseline_liquid=float(b.liquid),
                scenario_liquid=float(s.liquid),
                baseline_net_worth=float(b.net_worth),
                scenario_net_worth=float(s.net_worth),
            )
            for b, s in zip(base.points, scen.points)
        ],
        summary=ProjectSummary(
            liquid_baseline=float(base.points[-1].liquid),
            liquid_scenario=float(scen.points[-1].liquid),
            liquid_delta=float(result.liquid_delta),
            net_worth_baseline=float(base.points[-1].net_worth),
            net_worth_scenario=float(scen.points[-1].net_worth),
            net_worth_delta=float(result.net_worth_delta),
            min_liquid_baseline=float(base.min_liquid),
            min_liquid_baseline_date=base.min_liquid_date,
            min_liquid_scenario=float(scen.min_liquid),
            min_liquid_scenario_date=scen.min_liquid_date,
        ),
        loans=[
            ProjectLoan(
                account_id=loan.account_id,
                name=loan.name,
                baseline_payoff_date=loan.baseline_payoff_date,
                scenario_payoff_date=loan.scenario_payoff_date,
                months_saved=loan.months_saved,
                baseline_interest=float(loan.baseline_interest),
                scenario_interest=float(loan.scenario_interest),
                interest_saved=float(loan.interest_saved),
            )
            for loan in result.loans
        ],
    )


async def _get_or_404(scenario_id: uuid.UUID, db: AsyncSession) -> Scenario:
    scenario = (
        await db.execute(
            select(Scenario).where(Scenario.id == scenario_id, Scenario.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    if scenario is None:
        raise HTTPException(status_code=404, detail="Scenario not found")
    return scenario


@router.get("", response_model=list[ScenarioOut])
async def list_scenarios(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Scenario).where(Scenario.deleted_at.is_(None)).order_by(Scenario.name)
    )
    return result.scalars().all()


@router.post("", response_model=ScenarioOut, status_code=201)
async def create_scenario(
    data: ScenarioCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    scenario = Scenario(
        name=data.name.strip(),
        description=data.description,
        adjustments=_stored(data.adjustments),
        created_by=current_user.id,
    )
    db.add(scenario)
    await db.commit()
    await db.refresh(scenario)
    return scenario


@router.post("/project", response_model=ProjectOut)
async def project(
    data: ProjectIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Baseline vs. the given adjustments. Read-only: nothing is saved or changed.

    Adjustments that point at a recurring item or loan that no longer exists
    are ignored.
    """
    today = await get_app_date(db)
    accounts, flows, loans = await load_scenario_inputs(
        db,
        today,
        include_extra_expenses=data.include_extra_expenses,
        include_budgets=data.include_budgets,
        exclude_overlapping_budgets=data.exclude_overlapping_budgets,
    )
    result = project_scenario(
        accounts,
        flows,
        loans,
        [a.model_dump() for a in data.adjustments],
        today,
        data.months,
    )
    return project_out(result, data.months)


@router.put("/{scenario_id}", response_model=ScenarioOut)
async def update_scenario(
    scenario_id: uuid.UUID,
    data: ScenarioUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    scenario = await _get_or_404(scenario_id, db)
    if "name" in data.model_fields_set:
        scenario.name = data.name.strip()
    if "description" in data.model_fields_set:
        scenario.description = data.description
    if "adjustments" in data.model_fields_set:
        scenario.adjustments = _stored(data.adjustments)
    await db.commit()
    await db.refresh(scenario)
    return scenario


@router.delete("/{scenario_id}", status_code=204)
async def delete_scenario(
    scenario_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    scenario = await _get_or_404(scenario_id, db)
    scenario.deleted_at = datetime.now(timezone.utc)
    await db.commit()
