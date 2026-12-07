"""Pydantic contracts for untrusted agent output."""
from typing import List
from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr


class AgentReply(BaseModel):
    model_config = ConfigDict(extra="ignore")


class RootCauseReply(AgentReply):
    root_cause: StrictStr
    explanation: StrictStr
    category: StrictStr
    severity: StrictStr
    confidence: StrictStr


class FixReply(AgentReply):
    original_code: StrictStr = ""
    replacement_code: StrictStr = ""
    fixed_code: StrictStr = ""
    diff_patch: StrictStr = ""
    explanation: StrictStr
    side_effects: StrictStr = "None"
    unit_tests: StrictStr = ""


class TestReply(AgentReply):
    test_code: StrictStr
    test_framework: StrictStr
    test_type: StrictStr


class SemanticIssueReply(AgentReply):
    relative_line: StrictInt
    title: StrictStr
    description: StrictStr
    root_cause: StrictStr
    category: StrictStr
    severity: StrictStr
    confidence: StrictStr


class SemanticScanReply(AgentReply):
    issues: List[SemanticIssueReply]


class PedagogicalReply(AgentReply):
    concept_title: StrictStr
    analogy: StrictStr | None = None
    friendly_explanation: StrictStr
    scaffolded_hints: List[StrictStr]
    try_it_yourself: StrictStr | None = None
    guided_snippet: StrictStr | None = None
    key_takeaway: StrictStr | None = None
    reveal_solution_warning: StrictStr | None = None
