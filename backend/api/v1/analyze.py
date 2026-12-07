"""CodeGuardian AI - Analysis API Endpoint."""
import time
import hashlib
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from backend.database.session import get_db
from typing import Optional
from backend.database.crud import (
    get_or_create_project,
    get_or_create_session,
    save_issue,
    resolve_missing_issues,
    get_feedback_adaptation_rules
)
from backend.analysis.static_analyzer import StaticAnalysisEngine
from shared.schemas.models import AnalysisRequest, AnalysisResponse
from shared.taxonomy.categories import SeverityLevel, ConfidenceLevel
from backend.core.config import settings
import logging

router = APIRouter(prefix="/analyze", tags=["Analysis"])
logger = logging.getLogger("codeguardian.analyze")


@router.post("", response_model=AnalysisResponse)
async def analyze_code(payload: AnalysisRequest, db: AsyncSession = Depends(get_db)):
    start_time = time.perf_counter()
    safe_file_path = (payload.file_path or "untitled.py").strip() or "untitled.py"
    safe_project_id = (payload.project_id or "default-project").strip() or "default-project"
    safe_code = (payload.code or "").replace("\x00", "")

    # Ensure project exists in DB
    await get_or_create_project(
        db,
        project_id=safe_project_id,
        name=safe_project_id,
        root_path=safe_file_path
    )

    if payload.session_id:
        await get_or_create_session(db, safe_project_id, payload.session_id)

    # 1. Deterministic Static & AST Analysis (Stage 1 Fast Pass)
    issues = StaticAnalysisEngine.analyze(
        safe_code,
        safe_file_path,
        safe_project_id,
        language_id=payload.language_id
    )

    # 1b. Context-Aware LLM Semantic Scanner (Stage 2 Deep Pass)
    provider_used = "static-analysis"
    model_used = None
    deep_scan_status = "skipped"
    deep_scan_reason = "Deep scan was not requested; only static analysis ran."
    if payload.deep_scan:
        deep_scan_status = "failed"
        provider = None
        try:
            from backend.providers.factory import get_ai_provider, get_provider_label, get_provider_model
            from backend.agents.semantic_analyzer import SemanticAnalyzerAgent
            provider = get_ai_provider()
            semantic_agent = SemanticAnalyzerAgent(provider)
            sem_issues = await semantic_agent.analyze(
                safe_code,
                safe_file_path,
                safe_project_id,
                language_id=payload.language_id
            )
            provider_used = get_provider_label(provider)
            model_used = get_provider_model(provider)
            deep_scan_status = "completed"
            deep_scan_reason = None
            existing_signatures = {(i.location.line_start, i.location.col_start, i.category, i.title.lower()) for i in issues}
            for si in sem_issues:
                if (si.location.line_start, si.location.col_start, si.category, si.title.lower()) not in existing_signatures:
                    issues.append(si)
        except Exception as e:
            from backend.providers.factory import get_provider_label, get_provider_model
            if provider is not None:
                provider_used = get_provider_label(provider)
                model_used = get_provider_model(provider)
            else:
                provider_used = settings.AI_PROVIDER.lower()
            deep_scan_reason = str(e) or type(e).__name__
            logger.warning("Deep scan failed (%s): %s", type(e).__name__, deep_scan_reason)

    # 2. Bounded Feedback Adaptation (Filter developer-rejected non-critical noise)
    adaptation = await get_feedback_adaptation_rules(db, safe_project_id)
    suppressed_titles = set(adaptation.get("suppressed_titles", []))

    # Stable IDs keep keystroke-by-keystroke scans from creating duplicate history rows.
    for issue in issues:
        issue.session_id = payload.session_id
        identity = "\0".join((
            safe_project_id,
            payload.session_id or "",
            safe_file_path,
            str(issue.location.line_start),
            str(issue.location.col_start or 0),
            str(issue.category.value),
            issue.title,
        ))
        issue.issue_id = f"cg-{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16]}"

    filtered_issues = []
    for issue in issues:
        # Suppress repeated developer-rejected heuristics unless they are critical ERROR findings
        if (
            issue.title in suppressed_titles
            and issue.severity != SeverityLevel.ERROR
            and issue.confidence in (ConfidenceLevel.LOW, ConfidenceLevel.MEDIUM)
        ):
            continue
        filtered_issues.append(issue)

    await resolve_missing_issues(
        db,
        safe_project_id,
        safe_file_path,
        payload.session_id,
        {issue.issue_id for issue in issues},
    )

    # 3. Deterministic Ranking: Higher severity and higher confidence first
    severity_rank = {
        SeverityLevel.ERROR: 0,
        SeverityLevel.WARNING: 1,
        SeverityLevel.INFORMATION: 2,
        SeverityLevel.HINT: 3
    }
    confidence_rank = {
        ConfidenceLevel.HIGH: 0,
        ConfidenceLevel.MEDIUM: 1,
        ConfidenceLevel.LOW: 2
    }
    filtered_issues.sort(
        key=lambda i: (severity_rank.get(i.severity, 4), confidence_rank.get(i.confidence, 4))
    )

    # 4. Persist issues to database
    for issue in filtered_issues:
        await save_issue(db, issue)

    duration_ms = (time.perf_counter() - start_time) * 1000

    logger.info(
        "analysis deep_scan=%s provider=%s model=%s status=%s",
        payload.deep_scan,
        provider_used,
        model_used or "unknown",
        deep_scan_status,
    )

    return AnalysisResponse(
        issues=filtered_issues,
        total_issues=len(filtered_issues),
        analysis_duration_ms=round(duration_ms, 2),
        mode=payload.mode or "technical",
        provider_used=provider_used,
        model_used=model_used,
        deep_scan_status=deep_scan_status,
        deep_scan_reason=deep_scan_reason,
        backend_version=settings.VERSION,
    )
