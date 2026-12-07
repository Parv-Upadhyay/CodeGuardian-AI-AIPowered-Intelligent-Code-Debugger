"""Repair-only Gemini replay from saved findings; reference tests stay local."""
import argparse
import ast
import asyncio
import json
import re
import subprocess
from pathlib import Path

from backend.core.config import settings
from backend.providers.factory import get_ai_provider, get_provider_label, get_provider_model
from backend.providers.base import AIProvider
from backend.validation.sandbox import SandboxEnvironment
from backend.validation.test_runner import TestRunner
from shared.taxonomy.categories import ValidationStatus
from diagnostic_replay import execute_attempt, safe_text, json_safe
from run_evaluation import REFERENCE_TESTS

EVAL = Path(__file__).resolve().parent
CHECKPOINT = EVAL / "checkpoint.json"
CASE_IDS = ("py01", "py02", "py05", "js02", "js08", "js11")


class FixValidationOnlyProvider(AIProvider):
    """Keep root-cause text local; delegate only fix/test generation to Gemini."""
    def __init__(self, gemini_provider):
        self.gemini_provider = gemini_provider
        self.finding_title = ""

    async def generate_completion(self, system_prompt, user_prompt, temperature=0.2, response_schema=None):
        if "Root-Cause Analysis" in system_prompt:
            return json.dumps({
                "root_cause": self.finding_title,
                "explanation": "Using the saved finding; root-cause analysis was not rerun.",
                "category": "LOGIC_ERROR", "severity": "ERROR", "confidence": "HIGH",
            })
        return await self.gemini_provider.generate_completion(
            system_prompt, user_prompt, temperature=temperature, response_schema=response_schema
        )


def committed_cases():
    """Read the case/oracle definitions that generated the saved findings without editing them."""
    source = subprocess.check_output(["git", "show", "HEAD:evaluation/run_evaluation.py"], text=True, encoding="utf-8")
    tree = ast.parse(source.lstrip("\ufeff"))
    selected = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.Assign))]
    selected = [node for node in selected if (isinstance(node, ast.FunctionDef) and node.name == "case") or
                (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "CASES" for t in node.targets))]
    namespace = {}
    exec(compile(ast.Module(body=selected, type_ignores=[]), "saved_evaluation_corpus", "exec"), namespace)
    return {item["id"]: item for item in namespace["CASES"]}, REFERENCE_TESTS


def saved_findings():
    state = json.loads(CHECKPOINT.read_text(encoding="utf-8"))
    out = {}
    for case_id in CASE_IDS:
        rows = state.get("cases", {}).get(case_id)
        if rows is None:
            raise RuntimeError(f"Saved finding checkpoint is missing {case_id}.")
        findings = rows.get("static", []) + rows.get("deep", [])
        if case_id == "py01":
            finding = next((x for x in findings if x.get("source") == "AST"), None)
        else:
            finding = next(iter(findings), None)
        if not finding:
            raise RuntimeError(f"No saved finding exists for {case_id}; detection will not be rerun.")
        out[case_id] = finding
    return out


def local_reference(case, reference_test, fix, folder):
    if not reference_test:
        return {"status": "NO_REFERENCE", "passed": False}
    filename = "test_reference.py" if case["language"] == "python" else "reference.test.js"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "handwritten_reference_test.txt").write_text(reference_test, encoding="utf-8")
    with SandboxEnvironment(case["file"], case["source"]) as box:
        box.write_file(filename, reference_test)
        before = TestRunner.run_tests(box.temp_dir, filename, case["language"], box.source_file_name)
        if fix:
            from backend.validation.patcher import CodePatcher
            ok, patched, err = CodePatcher.apply_patch_or_fixed(case["source"], fix.get("original_code", ""), fix.get("replacement_code", ""), fixed_code=fix.get("fixed_code", ""))
        else:
            ok, patched, err = False, case["source"], "No fix was returned."
        if ok:
            box.write_file(box.source_file_name, patched)
            after = TestRunner.run_tests(box.temp_dir, filename, case["language"], box.source_file_name)
        else:
            after = {"status": "PATCH_REJECTED", "tests_passed": 0, "tests_failed": 0, "output": err}
    passed = before.get("tests_failed", 0) > 0 and after.get("tests_passed", 0) > 0 and after.get("tests_failed", 0) == 0
    return {"status": "CORRECT" if passed else "INCORRECT_OR_INCONCLUSIVE", "passed": passed,
            "baseline": json_safe(before), "patched": json_safe(after), "patch_ok": ok, "patch_error": err}


