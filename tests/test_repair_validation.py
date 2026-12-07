from pathlib import Path
import asyncio
from types import SimpleNamespace

import pytest

from backend.context.collector import ContextEngine
from backend.validation.patcher import CodePatcher
from backend.validation.test_runner import TestRunner
from backend.agents.orchestrator import DebuggingOrchestrator
from backend.api.v1.fixes import ApplyFixPayload, apply_fix, generate_and_validate_fix
from fastapi import HTTPException
from shared.taxonomy.categories import ValidationStatus


@pytest.mark.parametrize(
    "language,filename,source",
    [
        ("python", "sample.py", "def calculate(x):\n    return x / 0\n"),
        ("javascript", "sample.js", "function calculate(x) {\n  return x / 0;\n}\n"),
        ("typescript", "sample.ts", "function calculate(x: number) {\n  return x / 0;\n}\n"),
        ("javascriptreact", "sample.jsx", "function calculate(x) {\n  return <div>{x}</div>;\n}\n"),
        ("typescriptreact", "sample.tsx", "function calculate(x: number) {\n  return <div>{x}</div>;\n}\n"),
        ("java", "Sample.java", "class Sample {\n  int calculate(int x) { return x / 0; }\n}\n"),
        ("c", "sample.c", "int calculate(int x) {\n  return x / 0;\n}\n"),
        ("cpp", "sample.cpp", "int calculate(int x) {\n  return x / 0;\n}\n"),
        ("go", "sample.go", "package sample\nfunc calculate(x int) int {\n  return x / 0\n}\n"),
        ("rust", "sample.rs", "fn calculate(x: i32) -> i32 {\n  x / 0\n}\n"),
        ("csharp", "Sample.cs", "class Sample { int Calculate(int x) { return x / 0; } }\n"),
    ],
)
def test_context_preserves_supported_language(language, filename, source):
    context = ContextEngine.extract_context(source, filename, 2, language_id=language)
    assert context["language_id"] == language
    assert context["target_line_text"].strip()
    assert context["enclosing_block"]


def test_patch_refuses_repeated_original_snippet():
    source = "value = 1\nvalue = 1\n"
    ok, updated, error = CodePatcher.apply_replacement(source, "value = 1", "value = 2")
    assert not ok
    assert updated == source
    assert "multiple source locations" in error


def test_pytest_summary_is_counted(monkeypatch):
    monkeypatch.setattr(
        "backend.validation.test_runner.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="2 passed in 0.01s", stderr=""),
    )
    result = TestRunner.run_pytest(Path("."), "test_sample.py")
    assert result["status"] == ValidationStatus.VERIFIED
    assert result["tests_passed"] == 2


def test_pytest_runner_retains_each_named_test_outcome(monkeypatch):
    monkeypatch.setattr("backend.validation.test_runner.shutil.which", lambda _: "python")
    monkeypatch.setattr(
        "backend.validation.test_runner.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=1,
            stdout="test_sample.py::test_bug FAILED [ 33%]\ntest_sample.py::test_normal PASSED [ 66%]\ntest_sample.py::test_edge PASSED [100%]",
            stderr="",
        ),
    )
    result = TestRunner.run_pytest(Path("."), "test_sample.py")
    assert result["per_test"] == [
        {"name": "test_sample.py::test_bug", "passed": False},
        {"name": "test_sample.py::test_normal", "passed": True},
        {"name": "test_sample.py::test_edge", "passed": True},
    ]


def test_node_success_without_tests_is_not_verified(monkeypatch):
    monkeypatch.setattr("backend.validation.test_runner.shutil.which", lambda _: "node")
    monkeypatch.setattr(
        "backend.validation.test_runner.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="# tests 0\n# pass 0\n# fail 0", stderr=""),
    )
    result = TestRunner.run_node_test(Path("."), "empty.test.js")
    assert result["status"] == ValidationStatus.NOT_ENOUGH_EVIDENCE
    assert result["tests_collected"] == 0


def test_node_tap_summary_counts_tests(monkeypatch):
    monkeypatch.setattr("backend.validation.test_runner.shutil.which", lambda _: "node")
    monkeypatch.setattr(
        "backend.validation.test_runner.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="# tests 2\n# pass 2\n# fail 0", stderr=""),
    )
    result = TestRunner.run_node_test(Path("."), "sample.test.js")
    assert result["status"] == ValidationStatus.VERIFIED
    assert result["tests_passed"] == 2


def test_validation_requires_two_baseline_passing_preservation_cases():
    baseline = {"preservation_cases_passed_both": 2}
    assert DebuggingOrchestrator._has_preservation_evidence(baseline)
    baseline["preservation_cases_passed_both"] = 1
    assert not DebuggingOrchestrator._has_preservation_evidence(baseline)


def test_validation_explains_missing_preservation_evidence():
    result = {"preservation_cases_passed_both": 1, "tests_passed": 1, "tests_failed": 1, "tests_collected": 2}
    reason = DebuggingOrchestrator._preservation_evidence_error(result)
    assert reason == "Generated tests must include at least two distinct cases that pass on the original code, covering ordinary and boundary behavior; found 1."


