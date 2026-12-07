"""CodeGuardian AI - Debugging Sessions & Metrics API Endpoint."""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from backend.database.session import get_db
from backend.database.crud import get_session_summary

router = APIRouter(prefix="/sessions", tags=["Sessions"])


@router.get("/{session_id}")
async def get_session(session_id: str, db: AsyncSession = Depends(get_db)):
    summary = await get_session_summary(db, session_id)
    if not summary:
        return {
            "session_id": session_id,
            "project_id": None,
            "start_time": None,
            "total_issues": 0,
            "resolved_issues": 0,
            "active_mode": "learning",
            "issues": [],
        }
    return summary
