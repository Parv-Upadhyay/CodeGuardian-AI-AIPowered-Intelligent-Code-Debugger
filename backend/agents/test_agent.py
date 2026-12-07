"""CodeGuardian AI - Regression & Unit Test Generation Agent."""
from typing import Dict, Any
from backend.agents.base import BaseAgent
from backend.providers.base import AIProvider
from backend.agents.reply_schemas import TestReply


class TestAgent(BaseAgent):
    __test__ = False

    def __init__(self, provider: AIProvider):
        super().__init__(provider, "Regression & Boundary Test Generation Agent")

    async def generate_test(
        self,
        issue_title: str,
        code_context: Dict[str, Any],
        fix_suggestion: Dict[str, Any],
        validation_feedback: str = ""
    ) -> Dict[str, Any]:
        enclosing_block = code_context.get("enclosing_block") or code_context.get("code_snippet", "")
        surrounding = code_context.get("surrounding_code", "")
        function_name = code_context.get("function_name", "")
        file_path = code_context.get("file_path", "source_module.py")
        language_id = code_context.get("language_id", "python")
        framework = code_context.get("test_framework", "pytest")
        runner_notes = {
            "rustc --test": "Place #[test] functions in this harness; import the source module by path when testing a separate source file.",
            "C# standalone Main with assertions": "Provide a standalone Main method and use Debug.Assert(...) or throw new Exception(...) on a failed condition; no external test packages are available in the sandbox.",
        }.get(framework, "")
        mod_name = file_path.replace("\\", "/").split("/")[-1].rsplit(".", 1)[0]
        guidance = code_context.get("fix_guidance") or {}

        feedback_section = f"\nPrevious Failure Feedback:\n{validation_feedback[:600]}\n" if validation_feedback else ""
        extra_context = f"\nSurrounding Context:\n{surrounding[:1200]}\n" if surrounding else ""

        prompt = (
            "You are CodeGuardian's Regression Test Engineer.\n"
            f"Generate executable tests for language '{language_id}' using framework '{framework}'.\n"
            f"Runner constraints: {runner_notes or 'Use only the standard runtime and produce at least one executable assertion.'}\n"
            "Use the language's correct syntax and assertion API; do not generate Python unless the source is Python.\n"
            "The sandbox test runner loads the copied target source for both the original and patched run.\n"
            "For Python, public target functions and classes are injected into the test module unless the test defines or imports that name.\n"
            "For JavaScript, CommonJS exports, ES module bindings, and top-level declarations in files without exports are loaded into the test runtime.\n"
            "Do not duplicate an import of the target just to make its symbols visible. Test-owned imports such as pytest, node:test, assert, or test helpers are allowed and must be preserved.\n"
            "If you write an explicit import of the target, use the provided module filename and do not shadow the imported symbol.\n"
            "Call the target function or class method in the assertion; a test that fails before reaching target code is not regression evidence.\n"
            "Generate self-contained tests with one behavior per separately named test case; do not bundle normal, boundary, and regression assertions into one test, because the validator compares each case before and after the patch.\n"
            "If previous validation feedback names missing or invalid evidence, replace the rejected tests with focused cases that address that exact reason. Do not repeat a case that failed because its expected result contradicts the supplied code contract.\n"
            "Generate self-contained tests as distinct test cases that:\n"
            "1. Include a regression case that fails with a meaningful assertion on the unpatched code and passes on the patch.\n"
            "2. Include at least two separate preservation cases that pass on the unpatched code: one ordinary valid-input behavior and one boundary behavior. These must call the target and assert its existing expected result.\n"
            "3. Cover behavior implied by the provided code and issue context. If the expected behavior or whether the reported condition is actually a defect cannot be inferred, return an empty test_code instead of inventing a contract.\n"
            "4. Syntax errors, missing dependencies, and test discovery failures are not regression evidence. Only import or call symbols that exist in the provided code.\n\n"
            f"File: {file_path}\n"
            f"Module to Test: {mod_name}\n"
            f"Target Function: {function_name or 'Function under test'}\n"
            f"Target Line: {code_context.get('target_line', '')}: {code_context.get('target_line_text', '')}\n"
            f"Relevant Imports: {', '.join(code_context.get('imports', [])) or 'None'}\n"
            f"Issue Title: {issue_title}\n"
            f"Fix strategy to validate: {guidance.get('strategy', '')}\n"
            f"Enclosing Code:\n{enclosing_block}\n"
            f"{extra_context}"
            f"Proposed Replacement:\n{fix_suggestion.get('replacement_code')}\n"
            f"{feedback_section}\n"
            "Return JSON matching:\n"
            "{\n"
            '  "test_code": "<executable test code in the requested language>",\n'
            '  "test_framework": "' + framework + '",\n'
            '  "test_type": "REGRESSION"\n'
            "}"
        )
        return await self.execute(prompt, TestReply)