def test_mixed_original_results_keep_regression_and_preservation_evidence_separate():
    original = {
        "per_test": [
            {"name": "regression", "passed": False, "target_reached": True},
            {"name": "ordinary", "passed": True, "target_reached": True},
            {"name": "boundary", "passed": True, "target_reached": True},
        ]
    }
    patched = {
        "passed": True,
        "per_test": [
            {"name": "regression", "passed": True, "target_reached": True},
            {"name": "ordinary", "passed": True, "target_reached": True},
            {"name": "boundary", "passed": True, "target_reached": True},
        ]
    }
    evidence = DebuggingOrchestrator._compare_test_outcomes(original, patched)
    assert evidence["regression_passed_after_fix"] is True
    assert evidence["preservation_cases_passed_both"] == 2
    assert evidence["suite_passed_after_fix"] is True


def test_a_test_that_fails_after_patch_is_not_preservation_evidence():
    evidence = DebuggingOrchestrator._compare_test_outcomes(
        {"per_test": [{"name": "normal", "passed": True, "target_reached": True}]},
        {"passed": False, "per_test": [{"name": "normal", "passed": False, "target_reached": True}]},
    )
    assert evidence["preservation_cases_passed_both"] == 0
    assert evidence["suite_passed_after_fix"] is False


@pytest.mark.parametrize("language", ["python", "javascript", "typescript", "javascriptreact", "typescriptreact", "java", "c", "cpp", "go", "rust", "csharp"])
def test_runner_dispatches_all_supported_languages(monkeypatch, language):
    called = []

    def runner(*args):
        called.append(args)
        return {"status": ValidationStatus.NOT_ENOUGH_EVIDENCE}

    monkeypatch.setattr(TestRunner, "run_pytest", runner)
    monkeypatch.setattr(TestRunner, "run_node_test", runner)
    monkeypatch.setattr(TestRunner, "run_java_test", runner)
    monkeypatch.setattr(TestRunner, "run_c_test", runner)
    monkeypatch.setattr(TestRunner, "run_cpp_test", runner)
    monkeypatch.setattr(TestRunner, "run_go_test", runner)
    monkeypatch.setattr(TestRunner, "run_rust_test", runner)
    monkeypatch.setattr(TestRunner, "run_csharp_test", runner)
    TestRunner.run_tests(Path("."), "test-file", language, "source-file")
    assert called, f"No runner dispatched for {language}"

@pytest.mark.parametrize(
    "source,original,replacement,expected",
    [
        ("if ready:\r\n    first()\r\n    second()\r\n", "first()\nsecond()", "first()\nthird()", "if ready:\r\n    first()\r\n    third()\r\n"),
        ("if ready:\n    run()\n", "  run()", "  stop()", "if ready:\n    stop()\n"),
        ("if ready:\n\tfirst()\n\tsecond()\n", "first()\nsecond()", "first()\nthird()", "if ready:\n\tfirst()\n\tthird()\n"),
    ],
)
def test_patch_preserves_newlines_and_target_indentation(source, original, replacement, expected):
    ok, updated, error = CodePatcher.apply_replacement(source, original, replacement)
    assert ok, error
    assert updated == expected


def test_patch_refuses_repeated_indentation_insensitive_snippet():
    source = "if first:\n    run()\nif second:\n    run()\n"
    ok, updated, error = CodePatcher.apply_replacement(source, "run()", "stop()")
    assert not ok
    assert updated == source
    assert "multiple source locations" in error


def test_fixed_code_without_enclosing_block_is_rejected():
    source = "value = 1\n"
    ok, updated, error = CodePatcher.apply_patch_or_fixed(source, "", "", fixed_code="value = 2\n")
    assert not ok
    assert updated == source


def test_unknown_issue_id_is_rejected_without_selecting_another_issue():
    class EmptyResult:
        class Scalars:
            @staticmethod
            def first():
                return None

        @staticmethod
        def scalars():
            return EmptyResult.Scalars()

    class EmptyDb:
        async def execute(self, _query):
            return EmptyResult()

    payload = SimpleNamespace(issue_id="unknown", project_id="p", file_path="a.py", code="x = 1")
    with pytest.raises(HTTPException) as raised:
        asyncio.run(generate_and_validate_fix(payload, EmptyDb()))
    assert raised.value.status_code == 404


def test_apply_endpoint_rejects_path_outside_registered_workspace():
    workspace_file = Path(__file__).resolve()
    outside_file = workspace_file.parent / "unregistered-target.py"

    class Result:
        class Scalars:
            @staticmethod
            def first():
                return SimpleNamespace(root_path=str(workspace_file))

        @staticmethod
        def scalars():
            return Result.Scalars()

    class Db:
        async def execute(self, _query):
            return Result()

    payload = ApplyFixPayload(
        project_id="p", issue_id="i", file_path=str(outside_file), code="value = 1\n",
        original_code="value = 1", replacement_code="value = 2",
    )
    with pytest.raises(HTTPException) as raised:
        asyncio.run(apply_fix(payload, Db()))
    assert raised.value.status_code == 403
