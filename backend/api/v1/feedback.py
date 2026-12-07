"""CodeGuardian AI - Developer Feedback API Endpoint."""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from backend.database.session import get_db
from backend.database.crud import save_feedback
from shared.schemas.models import FeedbackRecord

router = APIRouter(prefix="/feedback", tags=["Feedback"])


@router.post("")
async def record_feedback(payload: FeedbackRecord, db: AsyncSession = Depends(get_db)):
    fb_model = await save_feedback(db, payload)
    return {
        "status": "RECORDED",
        "feedback_id": fb_model.feedback_id,
        "action": fb_model.action
    }
