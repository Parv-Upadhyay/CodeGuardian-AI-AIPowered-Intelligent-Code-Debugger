"""CodeGuardian AI - API v1 Router Aggregator."""
from fastapi import APIRouter
from backend.api.v1.analyze import router as analyze_router
from backend.api.v1.fixes import router as fixes_router
from backend.api.v1.feedback import router as feedback_router
from backend.api.v1.sessions import router as sessions_router
from backend.api.v1.insights import router as insights_router
from backend.api.v1.complete import router as complete_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(analyze_router)
api_v1_router.include_router(fixes_router)
api_v1_router.include_router(feedback_router)
api_v1_router.include_router(sessions_router)
api_v1_router.include_router(insights_router)
api_v1_router.include_router(complete_router)

