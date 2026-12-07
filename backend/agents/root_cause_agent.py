"""CodeGuardian AI - Root-Cause Analysis Agent."""
from typing import Dict, Any
from backend.agents.base import BaseAgent
from backend.providers.base import AIProvider
from backend.agents.reply_schemas import RootCauseReply


class RootCauseAgent(BaseAgent):
    def __init__(self, provider: AIProvider):
        super().__init__(provider, "Root-Cause Analysis & Diagnostics Agent")

    async def analyze(
        self,
        issue_title: str,
        issue_description: str,
        code_context: Dict[str, Any],
        runtime_error: str = "",
        stack_trace: str = ""
    ) -> Dict[str, Any]:
        enclosing_block = code_context.get("enclosing_block") or code_context.get("code_snippet", "")
        target_line = code_context.get("target_line", 1)
        enclosing_scope = code_context.get("enclosing_scope", "Global Scope")
        imports = code_context.get("imports", [])
        rule_id = code_context.get("rule_id", "")
        fix_hint = code_context.get("fix_hint", "")
        rule_section = ""
        if rule_id or fix_hint:
            rule_section = (
                f"Custom Rule ID: {rule_id or 'N/A'}\n"
                f"Custom Rule Fix Hint: {fix_hint or 'None'}\n"
            )

        prompt = (
            "Perform a deep diagnostic root-cause analysis for the following issue in source code.\n\n"
            f"Issue Title: {issue_title}\n"
            f"Issue Description: {issue_description}\n"
            f"File: {code_context.get('file_path', 'unknown')}\n"
            f"Target Line: {target_line}\n"
            f"Enclosing Scope: {enclosing_scope}\n"
            f"Active Imports: {', '.join(imports) if imports else 'None'}\n"
            f"{rule_section}\n"
            f"Enclosing Code Block:\n{enclosing_block}\n\n"
            f"Runtime Error (if any): {runtime_error}\n"
            f"Stack Trace (if any): {stack_trace}\n\n"
            "Return JSON matching:\n"
            "{\n"
            '  "root_cause": "Accurate, context-specific technical explanation of why the bug happens in this exact code",\n'
            '  "explanation": "Clear, developer-friendly explanation of the defect and its potential impact",\n'
            '  "category": "LOGIC_ERROR | SECURITY_ISSUE | RUNTIME_ERROR | CODE_QUALITY | BOUNDARY_ERROR | RESOURCE_LEAK",\n'
            '  "severity": "ERROR | WARNING | INFORMATION",\n'
            '  "confidence": "HIGH | MEDIUM | LOW"\n'
            "}"
        )
        return await self.execute(prompt, RootCauseReply)
