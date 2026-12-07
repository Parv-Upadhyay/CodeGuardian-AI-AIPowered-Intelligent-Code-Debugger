"""CodeGuardian AI - Database CRUD Operations."""
from datetime import datetime
from typing import List, Optional
from sqlalchemy.exc import IntegrityError
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.database.models import (
    ProjectModel, SessionModel, IssueModel, FixModel, ValidationModel, FeedbackModel
)
from shared.schemas.models import (
    DetectedIssue, FixSuggestion, ValidationResult, FeedbackRecord
)


async def get_or_create_project(db: AsyncSession, project_id: str, name: str, root_path: str) -> ProjectModel:
    safe_project_id = (project_id or "default-project").strip() or "default-project"
    safe_name = (name or safe_project_id).strip() or safe_project_id
    safe_root = (root_path or safe_project_id).strip() or safe_project_id

    result = await db.execute(select(ProjectModel).where(ProjectModel.project_id == safe_project_id))
    project = result.scalars().first()
    if project:
        return project

    # Avoid violating UNIQUE(root_path) when different projects inspect the same path or untitled buffer
    res_path = await db.execute(select(ProjectModel).where(ProjectModel.root_path == safe_root))
    existing_by_path = res_path.scalars().first()
    candidate_root = safe_root if not existing_by_path else f"{safe_project_id}::{safe_root}"

    project = ProjectModel(project_id=safe_project_id, name=safe_name, root_path=candidate_root)
    db.add(project)
    try:
        await db.commit()
        await db.refresh(project)
        return project
    except IntegrityError:
        await db.rollback()
        result = await db.execute(select(ProjectModel).where(ProjectModel.project_id == safe_project_id))
        existing = result.scalars().first()
        if existing:
            return existing
        raise


async def get_or_create_session(db: AsyncSession, project_id: str, session_id: str) -> SessionModel:
    result = await db.execute(select(SessionModel).where(SessionModel.session_id == session_id))
    session = result.scalars().first()
    if not session:
        session = SessionModel(session_id=session_id, project_id=project_id)
        db.add(session)
        await db.commit()
        await db.refresh(session)
    return session


async def save_issue(db: AsyncSession, issue: DetectedIssue) -> IssueModel:
    result = await db.execute(select(IssueModel).where(IssueModel.issue_id == issue.issue_id))
    model = result.scalars().first()
    if model is None:
        model = IssueModel(issue_id=issue.issue_id, project_id=issue.project_id,
                           file_path=issue.location.file_path, line_start=issue.location.line_start,
                           line_end=issue.location.line_end, title=issue.title,
                           category=issue.category.value, severity=issue.severity.value,
                           confidence=issue.confidence.value, description=issue.description)
        db.add(model)

    model.project_id = issue.project_id
    model.session_id = issue.session_id
    model.file_path = issue.location.file_path
    model.line_start = issue.location.line_start
    model.line_end = issue.location.line_end
    model.col_start = issue.location.col_start or 0
    model.col_end = issue.location.col_end or 0
    model.category = issue.category.value
    model.severity = issue.severity.value
    model.confidence = issue.confidence.value
    model.title = issue.title
    model.description = issue.description
    model.root_cause = issue.root_cause
    model.source = issue.source
    model.status = issue.status
    model.evidence = issue.evidence
    await db.commit()
    await db.refresh(model)
    return model


async def resolve_missing_issues(
    db: AsyncSession,
    project_id: str,
    file_path: str,
    session_id: Optional[str],
    active_issue_ids: set[str],
) -> None:
    """Mark previously reported findings resolved when they disappear from a fresh file scan."""
    stmt = select(IssueModel).where(
        IssueModel.project_id == project_id,
        IssueModel.file_path == file_path,
        IssueModel.status == "OPEN",
    )
    stmt = stmt.where(IssueModel.session_id.is_(None) if session_id is None else IssueModel.session_id == session_id)
    result = await db.execute(stmt)
    changed = False
    for previous in result.scalars().all():
        if previous.issue_id not in active_issue_ids:
            previous.status = "RESOLVED"
            changed = True
    if changed:
        await db.commit()


async def get_issues_by_project(db: AsyncSession, project_id: str) -> List[IssueModel]:
    result = await db.execute(select(IssueModel).where(IssueModel.project_id == project_id))
    return list(result.scalars().all())


async def save_fix(db: AsyncSession, fix: FixSuggestion) -> FixModel:
    model = FixModel(
        fix_id=fix.fix_id,
        issue_id=fix.issue_id,
        original_code=fix.original_code,
        replacement_code=fix.replacement_code,
        diff_patch=fix.diff_patch,
        explanation=fix.explanation,
        side_effects=fix.side_effects,
        iteration=fix.iteration
    )
    db.add(model)
    await db.commit()
    await db.refresh(model)
    return model


async def save_validation(db: AsyncSession, val: ValidationResult) -> ValidationModel:
    model = ValidationModel(
        validation_id=val.validation_id,
        fix_id=val.fix_id,
        status=val.status.value,
        tests_generated=val.tests_generated,
        tests_passed=val.tests_passed,
        test_output=val.test_output,
        static_checks_passed=val.static_checks_passed,
        details=val.details
    )
    db.add(model)
    await db.commit()
    await db.refresh(model)
    return model


