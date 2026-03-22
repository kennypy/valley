from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models import Job, User
from app.rate_limit import limiter
from app.schemas import RecentJobStat, StatsSummaryResponse

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get("/summary", response_model=StatsSummaryResponse)
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def get_summary(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get aggregate compression statistics for the current user."""
    base = select(Job).where(Job.user_id == user.id)

    # Total and status counts
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0
    completed = (
        await db.execute(
            select(func.count()).select_from(
                base.where(Job.status == "completed").subquery()
            )
        )
    ).scalar() or 0
    failed = (
        await db.execute(
            select(func.count()).select_from(base.where(Job.status == "failed").subquery())
        )
    ).scalar() or 0

    # Aggregates on completed jobs
    agg_query = select(
        func.avg(Job.compression_ratio),
        func.coalesce(func.sum(Job.input_size_bytes), 0),
        func.coalesce(func.sum(Job.output_size_bytes), 0),
    ).where(Job.user_id == user.id, Job.status == "completed")

    row = (await db.execute(agg_query)).one()
    avg_ratio = float(row[0]) if row[0] else None
    total_input = int(row[1])
    total_output = int(row[2])

    return StatsSummaryResponse(
        total_jobs=total,
        completed_jobs=completed,
        failed_jobs=failed,
        avg_compression_ratio=avg_ratio,
        total_bytes_saved=max(0, total_input - total_output),
        total_input_bytes=total_input,
        total_output_bytes=total_output,
    )


@router.get("/recent", response_model=list[RecentJobStat])
@limiter.limit(settings.RATE_LIMIT_DEFAULT)
async def get_recent(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get the last 50 completed jobs with compression stats."""
    query = (
        select(Job)
        .where(Job.user_id == user.id, Job.status == "completed")
        .order_by(Job.created_at.desc())
        .limit(50)
    )
    result = await db.execute(query)
    return result.scalars().all()
