"""CodeGuardian AI - Data Contracts & Schemas."""
from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, model_validator
from shared.taxonomy.categories import BugCategory, SeverityLevel, ConfidenceLevel, ValidationStatus, FeedbackAction


class AnalysisMode(str, Enum):
    LEARNING = "learning"
    TECHNICAL = "technical"


class LearningDifficulty(str, Enum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class IssueLocation(BaseModel):
    file_path: str
    line_start: int
    line_end: int
    col_start: Optional[int] = 0
    col_end: Optional[int] = 0


class FixGuidance(BaseModel):
    summary: str
    strategy: str
    example_fix: Optional[str] = None
    do_not_change: str = "Preserve the public API and behavior unrelated to this finding."


class DetectedIssue(BaseModel):
    issue_id: str
    project_id: str
    session_id: Optional[str] = None
    location: IssueLocation
    category: BugCategory
    severity: SeverityLevel
    confidence: ConfidenceLevel
    title: str
    description: str
    root_cause: Optional[str] = None
    source: str = "AST"  # AST, LINTER, RUNTIME, AI_AGENT, CUSTOM_RULE
    status: str = "OPEN"
    evidence: Optional[str] = None
    rule_id: Optional[str] = None
    fix_hint: Optional[str] = None
    fix_guidance: Optional[FixGuidance] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @model_validator(mode="after")
    def ensure_fix_guidance(self):
        if self.fix_guidance is None:
            hint = self.fix_hint or self.root_cause or self.description
            lower_title = self.title.lower()
            examples = (
                "Use an exclusive upper bound (for example, i < collection.length)."
                if "off-by-one" in lower_title or "boundary" in lower_title else
                "Use a parameterized query and pass input values separately."
                if "sql" in lower_title or "injection" in lower_title else
                "Check the divisor is nonzero before division."
                if "division by zero" in lower_title else
                "Open the resource with a context manager so it closes on every exit path."
                if "unclosed file" in lower_title or "resource" in lower_title else
                "No safe code snippet can be derived without the surrounding contract; follow the strategy and add a regression test."
            )
            self.fix_guidance = FixGuidance(
                summary=f"Review: {self.title}",
                strategy=hint,
                example_fix=examples,
                do_not_change="Keep unrelated behavior, interfaces, and data formats unchanged. If a safe patch cannot be inferred, explain the missing context instead of guessing."
            )
        return self


class FixSuggestion(BaseModel):
    fix_id: str
    issue_id: str
    original_code: str
    replacement_code: str
    diff_patch: str
    explanation: str
    side_effects: Optional[str] = None
    iteration: int = 1
    fixed_code: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class GeneratedTest(BaseModel):
    test_id: str
    issue_id: str
    test_file_path: str
    test_code: str
    test_framework: str  # pytest, jest, unittest
    test_type: str = "REGRESSION"  # REGRESSION, BOUNDARY, EDGE_CASE


class ValidationResult(BaseModel):
    validation_id: str
    fix_id: str
    status: ValidationStatus
    tests_generated: int = 0
    tests_passed: int = 0
    test_output: Optional[str] = None
    static_checks_passed: bool = False
    details: Optional[str] = None
    validated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class LearningGuidance(BaseModel):
    mode: str = "learning"
    difficulty: str = "easy"  # easy | medium | hard
    concept_title: str
    analogy: Optional[str] = None
    friendly_explanation: str
    scaffolded_hints: List[str] = []
    try_it_yourself: Optional[str] = None
    guided_snippet: Optional[str] = None
    key_takeaway: Optional[str] = None
    reveal_solution_warning: Optional[str] = None


class FeedbackRecord(BaseModel):
    feedback_id: str
    issue_id: str
    fix_id: Optional[str] = None
    action: FeedbackAction
    comments: Optional[str] = None
    submitted_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AnalysisRequest(BaseModel):
    project_id: str
    file_path: str
    code: str
    session_id: Optional[str] = None
    language_id: Optional[str] = None
    cursor_line: Optional[int] = None
    cursor_col: Optional[int] = None
    runtime_error: Optional[str] = None
    stack_trace: Optional[str] = None
    mode: Optional[str] = "technical"
    learning_difficulty: Optional[str] = "easy"
    deep_scan: Optional[bool] = False


class AnalysisResponse(BaseModel):
    issues: List[DetectedIssue]
    total_issues: int
    analysis_duration_ms: float
    mode: Optional[str] = "technical"
    provider_used: Optional[str] = None
    model_used: Optional[str] = None
    deep_scan_status: str = "skipped"
    deep_scan_reason: Optional[str] = None
    backend_version: Optional[str] = None


class FixRequest(BaseModel):
    project_id: str
    issue_id: str
    file_path: str
    code: str
    language_id: Optional[str] = None
    mode: Optional[str] = "technical"
    learning_difficulty: Optional[str] = "easy"
    deep_scan: Optional[bool] = False


class FixAndValidateResponse(BaseModel):
    fix: FixSuggestion
    validation: ValidationResult
    tests: List[GeneratedTest]
    learning_guidance: Optional[LearningGuidance] = None
    root_cause: Optional[str] = None
    category: Optional[str] = None
    fixed_code: Optional[str] = None
    unit_tests: Optional[str] = None
    provider_used: Optional[str] = None
    model_used: Optional[str] = None


class CompletionRequest(BaseModel):
    project_id: str = "default-project"
    file_path: str
    prefix_code: str
    suffix_code: Optional[str] = ""
    line: int
    character: int
    language: str = "python"


class CompletionResponse(BaseModel):
    completion: str
    confidence: float = 0.9

