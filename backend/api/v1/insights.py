from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from backend.database.session import get_db
from backend.database.crud import get_team_insights

router = APIRouter(prefix="/insights", tags=["Insights"])


@router.get("/team")
async def get_team_bug_insights(
    project_id: Optional[str] = Query(None, description="Optional project ID to scope team metrics"),
    db: AsyncSession = Depends(get_db)
):
    """Provides aggregated team-level insights into common bug patterns, fix acceptance rates, and code health."""
    return await get_team_insights(db, project_id=project_id)