def per_test_rows(attempt_dir):
    attempt = json.loads((attempt_dir / "attempt.json").read_text(encoding="utf-8"))
    rows = []
    for stage in attempt.get("stages", []):
        if stage.get("stage") in ("baseline_run", "patched_run"):
            run = stage.get("result", {})
            rows.append({"stage": stage["stage"], "status": run.get("status"),
                         "per_test": run.get("per_test", []), "details": run.get("details"),
                         "tests_passed": run.get("tests_passed", 0), "tests_failed": run.get("tests_failed", 0),
                         "tests_collected": run.get("tests_collected", 0)})
    return rows, attempt


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True, help="New folder name under evaluation/repair_diagnostics")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--pause", type=float, default=2.0)
    args = parser.parse_args()
    if settings.AI_PROVIDER.strip().lower() not in ("gemini", "auto") or not settings.GEMINI_API_KEY.strip():
        raise SystemExit("Gemini is not configured; no calls were made.")
    gemini_provider = get_ai_provider()
    if get_provider_label(gemini_provider) != "gemini":
        raise SystemExit("Provider factory did not select Gemini; refusing replay.")
    provider = FixValidationOnlyProvider(gemini_provider)
    cases, references = committed_cases()
    findings = saved_findings()
    root = EVAL / "repair_diagnostics" / args.run_dir
    root.mkdir(parents=True, exist_ok=True)
    checkpoint = root / "RUN_CHECKPOINT.json"
    state = json.loads(checkpoint.read_text(encoding="utf-8")) if args.resume and checkpoint.exists() else {
        "model": get_provider_model(gemini_provider), "completed": [], "rate_limited": False,
        "source_checkpoint": "evaluation/checkpoint.json", "detection_rerun": False,
    }
    completed = {row["case_id"] for row in state["completed"]}
    for case_id in CASE_IDS:
        if case_id in completed:
            continue
        case, finding = cases[case_id], findings[case_id]
        provider.finding_title = finding["title"]
        folder = root / case_id
        capture = await execute_attempt(case_id, case, finding, provider, folder, args.pause)
        attempt_rows, attempt = per_test_rows(folder)
        retry_count = sum(row.get("response_model") == "TestReply" for row in attempt.get("parsed_agent_replies", []))
        validation = attempt.get("validation") or {}
        rate_limited = bool(re.search(r"(?:HTTP\s*)?429|rate.?limit|quota", str(capture.error or ""), re.I))
        reference = ({"status": "NOT_RUN_PROVIDER_RATE_LIMIT", "passed": False} if rate_limited else
                     local_reference(case, references.get(case_id), attempt.get("fix"), folder))
        case_result = {"case_id": case_id, "finding": finding, "status": validation.get("status", "ERROR"),
                       "rejection_reason": validation.get("details", "") or (capture.error or {}).get("message", ""),
                       "test_agent_retry_count": retry_count, "test_agent_retry_happened": retry_count > 0,
                       "runs": attempt_rows, "reference": reference, "attempt_folder": case_id,
                       "provider_error": (capture.error or {}).get("message")}
        state["rate_limited"] = rate_limited
        if state["rate_limited"]:
            state["pending_rate_limited_case"] = case_id
        else:
            state["completed"].append(case_result)
        checkpoint.write_text(json.dumps(json_safe(state), indent=2), encoding="utf-8")
        print(f"Saved {case_id}: {case_result['status']}; test-agent retry={case_result['test_agent_retry_happened']}")
        if state["rate_limited"]:
            print(f"Rate limit checkpoint saved. Resume with --resume --run-dir {args.run_dir}")
            break
    (root / "REPLAY_SUMMARY.json").write_text(json.dumps(json_safe(state), indent=2), encoding="utf-8")
    print(f"Artifacts: {root}")


if __name__ == "__main__":
    asyncio.run(main())
