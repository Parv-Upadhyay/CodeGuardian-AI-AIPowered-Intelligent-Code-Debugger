"""CodeGuardian AI - Multi-Agent Debugging Orchestrator Loop.
Implements: Observe -> Reason -> Fix -> Test -> Validate -> Learn.
Enforces max iteration bounds and never marks unverified fixes as fixed.
"""
import uuid
from typing import Dict, Any, Tuple, Optional
from shared.schemas.models import (
    DetectedIssue, FixSuggestion, GeneratedTest, ValidationResult, LearningGuidance
)
from shared.taxonomy.categories import ValidationStatus
from backend.core.config import settings
from backend.providers.base import AIProvider
from backend.agents.root_cause_agent import RootCauseAgent
from backend.agents.fix_agent import FixAgent
from backend.agents.test_agent import TestAgent
from backend.agents.pedagogical_agent import PedagogicalAgent
from backend.context.collector import ContextEngine
from backend.validation.sandbox import SandboxEnvironment
from backend.validation.patcher import CodePatcher
from backend.validation.test_runner import TestRunner


class DebuggingOrchestrator:
    def __init__(self, provider: AIProvider):
        self.provider = provider
        self.root_cause_agent = RootCauseAgent(provider)
        self.fix_agent = FixAgent(provider)
        self.test_agent = TestAgent(provider)
        self.pedagogical_agent = PedagogicalAgent(provider)

    @staticmethod
    def _demonstrates_regression_failure(run_result: Dict[str, Any]) -> bool:
        """Only treat executed assertions as baseline evidence; compiler/setup errors do not count."""
        if run_result.get("target_telemetry_supported") and not run_result.get("failing_tests_reached_target"):
            return False
        output = str(run_result.get("output", "")).lower()
        explicit_test_failure = any(marker in output for marker in (
            "assertionerror", "err_assertion", "assertion failed", "did not match the regular expression",
            "✖ ", "× ", "not ok ",
        ))
        if run_result.get("status") != ValidationStatus.FAILED or run_result.get("tests_failed", 0) <= 0:
            # Some runtimes return an empty/unsupported test summary even though
            # their captured assertion output is definitive (notably Node TAP
            # format changes). Accept explicit assertion failures only.
            if not explicit_test_failure:
                return False
        if any(marker in output for marker in (
            "compilation error", "compilation failed", "error during collection",
            "cannot find module", "module not found", "no module named", "could not find or load main class",
        )) and not explicit_test_failure:
            return False
        # A nonzero count is only produced when a runner observed a failed test
        # (Node additionally reports process-level failures as one failed case).
        # Reject known collection/compile failures above, but accept runtime
        # exceptions such as ENOENT when the test expected a specific safe error.
        return True

    @staticmethod
    def _has_preservation_evidence(run_result: Dict[str, Any]) -> bool:
        """Require at least two separately identified cases that pass before and after a fix."""
        return int(run_result.get("preservation_cases_passed_both", 0) or 0) >= 2

    @staticmethod
    def _compare_test_outcomes(original: Dict[str, Any], patched: Dict[str, Any]) -> Dict[str, Any]:
        """Compare named cases so mixed baseline results are never collapsed to one status."""
        before = {row.get("name"): row for row in original.get("per_test", []) if row.get("name")}
        after = {row.get("name"): row for row in patched.get("per_test", []) if row.get("name")}
        shared = before.keys() & after.keys()
        regression = any(
            not before[name].get("passed") and after[name].get("passed")
            and before[name].get("target_reached", True) and after[name].get("target_reached", True)
            for name in shared
        )
        preservation = sum(
            bool(before[name].get("passed")) and bool(after[name].get("passed"))
            and before[name].get("target_reached", True) and after[name].get("target_reached", True)
            for name in shared
        )
        return {
            "regression_passed_after_fix": regression,
            "preservation_cases_passed_both": preservation,
            "suite_passed_after_fix": patched.get("passed", True) and bool(after)
            and all(row.get("passed") for row in patched.get("per_test", [])),
            "matched_cases": len(shared),
        }

    @staticmethod
    def _preservation_evidence_error(run_result: Dict[str, Any]) -> str:
        count = int(run_result.get("preservation_cases_passed_both", run_result.get("tests_passed", 0)) or 0)
        return (
            "Generated tests must include at least two distinct cases that pass on the original code, "
            f"covering ordinary and boundary behavior; found {count}."
        )

    async def execute_repair_loop(
        self,
        issue: DetectedIssue,
        source_code: str,
        mode: str = "technical",
        learning_difficulty: str = "easy"
    ) -> Tuple[FixSuggestion, ValidationResult, list[GeneratedTest], Optional[LearningGuidance]]:
        """Run the multi-agent closed-loop repair and validation process."""

        target_line = issue.location.line_start
        context = ContextEngine.extract_context(
            source_code, issue.location.file_path, target_line,
            language_id=getattr(issue, "language_id", None)
        )

        # Attach centralized custom-rule fix hint & declarative rewrite (if any)
        from backend.rules.loader import rule_loader
        matched_rule = rule_loader.find_matching_rule_for_issue(issue, source_code)
        if getattr(issue, "rule_id", None):
            context["rule_id"] = issue.rule_id
        elif matched_rule:
            context["rule_id"] = matched_rule.id

        fix_hint = getattr(issue, "fix_hint", None) or (matched_rule.fix_hint if matched_rule else None)
        if fix_hint:
            context["fix_hint"] = fix_hint
        guidance = getattr(issue, "fix_guidance", None)
        if guidance:
            context["fix_guidance"] = guidance.model_dump() if hasattr(guidance, "model_dump") else guidance

        if matched_rule and matched_rule.rewrite_replacement is not None:
            rewrite_preview = rule_loader.build_rewrite_suggestion(
                matched_rule, source_code, target_line, issue.location.file_path
            )
            if rewrite_preview:
                context["suggested_rewrite"] = rewrite_preview

        # 1. Root Cause Reasoning
        rc_result = await self.root_cause_agent.analyze(
            issue.title,
            issue.description,
            context,
            runtime_error=issue.evidence or "",
            stack_trace=""
        )
        root_cause = rc_result.get("root_cause", issue.description)
        issue.root_cause = root_cause
        if rc_result.get("category"):
            try:
                from shared.taxonomy.categories import BugCategory
                cat_val = str(rc_result["category"]).lower()
                for bcat in BugCategory:
                    if bcat.value.lower() == cat_val or bcat.name.lower() == cat_val:
                        issue.category = bcat
                        break
            except Exception:
                pass

        last_validation_feedback = ""
        best_fix: FixSuggestion = None
        best_validation: ValidationResult = None
        generated_tests: list[GeneratedTest] = []
        force_test_generation = False
        test_retry_used = False

        max_iterations = settings.MAX_REPAIR_ITERATIONS

        for iteration in range(1, max_iterations + 1):
            # 2. Fix Generation
            fix_raw = await self.fix_agent.generate_fix(
                issue.title,
                root_cause,
                context,
                validation_feedback=last_validation_feedback
            )

            original_snippet = fix_raw.get("original_code", "")
            replacement_snippet = fix_raw.get("replacement_code", "")
            fixed_code = fix_raw.get("fixed_code", "")
            diff_patch = fix_raw.get("diff_patch", "")
            explanation = fix_raw.get("explanation", "Proposed code repair.")
            side_effects = fix_raw.get("side_effects", "")

            fix = FixSuggestion(
                fix_id=f"cg-fix-{uuid.uuid4().hex[:8]}",
                issue_id=issue.issue_id,
                original_code=original_snippet,
                replacement_code=replacement_snippet,
                fixed_code=fixed_code or None,
                diff_patch=diff_patch,
                explanation=explanation,
                side_effects=side_effects,
                iteration=iteration
            )
            best_fix = fix

            # Check if fix requires manual investigation (no safe automated patch synthesized)
            if not original_snippet and not replacement_snippet and not fixed_code:
                reason = (
                    (guidance.strategy if guidance else None) or fix_hint or "The model did not provide a source replacement or a complete enclosing block. "
                    "Review the issue and provide a concrete patch before applying an automated fix."
                )
                best_validation = ValidationResult(
                    validation_id=f"cg-val-{uuid.uuid4().hex[:8]}",
                    fix_id=fix.fix_id,
                    status=ValidationStatus.NOT_ENOUGH_EVIDENCE,
                    tests_generated=0,
                    tests_passed=0,
                    test_output=reason,
                    details=f"Manual review required: {reason}"
                )
                break

            # 3. Test Generation & Untrusted Code Guard
            from backend.analysis.tree_sitter_engine import normalize_language_id
            lang_id = normalize_language_id(
                getattr(issue, "language_id", None) or context.get("language_id"),
                issue.location.file_path
            ) or "python"

            test_file_map = {
                "python": ("test_codeguardian_regression.py", "pytest"),
                "javascript": ("test_codeguardian_regression.test.js", "node:test"),
                "typescript": ("test_codeguardian_regression.test.js", "node:test"),
                "javascriptreact": ("test_codeguardian_regression.test.js", "node:test"),
                "typescriptreact": ("test_codeguardian_regression.test.js", "node:test"),
                "java": ("RegressionTest.java", "Java assertion harness (main + assert)"),
                "c": ("test_regression.c", "assert.h"),
                "cpp": ("test_regression.cpp", "assert"),
                "go": ("regression_test.go", "go test"),
                "rust": ("regression_test.rs", "rustc --test"),
                "csharp": ("RegressionTests.cs", "C# standalone Main with assertions"),
            }
            default_test_file, default_framework = test_file_map.get(lang_id, ("test_codeguardian_regression.py", "pytest"))

            test_code = fix_raw.get("unit_tests", "")
            test_framework = default_framework
            test_type = "REGRESSION"
            context["language_id"] = lang_id
            context["test_framework"] = default_framework

            has_valid_test = bool(test_code and any(k in test_code for k in ("def test_", "test(", "assert", "Test", "void test")))
            retrying_test = force_test_generation and not test_retry_used
            if not has_valid_test or retrying_test:
                test_raw = await self.test_agent.generate_test(
                    issue.title,
                    context,
                    fix_raw,
                    validation_feedback=last_validation_feedback
                )
                test_code = test_raw.get("test_code", "")
                test_framework = test_raw.get("test_framework", default_framework)
                test_type = test_raw.get("test_type", "REGRESSION")
                force_test_generation = False
                if retrying_test:
                    test_retry_used = True

            # Reject empty, placeholder, or assertion-free tests
            has_valid_test = bool(test_code.strip() and any(k in test_code for k in ("def test_", "test(", "assert", "Test", "void test")))
            if not has_valid_test:
                best_validation = ValidationResult(
                    validation_id=f"cg-val-{uuid.uuid4().hex[:8]}",
                    fix_id=fix.fix_id,
                    status=ValidationStatus.NOT_ENOUGH_EVIDENCE,
                    tests_generated=0,
                    tests_passed=0,
                    test_output="Generated test was empty or lacked executable test functions/assertions.",
                    details=("Validation rejected: generated test was empty or had no executable test function/assertion. "
                             "The patch was not applied because there is no regression evidence; add a test that fails before and passes after the fix.")
                )
                continue

            gen_test = GeneratedTest(
                test_id=f"cg-test-{uuid.uuid4().hex[:8]}",
                issue_id=issue.issue_id,
                test_file_path=default_test_file,
                test_code=test_code,
                test_framework=test_framework,
                test_type=test_type
            )
            generated_tests.append(gen_test)

            # 4. Sandbox Validation with Baseline Demonstration
            with SandboxEnvironment(issue.location.file_path, source_code) as sandbox:
                # 4a. Write test file and verify regression test sensitivity on unpatched code
                sandbox.write_file(gen_test.test_file_path, test_code)
                orig_run = TestRunner.run_tests(
                    sandbox.temp_dir,
                    gen_test.test_file_path,
                    language_id=lang_id,
                    source_file_name=sandbox.source_file_name
                )
                baseline_status = orig_run["status"]
                test_fails_on_original = self._demonstrates_regression_failure(orig_run)
                if baseline_status == ValidationStatus.NOT_SUPPORTED_IN_SANDBOX:
                    best_validation = ValidationResult(
                        validation_id=f"cg-val-{uuid.uuid4().hex[:8]}", fix_id=fix.fix_id,
                        status=baseline_status, tests_generated=orig_run.get("tests_collected", 0),
                        tests_passed=0, test_output=orig_run["output"],
                        details=orig_run.get("details", "The host cannot execute this language's validation tests.")
                    )
                    break
                if baseline_status == ValidationStatus.NOT_ENOUGH_EVIDENCE:
                    best_validation = ValidationResult(
                        validation_id=f"cg-val-{uuid.uuid4().hex[:8]}", fix_id=fix.fix_id,
                        status=ValidationStatus.NOT_ENOUGH_EVIDENCE,
                        tests_generated=orig_run.get("tests_collected", 0), tests_passed=0,
                        test_output=orig_run.get("output", ""),
                        details=orig_run.get("details") or (
                            "The original test run did not provide regression evidence. "
                            "Confirm the test loads and calls the copied target before evaluating a patch."
                        ),
                    )
                    if not test_retry_used and iteration < max_iterations:
                        last_validation_feedback = best_validation.details
                        force_test_generation = True
                        continue
                    break
                if orig_run.get("target_telemetry_supported") and not orig_run.get("failing_tests_reached_target"):
                    error_reason = orig_run.get("details") or "No failing test executed the copied target function or method."
                    best_validation = ValidationResult(
                        validation_id=f"cg-val-{uuid.uuid4().hex[:8]}", fix_id=fix.fix_id,
                        status=ValidationStatus.NOT_ENOUGH_EVIDENCE,
                        tests_generated=orig_run.get("tests_collected", 0), tests_passed=0,
                        test_output=orig_run.get("output", ""), details=error_reason,
                    )
                    break
                # 4b. Apply patch to source file
                enclosing = context.get("enclosing_block", "")
                ok, patched_code, err = CodePatcher.apply_patch_or_fixed(
                    source_code,
                    original_snippet,
                    replacement_snippet,
                    fixed_code=fixed_code,
                    enclosing_block=enclosing
                )
                if not ok:
                    last_validation_feedback = f"Patch application failed: {err}"
                    best_validation = ValidationResult(
                        validation_id=f"cg-val-{uuid.uuid4().hex[:8]}",
                        fix_id=fix.fix_id,
                        status=ValidationStatus.FAILED,
                        tests_generated=1,
                        tests_passed=0,
                        test_output=f"Patch Error: {err}",
                        details=(f"Candidate replacement code could not be cleanly mapped to source line coordinates: {err}. "
                                 "No source was changed; the fix needs an exact, unique original snippet.")
                    )
                    continue

                # 4c. Write patched source file and run against test
                sandbox.write_file(sandbox.source_file_name, patched_code)
                run_res = TestRunner.run_tests(
                    sandbox.temp_dir,
                    gen_test.test_file_path,
                    language_id=lang_id,
                    source_file_name=sandbox.source_file_name
                )
                evidence = self._compare_test_outcomes(orig_run, run_res)

                # 4d. Determine honest verification status
                if run_res["status"] == ValidationStatus.NOT_SUPPORTED_IN_SANDBOX:
                    val_status = ValidationStatus.NOT_SUPPORTED_IN_SANDBOX
                    val_details = run_res.get("details", run_res.get("output", "Sandbox test execution not supported on this host."))
                elif run_res["status"] == ValidationStatus.VERIFIED or (run_res["tests_passed"] > 0 and run_res["tests_failed"] == 0):
                    if evidence["regression_passed_after_fix"] and evidence["preservation_cases_passed_both"] >= 2 and evidence["suite_passed_after_fix"]:
                        val_status = ValidationStatus.VERIFIED
                        val_details = (
                            f"Generated tests passed: a regression case failed on the original code and "
                            f"{run_res['tests_passed']}/{run_res['tests_collected']} test(s) passed on the patched code, "
                            "with ordinary and boundary behavior checks passing on the original code. "
                            "This is test evidence, not a guarantee of correctness."
                        )
                    elif test_fails_on_original and evidence["regression_passed_after_fix"]:
                        val_status = ValidationStatus.NOT_ENOUGH_EVIDENCE
                        val_details = self._preservation_evidence_error({"tests_passed": evidence["preservation_cases_passed_both"]})
                    else:
                        val_status = ValidationStatus.NOT_ENOUGH_EVIDENCE
                        if baseline_status == ValidationStatus.PARTIALLY_VERIFIED and not evidence["regression_passed_after_fix"]:
                            val_details = "Mixed baseline results were reported, but no individually matched test both failed on the original and passed on the patch. Keep per-test assertions aligned and make the regression expectation explicit."
                        else:
                            val_details = (
                                "No individually matched test failed on the original and passed on the patch. "
                                "Add an assertion that demonstrates the reported defect and passes after the fix. "
                                f"Baseline runner status: {baseline_status.value}; output: {str(orig_run.get('output', ''))[:400]}"
                            )
                else:
                    val_status = run_res["status"]
                    if val_status == ValidationStatus.NOT_ENOUGH_EVIDENCE:
                        val_details = run_res.get("details") or (
                            "The test runner could not collect or execute a regression assertion on the patched code. "
                            "Add a runnable assertion in the target language and confirm it fails on the original source."
                        )
                    else:
                        val_details = (
                            f"Validation {val_status.value}: Passed {run_res['tests_passed']}, "
                            f"failed {run_res['tests_failed']} test(s) on patched code. "
                            f"Runner output: {str(run_res.get('output', ''))[:500]}"
                        )

                best_validation = ValidationResult(
                    validation_id=f"cg-val-{uuid.uuid4().hex[:8]}",
                    fix_id=fix.fix_id,
                    status=val_status,
                    tests_generated=run_res["tests_collected"],
                    tests_passed=run_res["tests_passed"],
                    test_output=run_res["output"],
                    static_checks_passed=ok,
                    details=val_details
                )

                if val_status == ValidationStatus.VERIFIED:
                    # Confirmed fix!
                    break
                else:
                    last_validation_feedback = (
                        f"Iteration {iteration}: {val_details}\n"
                        f"Baseline status: {baseline_status.value}; baseline output:\n{orig_run.get('output', '')[:400]}\n"
                        f"Patched output:\n{run_res['output'][:500]}"
                    )
                    force_test_generation = not test_retry_used

        if not best_validation:
            best_validation = ValidationResult(
                validation_id=f"cg-val-{uuid.uuid4().hex[:8]}",
                fix_id=best_fix.fix_id if best_fix else "none",
                status=ValidationStatus.NOT_ENOUGH_EVIDENCE,
                tests_generated=len(generated_tests),
                tests_passed=0,
                test_output="No regression test completed during validation.",
                details="No validation result was produced. Confirm a runnable test exists for the source language and retry the repair."
            )

        # 5. Pedagogical Guidance Synthesis (if in Learning Mode)
        learning_guidance: Optional[LearningGuidance] = None
        if mode == "learning":
            orig = best_fix.original_code if best_fix else ""
            repl = best_fix.replacement_code if best_fix else ""
            learning_guidance = await self.pedagogical_agent.generate_guidance(
                issue_title=issue.title,
                root_cause=root_cause,
                code_context=context,
                difficulty=learning_difficulty,
                original_code=orig,
                replacement_code=repl
            )

        return best_fix, best_validation, generated_tests, learning_guidance
