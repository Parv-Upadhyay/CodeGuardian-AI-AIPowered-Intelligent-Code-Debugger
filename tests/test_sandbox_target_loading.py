"""Regression tests for runner-side target loading and strict baseline evidence."""
import asyncio
import json
import shutil

import pytest

from backend.agents.orchestrator import DebuggingOrchestrator
from backend.agents.test_agent import TestAgent
from backend.providers.base import AIProvider
from shared.schemas.models import DetectedIssue, IssueLocation
from shared.taxonomy.categories import BugCategory, ConfidenceLevel, SeverityLevel, ValidationStatus


class FixedReplyProvider(AIProvider):
    def __init__(self, original, replacement, test_code):
        self.original = original
        self.replacement = replacement
        self.test_code = test_code

    async def generate_completion(self, system_prompt, user_prompt, temperature=0.2, response_schema=None):
        if "Root-Cause Analysis" in system_prompt:
            return json.dumps({
                "root_cause": "The target has a reproducible defect.",
                "explanation": "A regression assertion should distinguish the patch.",
                "category": "RUNTIME_ERROR", "severity": "ERROR", "confidence": "HIGH",
            })
        if "Regression & Boundary Test Generation Agent" in system_prompt:
            return json.dumps({"test_code": self.test_code, "test_framework": "pytest", "test_type": "REGRESSION"})
        if "Minimal Code Repair" in system_prompt:
            return json.dumps({
                "original_code": self.original,
                "replacement_code": self.replacement,
                "fixed_code": "",
                "diff_patch": "",
                "explanation": "Apply the test fixture's safe replacement.",
                "side_effects": "None",
                "unit_tests": self.test_code,
            })
        raise AssertionError("Unexpected provider request")


def run_repair(filename, source, original, replacement, test_code, line=2):
    issue = DetectedIssue(
        issue_id="fake-loading-test", project_id="fake-loading-test",
        location=IssueLocation(file_path=filename, line_start=line, line_end=line),
        category=BugCategory.RUNTIME_ERROR, severity=SeverityLevel.ERROR,
        confidence=ConfidenceLevel.HIGH, title="Regression target", description="Test the target function.",
    )
    return asyncio.run(DebuggingOrchestrator(FixedReplyProvider(original, replacement, test_code)).execute_repair_loop(issue, source))


def test_python_runner_injects_target_when_generated_test_has_no_import():
    source = "def last(values):\n    return values[len(values)]\n"
    test_code = "def test_last():\n    assert last([1, 2, 3]) == 3\n"
    _, result, _, _ = run_repair("sample.py", source, "    return values[len(values)]", "    return values[-1]", test_code)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE, result.details
    assert "at least two distinct cases" in result.details.lower()


def test_python_runner_preserves_test_authored_imports():
    source = "def answer():\n    return 1\n"
    test_code = "from sample import answer\n\ndef test_answer():\n    assert answer() == 2\n"
    _, result, _, _ = run_repair("sample.py", source, "    return 1", "    return 2", test_code)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE, result.details
    assert "at least two distinct cases" in result.details.lower()


def test_python_harness_name_error_without_target_call_is_not_regression_evidence():
    source = "def answer():\n    return 1\n"
    test_code = "def test_unrelated_name():\n    assert missing_test_name == 2\n"
    _, result, _, _ = run_repair("sample.py", source, "    return 1", "    return 2", test_code)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE
    assert "target" in result.details.lower() or "harness" in result.details.lower()


def test_python_source_name_error_can_be_a_real_reproduced_bug():
    source = "def answer():\n    return missing_source_name\n"
    test_code = "def test_answer():\n    assert answer() == 42\n"
    _, result, _, _ = run_repair("sample.py", source, "    return missing_source_name", "    return 42", test_code)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE, result.details
    assert "at least two distinct cases" in result.details.lower()


def test_python_class_method_is_injected_and_tracked():
    source = "class Counter:\n    def value(self):\n        return 1\n"
    test_code = "def test_value():\n    assert Counter().value() == 2\n"
    _, result, _, _ = run_repair("sample.py", source, "        return 1", "        return 2", test_code, line=3)
    assert result.status in (ValidationStatus.NOT_ENOUGH_EVIDENCE, ValidationStatus.FAILED), result.details


@pytest.mark.parametrize("test_code,error_name", [
    ("def test_broken(:\n    pass\n", "SyntaxError"),
    ("import missing_test_helper\n\ndef test_value():\n    assert answer() == 2\n", "ModuleNotFoundError"),
])
def test_python_collection_errors_are_not_bug_evidence(test_code, error_name):
    source = "def answer():\n    return 1\n"
    _, result, _, _ = run_repair("sample.py", source, "    return 1", "    return 2", test_code)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE
    assert error_name in result.details


