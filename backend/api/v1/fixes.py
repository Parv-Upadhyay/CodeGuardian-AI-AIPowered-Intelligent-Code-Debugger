"""CodeGuardian AI - Fix Generation, Validation & Application API Endpoints."""
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.database.session import get_db
from backend.database.models import IssueModel, ProjectModel
from backend.database.crud import save_fix, save_validation
from backend.providers.factory import get_ai_provider
from backend.agents.orchestrator import DebuggingOrchestrator
from backend.validation.patcher import CodePatcher
from shared.schemas.models import (
    FixRequest, FixAndValidateResponse, DetectedIssue, IssueLocation
)
from shared.taxonomy.categories import BugCategory, SeverityLevel, ConfidenceLevel

router = APIRouter(prefix="/fixes", tags=["Fixes"])


@router.post("/generate-and-validate", response_model=FixAndValidateResponse)
async def generate_and_validate_fix(payload: FixRequest, db: AsyncSession = Depends(get_db)):
    # Retrieve issue from database or reconstruct from request
    res = await db.execute(select(IssueModel).where(IssueModel.issue_id == payload.issue_id))
    issue_model = res.scalars().first()
    if not issue_model:
        raise HTTPException(status_code=404, detail="Issue not found; reanalyze the file before requesting a fix")

    issue = DetectedIssue(
            issue_id=issue_model.issue_id,
            project_id=issue_model.project_id,
            session_id=issue_model.session_id,
            location=IssueLocation(
                file_path=issue_model.file_path,
                line_start=issue_model.line_start,
                line_end=issue_model.line_end,
                col_start=issue_model.col_start,
                col_end=issue_model.col_end
            ),
            category=BugCategory(issue_model.category),
            severity=SeverityLevel(issue_model.severity),
            confidence=ConfidenceLevel(issue_model.confidence),
            title=issue_model.title,
            description=issue_model.description,
            root_cause=issue_model.root_cause,
            source=issue_model.source,
            status=issue_model.status,
            evidence=issue_model.evidence
        )

    import logging
    from backend.core.config import settings
    from backend.providers.factory import get_ai_provider, get_provider_label, get_provider_model
    from backend.rules.loader import rule_loader

    logger = logging.getLogger("codeguardian.fixes")

    # Enrich issue with matching custom rule metadata (rule_id & fix_hint)
    matched_rule = rule_loader.find_matching_rule_for_issue(issue, payload.code)
    if matched_rule:
        if not getattr(issue, "rule_id", None):
            issue.rule_id = matched_rule.id
        if not getattr(issue, "fix_hint", None) and matched_rule.fix_hint:
            issue.fix_hint = matched_rule.fix_hint
        if not getattr(issue, "fix_guidance", None) and matched_rule.fix_guidance:
            issue.fix_guidance = matched_rule.fix_guidance

    try:
        provider = get_ai_provider()
        orchestrator = DebuggingOrchestrator(provider)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))

    req_mode = payload.mode or "technical"
    req_difficulty = payload.learning_difficulty or "easy"

    try:
        fix, validation, tests, guidance = await orchestrator.execute_repair_loop(
            issue, payload.code, mode=req_mode, learning_difficulty=req_difficulty
        )
        active_provider = get_provider_label(provider)
        active_model = get_provider_model(provider)
        logger.info(
            "Fix generation completed using active_provider='%s' active_model='%s' (configured_mode='%s')",
            active_provider,
            active_model,
            settings.AI_PROVIDER,
        )
    except ValueError as e:
        # Configuration or authentication error (missing/invalid API key)
        raise HTTPException(
            status_code=400,
            detail=str(e)
        )
    except RuntimeError as e:
        # Local weights missing dependencies/VRAM, or upstream API rate-limit/error
        raise HTTPException(
            status_code=503,
            detail=str(e)
        )
    except (httpx.ReadTimeout, httpx.ConnectTimeout) as e:
        raise HTTPException(
            status_code=504,
            detail=f"AI Provider timed out: {str(e)}. Consider checking network connection or switching to offline mode."
        )
    except (json.JSONDecodeError, KeyError) as e:
        raise HTTPException(
            status_code=502,
            detail=f"AI provider returned an unparseable response: {str(e)}"
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Fix generation failed: {str(e)}"
        )

    # Persist fix and validation in database
    await save_fix(db, fix)
    await save_validation(db, validation)

    cat_str = str(issue.category.value if hasattr(issue.category, "value") else issue.category)
    test_code_str = tests[0].test_code if tests else None

    return FixAndValidateResponse(
        fix=fix,
        validation=validation,
        tests=tests,
        learning_guidance=guidance,
        root_cause=issue.root_cause,
        category=cat_str,
        fixed_code=fix.fixed_code if fix else None,
        unit_tests=test_code_str,
        provider_used=active_provider,
        model_used=active_model,
    )


class ApplyFixPayload(FixRequest):
    replacement_code: str
    original_code: str
    fixed_code: str = ""


@router.post("/apply")
async def apply_fix(payload: ApplyFixPayload, db: AsyncSession = Depends(get_db)):
    """Explicit developer action to write the accepted fix to the actual source file."""
    project_result = await db.execute(select(ProjectModel).where(ProjectModel.project_id == payload.project_id))
    project = project_result.scalars().first()
    if not project:
        raise HTTPException(status_code=404, detail="Project workspace not found")

    p = Path(payload.file_path).resolve()
    registered_path = Path(project.root_path).resolve()
    if p != registered_path:
        raise HTTPException(status_code=403, detail="Target file is outside the analyzed workspace file")
    if not p.exists():
        raise HTTPException(status_code=404, detail="Target file not found")

    with p.open("r", encoding="utf-8", newline="") as source_file:
        content = source_file.read()
    if content.replace("\r\n", "\n") != payload.code.replace("\r\n", "\n"):
        raise HTTPException(status_code=409, detail="Target file changed since the fix was generated; analyze it again")
    ok, updated, err = CodePatcher.apply_patch_or_fixed(
        content,
        payload.original_code,
        payload.replacement_code,
        fixed_code=payload.fixed_code
    )

    if not ok:
        raise HTTPException(status_code=400, detail=f"Failed to apply patch: {err}")

    with p.open("w", encoding="utf-8", newline="") as target_file:
        target_file.write(updated)
    return {"status": "SUCCESS", "message": f"Successfully applied fix to {p.name}"}