async def save_feedback(db: AsyncSession, fb: FeedbackRecord) -> FeedbackModel:
    model = FeedbackModel(
        feedback_id=fb.feedback_id,
        issue_id=fb.issue_id,
        fix_id=fb.fix_id,
        action=fb.action.value,
        comments=fb.comments
    )
    db.add(model)
    await db.commit()
    await db.refresh(model)
    return model


from sqlalchemy.orm import selectinload


async def get_feedback_adaptation_rules(db: AsyncSession, project_id: str) -> dict:
    """Bounded adaptation: Aggregate rejected low-confidence patterns to filter developer-rejected noise."""
    stmt = (
        select(FeedbackModel, IssueModel)
        .join(IssueModel, FeedbackModel.issue_id == IssueModel.issue_id)
        .where(IssueModel.project_id == project_id)
    )
    res = await db.execute(stmt)
    records = res.all()

    rejected_titles = set()
    reject_counts: dict = {}

    for fb, issue in records:
        if fb.action in ("REJECT", "REJECTED", "FALSE_POSITIVE", "NOT_USEFUL"):
            reject_counts[issue.title] = reject_counts.get(issue.title, 0) + 1
            if reject_counts[issue.title] >= 2:
                rejected_titles.add(issue.title)

    return {
        "suppressed_titles": list(rejected_titles),
        "total_feedbacks": len(records)
    }


async def get_session_summary(db: AsyncSession, session_id: str) -> Optional[dict]:
    """Retrieve full debugging session summary with issues, fixes, validations, feedback, and outcomes."""
    result = await db.execute(select(SessionModel).where(SessionModel.session_id == session_id))
    session = result.scalars().first()
    if not session:
        return None
    
    issues_stmt = (
        select(IssueModel)
        .where(IssueModel.session_id == session_id)
        .options(
            selectinload(IssueModel.fixes).selectinload(FixModel.validations),
            selectinload(IssueModel.feedback)
        )
    )
    issues_res = await db.execute(issues_stmt)
    issues = issues_res.scalars().all()
    
    return {
        "session_id": session.session_id,
        "project_id": session.project_id,
        "start_time": session.start_time.isoformat() if session.start_time else None,
        "total_issues": len(issues),
        "issues": [
            {
                "issue_id": i.issue_id,
                "title": i.title,
                "category": i.category,
                "severity": i.severity,
                "confidence": i.confidence,
                "status": i.status,
                "proposed_fixes": [
                    {
                        "fix_id": f.fix_id,
                        "explanation": f.explanation,
                        "replacement_code": f.replacement_code,
                        "iteration": f.iteration,
                        "validations": [
                            {
                                "validation_id": v.validation_id,
                                "status": v.status,
                                "tests_passed": v.tests_passed,
                                "tests_generated": v.tests_generated,
                                "details": v.details
                            }
                            for v in (f.validations or [])
                        ]
                    }
                    for f in (i.fixes or [])
                ],
                "feedback": [
                    {
                        "feedback_id": fb.feedback_id,
                        "action": fb.action,
                        "comments": fb.comments
                    }
                    for fb in (i.feedback or [])
                ],
                "final_outcome": i.status
            }
            for i in issues
        ]
    }


async def get_team_insights(db: AsyncSession, project_id: Optional[str] = None) -> dict:
    """Aggregate team-level bug statistics, common categories, and fix rates respecting project boundaries."""
    issues_stmt = select(IssueModel)
    if project_id:
        issues_stmt = issues_stmt.where(IssueModel.project_id == project_id)
    issues_res = await db.execute(issues_stmt)
    all_issues = issues_res.scalars().all()

    if project_id:
        feedback_stmt = (
            select(FeedbackModel)
            .join(IssueModel, FeedbackModel.issue_id == IssueModel.issue_id)
            .where(IssueModel.project_id == project_id)
        )
    else:
        feedback_stmt = select(FeedbackModel)
    feedback_res = await db.execute(feedback_stmt)
    all_feedbacks = feedback_res.scalars().all()

    category_counts: dict = {}
    for issue in all_issues:
        cat = issue.category or "OTHER"
        category_counts[cat] = category_counts.get(cat, 0) + 1

    accepted_fixes = sum(1 for fb in all_feedbacks if fb.action in ("ACCEPT", "ACCEPTED"))
    rejected_fixes = sum(1 for fb in all_feedbacks if fb.action in ("REJECT", "REJECTED"))
    total_feedbacks = len(all_feedbacks)

    acceptance_rate = round((accepted_fixes / total_feedbacks * 100), 1) if total_feedbacks > 0 else 0.0

    return {
        "project_id": project_id,
        "total_bugs_detected": len(all_issues),
        "top_bug_categories": sorted(
            [{"category": k, "count": v} for k, v in category_counts.items()],
            key=lambda x: x["count"],
            reverse=True
        ),
        "fix_acceptance_rate_percent": acceptance_rate,
        "total_fixes_reviewed": total_feedbacks,
        "accepted_fixes": accepted_fixes,
        "rejected_fixes": rejected_fixes
    }
