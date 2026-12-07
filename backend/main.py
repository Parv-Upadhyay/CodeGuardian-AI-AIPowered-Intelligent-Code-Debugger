"""CodeGuardian AI - Main Application Server."""
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from backend.core.config import settings
from backend.database.session import init_db
from backend.api.router import api_v1_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize SQLite database schema
    await init_db()
    # Load centralized custom rule pack on startup (safe fallback on missing/invalid file)
    from backend.rules.loader import rule_loader
    rule_loader.load(force=True)
    yield


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Intelligent AI Debugging Companion with Closed-Loop Verification.",
    lifespan=lifespan
)

# Enable CORS for VS Code Extension webviews
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_v1_router)


@app.get("/health")
async def health_check():
    from backend.providers.factory import get_ai_provider, get_provider_label
    from backend.rules.loader import rule_loader
    try:
        active = get_provider_label(get_ai_provider())
    except Exception as e:
        active = f"misconfigured ({type(e).__name__})"

    enabled_rules = rule_loader.get_rules(include_disabled=False)
    return {
        "status": "HEALTHY",
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "ai_provider": settings.AI_PROVIDER,
        "active_provider": active,
        "custom_rules_loaded": len(enabled_rules),
        "custom_rules_path": str(rule_loader.rules_path),
    }


def main():
    import uvicorn
    uvicorn.run("backend.main:app", host=settings.HOST, port=settings.PORT)


if __name__ == "__main__":
    main()
