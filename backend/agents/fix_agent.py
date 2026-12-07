"""CodeGuardian AI - Minimal Fix & Code Patch Synthesis Agent."""
import json
from typing import Dict, Any
from backend.agents.base import BaseAgent
from backend.providers.base import AIProvider
from backend.agents.reply_schemas import FixReply
from pathlib import PurePath


class FixAgent(BaseAgent):
    def __init__(self, provider: AIProvider):
        super().__init__(provider, "Minimal Code Repair & Patch Synthesis Agent")

    async def generate_fix(
        self,
        issue_title: str,
        root_cause: str,
        code_context: Dict[str, Any],
        validation_feedback: str = ""
    ) -> Dict[str, Any]:
        enclosing_block = code_context.get("enclosing_block") or code_context.get("code_snippet", "")
        target_line = code_context.get("target_line", 1)
        enclosing_scope = code_context.get("enclosing_scope", "Global Scope")
        imports = code_context.get("imports", [])
        rule_id = code_context.get("rule_id", "")
        fix_hint = code_context.get("fix_hint", "")
        suggested_rewrite = code_context.get("suggested_rewrite")
        language_id = code_context.get("language_id", "unknown")
        file_name = PurePath(code_context.get("file_path", "source.txt")).name
        target_line_text = code_context.get("target_line_text", "")
        structured_guidance = code_context.get("fix_guidance") or {}

        rule_guidance = ""
        if rule_id or fix_hint:
            rule_guidance += (
                f"Custom Rule ID: {rule_id or 'N/A'}\n"
                f"Custom Rule Fix Hint: {fix_hint or 'Follow best practices for this rule.'}\n"
            )
        if isinstance(suggested_rewrite, dict) and suggested_rewrite.get("replacement_code") is not None:
            rule_guidance += (
                f"Suggested Rewrite Original: {suggested_rewrite.get('original_code', '')}\n"
                f"Suggested Rewrite Replacement: {suggested_rewrite.get('replacement_code', '')}\n"
            )
        if rule_guidance:
            rule_guidance += "\n"

        prompt = (
            "You are CodeGuardian's Automated Code Repair Specialist.\n"
            "Synthesize a safe, minimal, targeted fix for the following issue.\n"
            "Preserve formatting, variable names, and existing behavior while eliminating the bug.\n\n"
            f"Issue Title: {issue_title}\n"
            f"Root Cause: {root_cause}\n"
            f"File: {code_context.get('file_path', 'unknown')}\n"
            f"Language: {language_id} (use this language's syntax; do not translate the code)\n"
            f"Target Line: {target_line}\n"
            f"Target Line Text: {target_line_text}\n"
            f"Fix Guidance Summary: {structured_guidance.get('summary', '')}\n"
            f"Fix Strategy: {structured_guidance.get('strategy', '')}\n"
            f"Example Fix Direction: {structured_guidance.get('example_fix') or 'No safe example is known; explain missing context rather than guessing.'}\n"
            f"Do Not Change: {structured_guidance.get('do_not_change', 'Preserve unrelated behavior and interfaces.')}\n"
            f"Enclosing Scope: {enclosing_scope}\n"
            f"Active Imports: {', '.join(imports) if imports else 'None'}\n\n"
            f"{rule_guidance}"
            f"Enclosing Code Block to Repair:\n{enclosing_block}\n\n"
            f"Previous Validation Feedback (if any):\n{validation_feedback or 'None (first attempt)'}\n\n"
            "Requirements for Output:\n"
            "1. 'original_code': Exact, unique contiguous source lines to replace, copied verbatim from the context.\n"
            "2. 'replacement_code': The clean, corrected replacement lines with exact indentation.\n"
            "3. 'fixed_code': The complete updated enclosing function/block; never return the whole file unless the context is the whole file.\n"
            f"4. 'diff_patch': A unified diff representation using --- {file_name} and +++ {file_name} as filenames.\n"
            "5. 'explanation': Plain English explanation of why the fix works and why it is safe.\n"
            "6. 'side_effects': Any downstream effects, or 'None'.\n"
            "7. 'unit_tests': Executable tests in the target language and indicated framework. They must fail on the original code and pass on the replacement. If a sound test cannot be written, return an empty string and explain why.\n\n"
            "Return JSON matching:\n"
            "{\n"
            '  "original_code": "exact lines to replace",\n'
            '  "replacement_code": "new replacement lines",\n'
            '  "fixed_code": "full corrected enclosing function/block",\n'
            f'  "diff_patch": "--- {file_name}\\n+++ {file_name}\\n@@ ... @@\\n-old\\n+new",\n'
            '  "explanation": "clear reasoning for the patch",\n'
            '  "side_effects": "potential consequences or None",\n'
            f'  "unit_tests": {json.dumps(self._test_example(language_id))}\n'
            "}"
        )
        return await self.execute(prompt, FixReply)

    @staticmethod
    def _test_example(language_id: str) -> str:
        examples = {
            "python": "def test_normal(): assert actual == expected",
            "javascript": "const test = require('node:test'); test('normal', () => { if (actual !== expected) throw new Error('failed'); });",
            "javascriptreact": "const test = require('node:test'); test('normal', () => { if (actual !== expected) throw new Error('failed'); });",
            "typescript": "import test from 'node:test'; test('normal', () => { if (actual !== expected) throw new Error('failed'); });",
            "typescriptreact": "import test from 'node:test'; test('normal', () => { if (actual !== expected) throw new Error('failed'); });",
            "java": "class RegressionTest { public static void main(String[] args) { assert actual == expected; } }",
            "c": "#include <assert.h>\\nint main(void) { assert(actual == expected); }",
            "cpp": "#include <cassert>\\nint main() { assert(actual == expected); }",
            "go": "func TestNormal(t *testing.T) { if actual != expected { t.Fatal(\"failed\") } }",
            "rust": "#[test] fn normal() { assert_eq!(actual, expected); }",
            "csharp": "static void Main() { if (actual != expected) throw new Exception(\"failed\"); }",
        }
        return examples.get(language_id, "Use the source language's standard test syntax and an executable assertion.")