def test_wrong_python_fix_stays_unverified_after_target_is_loaded():
    source = "def last(values):\n    return values[len(values)]\n"
    test_code = "def test_last():\n    assert last([1, 2, 3]) == 3\n"
    _, result, _, _ = run_repair("sample.py", source, "    return values[len(values)]", "    return values[0]", test_code)
    assert result.status == ValidationStatus.FAILED
    assert "assert" in (result.test_output or "").lower()


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed for JavaScript sandbox validation")
@pytest.mark.parametrize("source,filename", [
    ("function last(values) { return values[values.length]; }\nmodule.exports = { last };\n", "sample.js"),
    ("function last(values) { return values[values.length]; }\n", "sample.js"),
    ("export function last(values) { return values[values.length]; }\n", "sample.mjs"),
    ("function last(values) { return values[values.length]; }\n", "sample.mjs"),
])
def test_javascript_runner_loads_commonjs_esm_and_no_export_targets(source, filename):
    test_code = "const test = require('node:test');\nconst assert = require('node:assert/strict');\ntest('last target', () => assert.equal(last([1, 2, 3]), 3));\n"
    _, result, _, _ = run_repair(filename, source, "return values[values.length];", "return values[values.length - 1];", test_code)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE, result.details
    assert "at least two distinct cases" in result.details.lower()


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed for JavaScript sandbox validation")
def test_javascript_preserves_test_authored_commonjs_import():
    source = "function answer() { return 1; }\nmodule.exports = { answer };\n"
    test_code = "const test=require('node:test'); const assert=require('node:assert/strict'); const {answer}=require('./sample.js'); test('answer',()=>assert.equal(answer(),2));\n"
    _, result, _, _ = run_repair("sample.js", source, "return 1;", "return 2;", test_code, line=1)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE, result.details
    assert "at least two distinct cases" in result.details.lower()


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed for JavaScript sandbox validation")
def test_javascript_preserves_test_authored_esm_import():
    source = "export function answer() { return 1; }\n"
    test_code = "import test from 'node:test'; import assert from 'node:assert/strict'; import { answer } from './sample.mjs'; test('answer',()=>assert.equal(answer(),2));\n"
    _, result, _, _ = run_repair("sample.mjs", source, "return 1;", "return 2;", test_code, line=1)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE, result.details
    assert "at least two distinct cases" in result.details.lower()


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed for JavaScript sandbox validation")
def test_javascript_class_method_is_loaded_and_tracked():
    source = "class Counter { value() { return 1; } }\nmodule.exports = { Counter };\n"
    test_code = "const test=require('node:test'); const assert=require('node:assert/strict'); test('class method',()=>assert.equal(new Counter().value(),2));\n"
    _, result, _, _ = run_repair("sample.js", source, "return 1;", "return 2;", test_code, line=1)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE, result.details
    assert "at least two distinct cases" in result.details.lower()


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed for JavaScript sandbox validation")
def test_javascript_source_reference_error_can_be_a_real_reproduced_bug():
    source = "function answer() { return missingSourceName; }\n"
    test_code = "const test=require('node:test'); const assert=require('node:assert/strict'); test('source error',()=>assert.equal(answer(),42));\n"
    _, result, _, _ = run_repair("sample.js", source, "return missingSourceName;", "return 42;", test_code, line=1)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE, result.details
    assert "at least two distinct cases" in result.details.lower()


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed for JavaScript sandbox validation")
def test_javascript_harness_reference_error_without_target_call_is_not_evidence():
    source = "function answer() { return 1; }\n"
    test_code = "const test=require('node:test'); test('unrelated name',()=>assert.equal(missingTestName,2));\n"
    _, result, _, _ = run_repair("sample.js", source, "return 1;", "return 2;", test_code, line=1)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE
    assert "target" in result.details.lower() or "harness" in result.details.lower()


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is needed for JavaScript sandbox validation")
def test_javascript_test_syntax_error_is_not_bug_evidence():
    source = "function answer() { return 1; }\n"
    test_code = "const test=require('node:test'); test('broken',()=>{\n"
    _, result, _, _ = run_repair("sample.js", source, "return 1;", "return 2;", test_code, line=1)
    assert result.status == ValidationStatus.NOT_ENOUGH_EVIDENCE
    assert "SyntaxError" in result.details


def test_test_agent_prompt_describes_runner_loading_and_preserves_test_imports():
    class PromptProvider(AIProvider):
        prompt = ""
        async def generate_completion(self, system_prompt, user_prompt, temperature=0.2, response_schema=None):
            self.prompt = user_prompt
            return json.dumps({"test_code":"def test_call(): pass", "test_framework":"pytest", "test_type":"REGRESSION"})

    provider = PromptProvider()
    context = {"enclosing_block":"def answer(): return 1", "file_path":"sample.py", "language_id":"python"}
    rejection = "Preservation tests missing: add two separate cases that pass on both copies."
    asyncio.run(TestAgent(provider).generate_test("Regression", context, {"replacement_code":"return 2"}, validation_feedback=rejection))
    assert "runner loads the copied target source" in provider.prompt
    assert "Test-owned imports" in provider.prompt
    assert "Call the target function or class method" in provider.prompt
    assert "one behavior per separately named test case" in provider.prompt
    assert "previous validation feedback" in provider.prompt
    assert rejection in provider.prompt
